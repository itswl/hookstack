#!/usr/bin/env bash
# Live smoke for the doors container's hardening, no external credentials or network.
#
# Starts deploy/sidecars/doors.py on python:3.15-slim with a generated egress CA,
# an almost-empty allowlist and one ro-proxy upstream, then checks the things
# unit tests cannot prove about the built container: openssl leaf generation on
# a read_only rootfs, TLS termination for an inspected host, refusal of a
# foreign API key and a foreign Lark webhook token, off-list refusal, plain HTTP
# to an inspected host refused, ro-proxy token auth, and the ledger lines.
#
#   bash scripts/hardening-smoke.sh
set -Eeuo pipefail
cd "$(dirname "$0")/.."
# This script talks only to loopback; clear any ambient proxy settings so curl
# and docker pull choices do not leak into the assertions.
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy NO_PROXY no_proxy

if ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
  echo "hardening-smoke: docker not available — skipped"
  exit 0
fi

NAME=hs-hardening-doors
TMP=$(mktemp -d)
cleanup() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  rm -rf "$TMP" 2>/dev/null || true
}
trap cleanup EXIT

report_failure() {
  local msg logs
  msg=$(printf '%s' "$1" 2>/dev/null | tr '\n' ' ' | sed 's/%/%25/g' | cut -c1-1200 || true)
  logs=$( (docker logs "$NAME" 2>&1 || true) | tail -30 | tr '\n' ' ' | sed 's/%/%25/g' | cut -c1-2500 || true)
  printf 'HARDENING RED — %s\n' "$msg" >&2
  echo "::error file=scripts/hardening-smoke.sh,line=1::HARDENING RED — ${msg} || logs: ${logs}"
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    printf '### HARDENING RED\n\n%s\n\n```\n%s\n```\n' "$msg" "$logs" >> "$GITHUB_STEP_SUMMARY" || true
  fi
}

fail() {
  report_failure "$1"
  docker logs "$NAME" >&2 || true
  exit 1
}

trap 'rc=$?; report_failure "command failed at line ${LINENO} (exit ${rc})"; exit ${rc}' ERR

mkdir -p "$TMP/data" "$TMP/ledger" "$TMP/data/ro-proxy/config" "$TMP/data/ro-proxy/creds/github-proxy"
printf '%s\n' \
  'ANTHROPIC_API_KEY=FAKE-SMOKE-PROVIDER-KEY-1234567890' \
  'LARK_WATCH_WEBHOOK=https://open.larksuite.com/open-apis/bot/v2/hook/FAKE-SMOKE-HOOK-TOKEN-123456' \
  > "$TMP/.env"
python3 scripts/egress-tls.py --env-file "$TMP/.env" --data-dir "$TMP/data" >/dev/null

cat > "$TMP/data/ro-proxy/config/github.json" <<'JSON'
{
  "upstream": "http://127.0.0.1:1",
  "allow": [{"method": "GET", "path": "/.*"}],
  "max_request_body": 0
}
JSON
printf 'smoke-client-token\n' > "$TMP/data/ro-proxy/creds/github-proxy/client-token"
printf 'Bearer smoke-upstream-token\n' > "$TMP/data/ro-proxy/creds/github-proxy/upstream-authorization"

# A loopback TCP listener stands in for the inspected hosts' upstream: the TLS
# gate refuses a foreign credential before opening TLS upstream, so this never
# needs the internet or real DNS. The smoke uses port 8443 so the listener can
# bind without root and the test proves Host-with-port matching too.
cat > "$TMP/listen.py" <<'PY'
import socket
import threading

listener = socket.socket()
listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
listener.bind(("127.0.0.1", 8443))
listener.listen(64)
while True:
    conn, _ = listener.accept()
    threading.Thread(target=conn.close, daemon=True).start()
PY

# Run as the calling user: the container writes its ledger and TLS leaves into
# bind-mounted directories under $TMP, and root-owned files would survive the
# runner's cleanup and fail the EXIT trap after every assertion passed.
docker run -d --name "$NAME" --user "$(id -u):$(id -g)" --read-only --tmpfs /tmp \
  -v "$PWD/deploy/sidecars:/app:ro" \
  -v "$TMP/data/egress-tls:/run/egress-tls:ro" \
  -v "$TMP/data/ro-proxy:/ro-proxy:ro" \
  -v "$TMP/ledger:/data" \
  -v "$TMP/listen.py:/listen.py:ro" \
  --add-host api.anthropic.com:127.0.0.1 \
  --add-host open.larksuite.com:127.0.0.1 \
  -p 127.0.0.1:18888:18888 -p 127.0.0.1:18091:8091 \
  -e PYTHONDONTWRITEBYTECODE=1 \
  -e EGRESS_PORT=18888 \
  -e EGRESS_ALLOW=api.anthropic.com,open.larksuite.com \
  -e EGRESS_INTERNAL=api.anthropic.com,open.larksuite.com \
  -e EGRESS_PORTS=443,8443 \
  -e EGRESS_LEDGER=/data/egress.jsonl \
  -e EGRESS_INSPECT_DIR=/run/egress-tls \
  -e EGRESS_TMP_DIR=/data/egress-tmp \
  -e MCPGATE_PORT=18097 \
  -e MCPGATE_UPSTREAM=http://127.0.0.1:1/mcp/ \
  -e MCPGATE_CLIENT_WATCH_TOKEN=smoke-watch-token-1234567890 \
  -e MCPGATE_CLIENT_WATCH_TOOLS=chat.list_* \
  -e MCPGATE_LEDGER=/data/calls.jsonl \
  -e ROPROXY_PORT=8091 \
  -e ROPROXY_CONFIG_DIR=/ro-proxy/config \
  -e ROPROXY_CREDS_ROOT=/ro-proxy/creds \
  -e ROPROXY_LEDGER_DIR=/data/ro-proxy \
  -e INGRESS_FORWARD=18092:127.0.0.1:1 \
  python:3.15-slim sh -c 'python3 /listen.py & exec python3 -u /app/doors.py' >/dev/null

ready=""
for _ in $(seq 1 30); do
  if docker inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null | grep -q true \
     && curl -sf --max-time 2 http://127.0.0.1:18091/_proxy/health >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
[ -n "$ready" ] || fail "doors container did not become ready"

code=$(curl -s -o /dev/null -w '%{http_connect}' -x http://127.0.0.1:18888 --max-time 10 https://example.com/ || true)
[ "$code" = "403" ] || fail "off-list host through the proxy answered $code, expected 403"

body=$(curl -s -x http://127.0.0.1:18888 --max-time 10 -w '\n%{http_code}' http://api.anthropic.com/v1/messages || true)
[ "$(printf '%s\n' "$body" | tail -1)" = "403" ] || fail "plain HTTP to inspected host was not refused: $body"

body=$(curl -sk -x http://127.0.0.1:18888 --max-time 15 -w '\n%{http_code}' \
  https://api.anthropic.com:8443/v1/models -H 'x-api-key: foreign-smoke-key' || true)
[ "$(printf '%s\n' "$body" | tail -1)" = "403" ] || fail "foreign provider key answered: $body"
printf '%s' "$body" | grep -q 'foreign_credential' || fail "foreign provider key was not named foreign_credential: $body"

body=$(curl -sk -x http://127.0.0.1:18888 --max-time 15 -X POST -H 'content-type: application/json' -d '{}' \
  -w '\n%{http_code}' https://open.larksuite.com:8443/open-apis/bot/v2/hook/FAKE-foreign-smoke-token-123 || true)
[ "$(printf '%s\n' "$body" | tail -1)" = "403" ] || fail "foreign Lark webhook answered: $body"
printf '%s' "$body" | grep -q 'foreign_credential' || fail "foreign Lark webhook was not named foreign_credential: $body"

curl -sf --max-time 5 http://127.0.0.1:18091/_proxy/health | grep -q '"ok": true' || fail "ro-proxy health is not ok"
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 http://127.0.0.1:18091/ -H 'Host: github-proxy:8091' -H 'Authorization: Bearer wrong' || true)
[ "$code" = "401" ] || fail "ro-proxy answered $code for a wrong client token, expected 401"

[ -s "$TMP/ledger/egress.jsonl" ] || fail "no egress ledger was written"
grep -q '"reason": "not_allowlisted"' "$TMP/ledger/egress.jsonl" || fail "egress ledger has no not_allowlisted refusal"
grep -q '"reason": "foreign_credential"' "$TMP/ledger/egress.jsonl" || fail "egress ledger has no foreign_credential refusal"
grep -q 'plain_http_to_inspected' "$TMP/ledger/egress.jsonl" || fail "egress ledger has no plain_http_to_inspected refusal"

echo "HARDENING GREEN — TLS inspection, foreign-credential refusals, ro-proxy auth and ledger lines all held in the container"
