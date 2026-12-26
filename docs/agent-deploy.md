# Agent deployment runbook

A step-by-step guide for an AI coding agent (or a careful person) deploying and
operating hookstack. The short version: **put secrets only in files the user
edits, never print them, change nothing read-only, and verify at the point where
a person or a probe consumes the result.** For the mental model read
[containment.md](containment.md) first; for the operator's door read
[agents.md](agents.md). The Chinese version is [zh/agent-deploy.md](zh/agent-deploy.md).

## Ground rules for the deploying agent

- **Ask the user to edit secrets themselves.** Do not ask them to paste keys
  into chat and do not `cat`, `env`, `docker inspect`, `docker compose config`
  (without `--hash`) or print any file that may hold one. Check presence with
  `grep -c` / `test -s`; show file paths and line numbers, never values.
- **Never overwrite an existing deployment.** Check for running containers,
  existing `.env`, `work-data/`, `probe-data/` first. If any exist, read and
  extend them; do not delete or `git clean -x`.
- **Only the user commits or pushes.** Before any commit run
  `python3 scripts/check-private.py` (private words/credentials) and
  `bash scripts/gate.sh` as its own step and read the verdict — never chain
  `gate.sh; git commit`.
- **Read-only by default when operating.** Restart/recreate only on request;
  weekly review and inspection scripts do not write deployment state.
- **Put real names in `.private-terms` and `.estate-identifiers`.** Neither is
  tracked; `.example` files show the format. Real hostnames, IPs, internal
  domains and people never enter tracked files.

## What you are deploying

```
timer ──► scan (plain code) ──► nothing new? round ends, no model, no bill
                             └─► /hook/watch-due ──► planner ──► plan card
                                                          │
                                  /hook/watch ──► chat A   └─► work runner ──► commits / report
probes ──► doors (egress proxy + ro-proxy + MCP gate + ingress) ──► internet / model / AWS / k8s
```

- `work` (`deploy/docker-compose.work.yml`, project `hookstack-work`) is the
  real deployment on the operator's machine. The demo/quickstart composes need
  no keys and are described in [quickstart.md](quickstart.md).
- `prod` (`hookprobe/deploy/docker-compose.prod.yml`, project `hookprobe-prod`)
  is the platform-network shape. The same hardening applies there with
  `--data-dir probe-data`.

## 0. Check the machine

```bash
docker version --format '{{.Server.Version}}'
docker compose version --short
python3 --version && openssl version
git status --short                      # if this is a checkout
docker ps -a --format '{{.Names}}' | sort
ls -d .env work-data probe-data 2>/dev/null || true
lsof -nP -iTCP:8100 -iTCP:8088 -iTCP:8400 -sTCP:LISTEN 2>/dev/null || true
```

You need Docker (OrbStack or Docker Desktop), Python 3 and `openssl` on the
host. If `.env` or `work-data/` already exists, stop and ask before continuing.

## 1. Ask once — the minimum facts

| ask the user | where it goes |
| --- | --- |
| Who they are and whose signals matter (`WATCH_OPERATOR`, `WATCH_PRINCIPALS`) | `.env` |
| Model provider: `ANTHROPIC_API_KEY`, or `ANTHROPIC_BASE_URL` + `ANTHROPIC_AUTH_TOKEN` | `.env` (user edits) |
| Lark/Feishu bot webhooks and chat ids, bridge secret, thread secret | `.env` + `deploy/work.yaml` is already wired; user edits |
| Chat MCP server URL and the read-only tool names each node may call | `.env` (`WATCH_CHAT_MCP_URL`, `*_MCPGATE_TOOLS`) + `work-data/probe-plan-secrets/mcp.json` |
| AWS profile names, credentials dirs and kubeconfig | `work-data/probe-plan-secrets/aws/{config,credentials}`, `work-data/probe-work-secrets/aws/…`, `work-data/probe-plan-kube/config` |
| Jira site/email/token (if watching tickets) | `work-data/probe-watch-secrets/atlassian.env` (and `timer-secrets/atlassian.env` for the timer) |
| An alarm webhook for refusals/self-alerts (`HOOKPROBE_ALARM_URL`) | `.env` |
| Optional: GitHub/Jira/Grafana read-only proxy credentials | `scripts/ro-proxy-init.py` (see step 4) |
| Whether to use TLS credential inspection and netguard | `.env` / compose override (steps 3 and 5) |

Do not ask for anything you can derive from the repository. Do not write the
user's answers into tracked files.

## 2. Prepare `.env` and data directories

Run the scaffold first — it creates `work-data/` with mode 700, copies
`.private-terms.example` to `.private-terms` when absent, appends missing random
secrets and the required default TLS variables to `.env`, and appends empty
lines for the values only the user can give. It never overwrites existing lines
or files and prints key names, never values:

```bash
python3 scripts/init-work-env.py
```

Then ask the user to fill the empty `*_TOKEN`/`*_SECRET`/Webhook/model/AWS/MCP
values it listed (and their `.private-terms`). The manual detail, if you need
to check or repair it:

1. `.private-terms` is created from `.private-terms.example`; ask the user to
   add their company/people/internal domains (one per line). Same for
   `.estate-identifiers` when developing this repository.
2. Compose requires these non-empty (they use `${NAME:?}` in
   `deploy/docker-compose.work.yml`) — the scaffold generates all the random
   ones:

   ```
   WATCH_INGEST_SECRET          WATCH_DUE_SECRET            WATCH_EVENT_SECRET
   WATCH_SIGNER_TOKEN           WATCH_OPERATOR              WATCH_PRINCIPALS
   WATCH_MCPGATE_TOKEN          WATCH_MCPGATE_TOOLS         WATCH_CHAT_TOOL
   PLAN_MCPGATE_TOKEN           PLAN_MCPGATE_TOOLS          PLAN_EVENT_SECRET
   PLAN_RETURN_SECRET           PLAN_HANDOFF_SECRET         WORK_EVENT_SECRET
   WORK_RETURN_SECRET           HOOKPROBE_TOKEN             PROBE_PLAN_AWS_PROFILE
   LARK_WATCH_WEBHOOK           LARK_PLAN_WEBHOOK           LARK_BRIDGE_SECRET
   ```

   Generate random ones with `openssl rand -hex 24` (never reuse the same value
   for two different secrets). Add the model credential, `WATCH_CHAT_MCP_URL`,
   `WORK_READ_TOKEN`, `WORK_ADMIN_TOKEN` (optional but needed for silence/retry),
   `HOOKPROBE_ALARM_URL` (optional), and later the egress TLS variables. Leave
   `WATCH_MCPGATE_TOOLS`/`PLAN_MCPGATE_TOOLS` as the read-only tool names the
   chat server exposes, comma-separated (prefix `route:` if mcp-gate routes are
   used).
3. Create the ignored data directories with mode 700:

   ```bash
   mkdir -p work-data/{probe-plan,probe-watch,probe-work,probe-plan-secrets/aws,probe-work-secrets/aws,probe-watch-secrets,probe-plan-kube,watch-timer-state,watch-signer,timer-secrets,hookstack,mcp-gate}
   chmod 700 work-data
   ```

   Ask the user to place credentials in those files themselves:
   - `work-data/probe-plan-secrets/aws/credentials` and `…/config` (read-only profile);
   - `work-data/probe-work-secrets/aws/credentials` and `…/config` (scoped write profile, only if the work runner should execute);
   - `work-data/probe-watch-secrets/atlassian.env` (`ATL_SITE`, `ATL_EMAIL`, `ATL_TOKEN`) and copy the same file to `work-data/timer-secrets/atlassian.env`;
   - `work-data/probe-plan-kube/config` (JSON: `kubectl config view --raw --flatten -o json`);
   - `work-data/probe-plan-secrets/mcp.json` and `probe-work-secrets/mcp.json` in the shape of `deploy/sidecars/mcp.example.json`.

   Verify presence only, never contents:

   ```bash
   grep -cE '^(WATCH_INGEST_SECRET|WATCH_EVENT_SECRET|PLAN_RETURN_SECRET|WORK_EVENT_SECRET|WORK_RETURN_SECRET|HOOKPROBE_TOKEN)=.+' .env
   ```

## 3. Generate egress TLS inspection material

This is what stops an allowlisted host from accepting **another deployment's**
credential (see [containment.md](containment.md), "Credential-bound TLS at the
egress proxy").

```bash
python3 scripts/egress-tls.py --env-file .env
```

It reads `.env` (provider keys, Anthropic base URL, Lark webhook URLs, optional
`EGRESS_KEY_HOSTS`), the work AWS credentials and kubeconfigs, and writes:

- `work-data/egress-tls/` — private CA, `aws-key-ids`, `api-keys.sha256`,
  `lark-webhooks.sha256`, `key-hosts`, `eks-ca.pem` (mounted into `doors` only),
- `work-data/egress-public/ca.crt` — public CA (mounted into probes and passed
  via `NODE_EXTRA_CA_CERTS`).

`scripts/init-work-env.py` already writes these two lines (keep them):

```env
EGRESS_INSPECT_DIR=/run/egress-tls
EGRESS_CA_CERT=/run/egress-tls/ca.crt
```

Inspection is part of the baseline: `scripts/doctor.py` and
`scripts/deploy_preflight.py` fail (not warn) when a model credential or Lark
webhook is configured without it, or when the generated files, public CA or
provider-key hashes are missing.

Notes for the agent:
- Do **not** print `ca.key` or the hash files' source values. Listing directory
  names and line counts is fine.
- Rotating or adding a provider key, AWS key, webhook or kubeconfig means
  rerunning `scripts/egress-tls.py` and recreating `doors` and the probes.
- For the prod compose run `python3 scripts/egress-tls.py --data-dir probe-data`
  (the prod compose mounts `probe-data/egress-tls` and `probe-data/egress-public`).
- `EGRESS_INSPECT_DIR` set but files missing/malformed makes `doors` refuse to
  start on purpose. Leave it unset only while deliberately staying tunnel-only.

## 4. Optional: read-only proxy for GitHub / Jira / Grafana

Keep real upstream credentials out of probes. The real credential stays in
`work-data/ro-proxy/creds/<name>-proxy/upstream-authorization`; each probe gets
only the `client-token` value.

```bash
# GitHub (GET only)
GITHUB_RO_AUTH="Bearer <paste by user or export in their shell>" \
  python3 scripts/ro-proxy-init.py github --auth-env GITHUB_RO_AUTH

# Jira from ATL_SITE / ATL_EMAIL / ATL_TOKEN in the environment or .env
python3 scripts/ro-proxy-init.py jira --from-atlassian --env-file work-data/timer-secrets/atlassian.env

# Grafana on a custom URL
GRAFANA_RO_AUTH="Bearer <...>" python3 scripts/ro-proxy-init.py grafana \
  --upstream https://grafana.internal.example --auth-env GRAFANA_RO_AUTH
```

Then mount/copy only `client-token` to the node that should call it (for
example a file under `work-data/probe-plan-secrets/ro-proxy/<name>-proxy-token`)
and tell the agent to call `http://<name>-proxy:8091` with
`Authorization: Bearer <client token>`. Allowlist patterns live in
`work-data/ro-proxy/config/<name>.json` — keep them narrow; review before
widening. Health: `docker exec work-doors curl -s http://127.0.0.1:8091/_proxy/health`
(returns disabled upstream names only; never prints tokens).

## 5. Start (and optionally harden the network)

```bash
docker compose -p hookstack-work --env-file .env -f deploy/docker-compose.work.yml up -d --build
# operator's door (optional)
docker compose -p hookstack-work --env-file .env -f deploy/docker-compose.work.yml --profile door up -d --build hookstack
```

The work stack puts probes on an internal network with no route to host or
internet; their only way out is `doors`. For the **prod** compose (policy-only
network) add the optional netguard override, which installs a default-deny
OUTPUT chain and then drops `NET_ADMIN`/`SETPCAP` and root before starting:

```bash
docker compose --env-file .env \
  -f hookprobe/deploy/docker-compose.prod.yml \
  -f hookprobe/deploy/docker-compose.netguard.yml up -d --build
```

Netguard fails closed: if rules, verification, proxy reachability or capability
drop fail, the container does not start. Do not run it on the work stack's
internal network; it is already isolated there.

## 6. Verify at the point of consumption

```bash
docker compose -p hookstack-work --env-file .env -f deploy/docker-compose.work.yml ps
python3 scripts/doctor.py --no-http
python3 scripts/doctor.py                      # with the stack running
python3 scripts/audit_egress.py
bash scripts/hardening-smoke.sh                # doors container check (uses Docker; no external credentials)
```

Expected: every container `running`/`healthy`; doctor has no `FAIL`; egress
inspection says all files present and `EGRESS_CA_CERT` points at the generated
CA; the weekly-review collector runs:

```bash
python3 -B skills/weekly-review/collect.py --from "$(python3 -c 'import datetime;print((datetime.datetime.now().astimezone()-datetime.timedelta(days=7)).isoformat())')" > /tmp/hookstack-weekly.json
python3 -c 'import json;d=json.load(open("/tmp/hookstack-weekly.json"));print(d["attention"], d["normal"])'
```

Security self-checks from inside a probe (they write refusal ledger lines, so
run them after reading baseline):

```bash
# direct egress must fail (internal network / netguard) -> 000
docker exec work-probe-plan curl -s -o /dev/null -w '%{http_code}\n' --max-time 3 --noproxy '*' https://example.com/
# off-list host through the proxy must be refused -> 403
docker exec work-probe-plan curl -s -o /dev/null -w '%{http_code}\n' --max-time 5 https://example.com/
# a foreign API key at an inspected host must be refused -> 403, ledger reason foreign_credential
docker exec work-probe-plan curl -s -o /dev/null -w '%{http_code}\n' --max-time 8 https://api.anthropic.com/v1/models -H 'x-api-key: fake-key'
python3 scripts/audit_egress.py --reason foreign_credential --tail 3
```

If the last command does not show `foreign_credential`, stop and fix TLS trust
(`NODE_EXTRA_CA_CERTS` / `EGRESS_CA_CERT`) or the generated hashes before
handing the stack to anyone.

Confirm the alarm path if `EGRESS_ALARM_URL` / `HOOKPROBE_ALARM_URL` is set:
the refusal above should reach the operator's bot, rate-limited and folded.

## 7. Hand the controls to an agent (optional)

Use the operator's door (`hookstack/`), never a service token:

```bash
python3 hookstack/hookstack/cli.py --help
export HOOKSTACK_URL=http://127.0.0.1:8400
export HOOKSTACK_ADMIN_TOKEN=...          # WORK_DOOR_ADMIN_TOKEN, read by user
python3 hookstack/hookstack/cli.py agent make night-shift --shadow
export HOOKSTACK_AGENT_TOKEN=hka_...      # shown once to the person
python3 hookstack/hookstack/cli.py work
```

Start in `shadow`, read `actions` (what it would have done and why), then have
the **user** raise one grant at a time (`rule=enforce`, `deliver=enforce`, …).
An agent's act is `agent:<name>`, never over a person's ruling. Full reference:
[agents.md](agents.md).

## 8. Weekly review, pre-commit and day-2 habits

- Weekly: copy `skills/weekly-review/` into your coding agent's skill directory
  (for Claude Code: `mkdir -p .claude/skills && ln -s ../../skills/weekly-review .claude/skills/weekly-review`),
  write `reports/weekly-review/DEPLOYMENT.md` with this deployment's facts and
  known noise, then run the skill. It is read-only; reports land under
  `reports/weekly-review/`. Redact with `skills/weekly-review/redact.py`.
- Pre-commit: `ln -s ../../scripts/check-private.py .git/hooks/pre-commit`
  after adding `.private-terms`.
- Rotating a secret: edit `.env` / secret file → rerun `scripts/egress-tls.py`
  (if it is a provider/AWS/webhook/kube credential) → recreate affected
  containers: `docker compose -p hookstack-work --env-file .env -f deploy/docker-compose.work.yml up -d --no-deps --force-recreate doors probe-plan probe-watch probe-work` (adjust list).
- Backups: `work-data/` (ledgers, transcripts, keys) and `.env` are git-ignored;
  back them up encrypted off-host. `git clean -x` deletes them.
- Ledgers: `work-data/mcp-gate/egress.jsonl` (refusals + inspected TLS requests,
  rotated), `work-data/mcp-gate/calls.jsonl` (MCP gate), `work-data/mcp-gate/ro-proxy/*.jsonl`,
  `work-data/watch-signer/signals.jsonl`.

## Troubleshooting

| symptom | likely cause / fix |
| --- | --- |
| `doors` restarts: `FileNotFoundError` under `/run/egress-tls` | `EGRESS_INSPECT_DIR` set before running `scripts/egress-tls.py`; run it or unset the variable |
| probe TLS errors after enabling inspection | `EGRESS_CA_CERT` not set, public CA dir not generated, or the probe was not recreated after the change |
| API 403 with `foreign_credential` after rotating a key | reran the app but not `scripts/egress-tls.py`, or did not recreate `doors` |
| `egress` ledger says `not_allowlisted` for a host the agent needs | add the host to `EGRESS_ALLOW` in `.env` and recreate `doors`; prefer a bare host or an `@aws-api`/`@aws-s3` shape, never a wide suffix |
| `ro-proxy` returns 503 `upstream disabled: cannot read…` | credential file missing under `work-data/ro-proxy/creds/<name>-proxy/`; rerun `scripts/ro-proxy-init.py` |
| `ro-proxy` returns 401 | client token mismatch; compare file names only, do not echo values |
| prod probe cannot start under netguard | image lacks `iptables` or compose lacks `NET_ADMIN`/`SETPCAP`/`SETUID`/`SETGID`; read `docker logs hookprobe` (fails closed) |
| `doctor.py` warns egress TLS is empty | expected until step 3; enable before real use |
| weekly review reports `attention` items | apply the skill's six checks before calling them problems; the egress alarm/ledger first/last timestamps tell self-healing from active |

## What not to do

- Do not put keys in chat, command arguments that land in shell history, tracked
  files, or commit messages.
- Do not disable containment to "make it work": no `EGRESS_MODE=observe`,
  no `--noproxy '*'` in production paths, no widening `EGRESS_ALLOW` to a broad
  cloud suffix, no mounting real write credentials into a probe.
- Do not edit `work-data/egress-tls/` files by hand; rerun the generator.
- Do not use the operator's admin key as an agent token, and do not create a
  grant for an agent without a person's explicit request.
