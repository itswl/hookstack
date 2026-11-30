#!/usr/bin/env bash
# Brings the whole family up and drives one alert through every route.
#
# This exists because neither service's gate can see the stack. Each one is
# green while the pipe cannot reach the brain, the brain answers into the void,
# a compose path points at a directory that moved, or a stand-in container
# starts but nothing is wired to it — every one of which has happened here.
#
#   bash scripts/stack-smoke.sh            # build, test, tear down
#   KEEP=1 bash scripts/stack-smoke.sh     # leave it running to poke at
#   FORCE=1 bash scripts/stack-smoke.sh    # yes, wipe the existing probe volume
#
# It begins and ends with `docker compose down -v`. On CI that is free; on a
# laptop it deletes the investigator's skills, memory and case files, so the
# opening wipe refuses when that volume already exists.
set -euo pipefail
cd "$(dirname "$0")/.."

RELAY=http://127.0.0.1:8100
JUDGE=http://127.0.0.1:8200
PROBE=http://127.0.0.1:8088
DOOR=http://127.0.0.1:8400
# The door's command line, run from a bare interpreter on the host: the third
# transport after HTTP and MCP, and the one an agent with no client uses.
DOOR_CLI=hookstack/hookstack/cli.py

# The node under test, named rather than assumed. `STACK_BRAIN=mine` skips
# hookjudge's own ledger assertions and leaves the dialect ones — that pair is
# how "the reference implementation is replaceable" stops being a claim and
# becomes a command somebody can run. RETURN_DOOR and BRAIN_CHANNEL are the two
# names your node's wiring uses in examples/stack.yaml.
STACK_BRAIN="${STACK_BRAIN:-hookjudge}"
RETURN_DOOR="${RETURN_DOOR:-judge-notify}"
BRAIN_CHANNEL="${BRAIN_CHANNEL:-to-judge}"
step() { printf '\n\033[1;34m── %s\033[0m\n' "$1"; }
fail() { printf '\n\033[1;31mSTACK RED\033[0m — %s\n' "$1"; docker compose logs --tail 40; exit 1; }

cleanup() { [ "${KEEP:-0}" = "1" ] || docker compose down -v >/dev/null 2>&1 || true; }
trap cleanup EXIT

step "config is valid"
docker compose config >/dev/null
echo "stack compose parses"
# The standalone files and the family file guard their required variables
# with ${...:?}. Feed placeholders in a subshell so `config` exercises each
# file itself, not whatever this checkout's .env happens to contain.
#
# WHICH names those are is read back out of the compose files, not listed here.
# It was a hand-kept list until 2026-09-03 and fell behind three times — the
# shadow's secret pair, then brain C's endpoint and model, then the watch door's
# two — each time turning main red until somebody appended one more export. A
# ${...:?} is precisely the declaration that `config` will demand the name, so
# deriving the list from it is the only version that cannot drift from the thing
# it stands in for. Why any given name is required is written at its own
# ${...:?} in the compose file; this step only owes each one a value.
(
  seed_required() {
    local name
    for name in $(grep -hoE '\$\{[A-Z0-9_]+:\?' "$@" | sed 's/^\${//; s/:?$//' | sort -u); do
      [ -n "${!name:-}" ] || export "$name=placeholder"
    done
  }

  # The one name whose SHAPE compose reads, so a bare placeholder is wrong for
  # it: this is a volume source, and with no leading ./ compose takes it for a
  # named volume rather than a path. `config` does not check that the file
  # exists, so the wrong shape passes here and fails somewhere far away.
  export HOOKRELAY_CONFIG_FILE=./config.yaml

  # Seeded per file rather than once for all of them, so each parse answers for
  # its own file: a variable that moves between composes still has to be
  # declared where it is now actually used.
  for compose in hookrelay/deploy/docker-compose.yml \
                 hookjudge/deploy/docker-compose.yml \
                 hookprobe/deploy/docker-compose.yml \
                 deploy/docker-compose.yml; do
    seed_required "$compose"
    docker compose -f "$compose" config >/dev/null
  done

  # The shadow compose was checked by nothing at all while being the newest file
  # here. It needs no .env branch: its `networks.default.external: true` names a
  # network `config` never looks for, so the parse works in a fresh checkout.
  seed_required deploy/docker-compose.shadow.yml
  docker compose -f deploy/docker-compose.shadow.yml config >/dev/null
)
echo "standalone, family and shadow composes parse"

step "the three boards share one design"
python3 scripts/assert_design.py

step "agent notes keep their shape"
python3 scripts/assert_agent_notes.py
# The production composes read .env from the deployment root, which a fresh
# checkout does not have. Validate them when the file is there and say so when
# it is not — the alternative is marking it `required: false`, which would
# weaken production so that CI could pass. Wrong way round.
if [ -f .env ]; then
  # Both lines carry --env-file, and the pipe's did not. Compose interpolates
  # ${...} from the compose FILE's own directory, so without the flag this one
  # resolves against hookrelay/deploy/.env — a file that has never existed —
  # while its sibling below resolves against the deployment root's. Today the
  # pipe's prod compose interpolates nothing, so the flag changes no answer;
  # the point is that the day someone adds a ${VAR} to it, it reads the .env
  # this branch just tested for, instead of silently reading nothing. Two
  # sibling lines disagreeing about their own contract is how that lands
  # unnoticed.
  docker compose --env-file .env -f hookrelay/deploy/docker-compose.prod.yml config >/dev/null
  docker compose --env-file .env -f hookprobe/deploy/docker-compose.prod.yml config >/dev/null
  echo "production composes parse"
else
  echo "production composes skipped — no .env in this checkout"
fi

step "build and start"
# `down -v` is how this smoke gets a clean slate, and on CI it destroys nothing.
# On a laptop the same command eats the investigator's volume: distilled skills,
# the environment memory, every case file it recalls from — and takes the demo
# probe down with it, which is somebody's live dependency the moment anything is
# pointed at it. So the wipe asks first when there is state to lose. FORCE=1
# says "I know, do it".
# Matched by suffix, not by "<directory>_probe-data": the project is named in
# the compose file (`name: hookstack`), so deriving it from the checkout's
# directory name looks right, silently matches nothing, and wipes the volume it
# was written to protect. It did exactly that once.
PROBE_VOLUMES=$(docker volume ls --format '{{.Name}}' 2>/dev/null | grep -E '_probe-data$' || true)
if [ "${FORCE:-0}" != "1" ] && [ -n "$PROBE_VOLUMES" ]; then
  printf '\033[1;31mrefusing to wipe an existing investigator volume\033[0m\n\n'
  printf 'This smoke starts with `docker compose down -v`. That deletes:\n\n'
  printf '  %s\n' $PROBE_VOLUMES
  printf '    — distilled skills, the environment memory, every case file\n'
  printf '  the relay and judge ledgers alongside it\n\n'
  printf 'and takes the demo probe down with them, which is a live dependency\n'
  printf 'when something else is pointed at it.\n\n'
  printf 'Run it in a scratch checkout, or accept the loss:\n\n'
  printf '  FORCE=1 bash scripts/stack-smoke.sh\n'
  # The EXIT trap is already armed, and cleanup() is `down -v` — so a bare
  # `exit 1` here deleted the very volume this guard just refused to delete.
  # Disarm the wipe on the way out; refusing must cost nothing.
  KEEP=1
  exit 1
fi
docker compose down -v >/dev/null 2>&1 || true
# STACK_PREBUILT=1 says the five images were built just before this ran (CI
# bakes them with a layer cache, which `compose up --build` cannot use); the
# stack then comes up on those exact images. Anyone running this by hand keeps
# the build, so what a developer runs and what CI runs stay the same script.
if [ "${STACK_PREBUILT:-0}" = "1" ]; then
  docker compose up -d >/dev/null
else
  docker compose up -d --build >/dev/null
fi

step "wait for health"
for _ in $(seq 1 90); do
  if curl -sf "$RELAY/healthz" >/dev/null 2>&1 && curl -sf "$JUDGE/healthz" >/dev/null 2>&1 \
     && curl -sf "$PROBE/healthz" >/dev/null 2>&1 && curl -sf "$DOOR/healthz" >/dev/null 2>&1; then
    echo "pipe, brain, investigator and the operator's door are up"; break
  fi
  sleep 2
done
curl -sf "$RELAY/healthz" >/dev/null || fail "the pipe never became healthy"
curl -sf "$JUDGE/healthz" >/dev/null || fail "the brain never became healthy"
curl -sf "$PROBE/healthz" >/dev/null || fail "the investigator never became healthy"
curl -sf "$DOOR/healthz" >/dev/null || fail "the operator's door never became healthy"

step "the shadow config is one the pipe can boot"
# deploy/shadow.yaml is a hookrelay CONFIG file, not a compose file — the parse
# above says nothing about what it contains, and nothing else read it either.
# See scripts/assert_shadow_config.py for what it asserts and why that file
# deserves a gate of its own.
#
# Run inside the relay container rather than on the host: loading a config the
# way the pipe loads it means importing hookrelay, which needs its runtime
# dependencies, and that container has exactly the ones the pipe will have in
# production. The host needs nothing this smoke did not already need.
#
# Hence the placement, after health rather than up in the config step: `compose
# exec` needs a running container, and `compose run` cannot have one — the
# service sets container_name, so a one-off would collide with the stack that is
# already up. A bad shadow config is therefore found a couple of minutes in
# instead of in the first seconds. Worth it to keep the check honest.
docker compose cp deploy/shadow.yaml hookrelay:/tmp/shadow.yaml >/dev/null \
  || fail "could not reach into the relay container to check the shadow config"
docker compose cp scripts/assert_shadow_config.py hookrelay:/tmp/assert_shadow_config.py >/dev/null \
  || fail "could not reach into the relay container to check the shadow config"
docker compose exec -T hookrelay python /tmp/assert_shadow_config.py /tmp/shadow.yaml \
  || fail "deploy/shadow.yaml is not a config the shadow deployment could boot"

fire() {
  curl -sf --max-time 10 -o /dev/null -X POST "$RELAY/hook/$1" \
    -H 'content-type: application/json' -d "$2" || fail "door $1 refused the event"
}
# The same, keeping the pipe's answer: the event id is how the investigator's
# run for THIS alert is found (its session key is probe:<door>:<event id>).
fire_id() {
  curl -sf --max-time 10 -X POST "$RELAY/hook/$1" -H 'content-type: application/json' -d "$2" \
    | python3 -c 'import sys, json; print(json.load(sys.stdin).get("event_id", ""))' || fail "door $1 refused the event"
}

step "drive every route"
fire inbound '{"title":"Payment gateway 5xx rate 8.1%","message":"gateway-2 5xx at 8.1% over 5 minutes","state":"alerting","env":"prod"}'
sleep 4
fire inbound '{"title":"Payment gateway 5xx rate 8.1%","message":"gateway-2 5xx at 8.4% over 5 minutes","state":"alerting","env":"prod"}'
sleep 4
# Where the sink's log stood before this alert: the approve link searched for
# below must be this alert's card, not an earlier run's.
sink_before="$(docker compose logs --no-log-prefix sink 2>/dev/null | wc -l | tr -d ' ')"
disk_id="$(fire_id alertmanager '{"status":"firing","commonLabels":{"alertname":"DiskWillFill","env":"prod"},"alerts":[{"status":"firing","labels":{"alertname":"DiskWillFill","env":"prod","service":"k8s"},"annotations":{"summary":"k8s node disk usage 93%","description":"node-3 /var has 7% free"}}]}')"
[ -n "$disk_id" ] || fail "the alertmanager door answered without an event id"

# ---------------------------------------------------------------------------
# The loop the fourth alert starts, asserted BEFORE the recovery is fired: a
# proposal is superseded the moment its condition ends (remediation.moved), so
# the press has to land while the alert is still firing — which is also the
# only order a person could have pressed it in.
#
# This is the first end-to-end check of the approve path that has ever run
# outside a unit test. The retired production pipe never offered the button
# (.agents/notes/proposed/2026-09-28-pilot-zero-read-back-and-the-order-of-the-next-ninety-days.md).
# ---------------------------------------------------------------------------
step "the rehearsal closes the loop: report, button, press, execution"
# The token as the running container sees it — compose resolves .env from the
# compose file's directory, so a value set there and one exported here can
# differ, and a smoke that reads the wrong one asks a 401 to prove a loop.
PROBE_TOKEN="$(docker compose exec -T hookprobe printenv HOOKPROBE_TOKEN 2>/dev/null || true)"
pcurl() {
  if [ -n "$PROBE_TOKEN" ]; then curl -sf -H "Authorization: Bearer $PROBE_TOKEN" "$@"; else curl -sf "$@"; fi
}
session="probe:alertmanager:${disk_id}"
status=""
for _ in $(seq 1 60); do
  run="$(pcurl "$PROBE/v1/runs/$session" 2>/dev/null || true)"
  status="$(RUN_JSON="$run" python3 - <<'PY'
import json, os
try:
    print(json.loads(os.environ["RUN_JSON"]).get("status", ""))
except Exception:
    print("")
PY
)"
  case "$status" in completed|failed) break ;; esac
  sleep 1
done
[ "$status" = "completed" ] || fail "the investigator's run for the disk alert ended as '${status:-nothing}'"
RUN_JSON="$run" python3 - <<'PY' || fail "the rehearsal's run does not read as it should"
import json, os
r = json.loads(os.environ["RUN_JSON"])
calls = [e for e in r.get("events", []) if e.get("type") == "tool_use"]
refused = [e for e in calls if e.get("error")]
assert float(r.get("cost_usd") or 0) == 0.0, f"a rehearsal cost {r.get('cost_usd')}"
assert len(calls) >= 5, f"only {len(calls)} recorded calls reached the feed"
assert len(refused) == 1, f"{len(refused)} calls were refused; the script carries exactly one"
assert r.get("turns") and r["turns"][0].get("guard_trips") == 1, "the refusal was not counted on the turn"
print(f"run completed free: {len(calls)} recorded calls, 1 refused by the read-only gate and counted")
PY
proposals="$(pcurl "$PROBE/v1/remediations")" || fail "the investigator's proposals are unreadable"
pid="$(PROPOSALS="$proposals" SESSION="$session" python3 - <<'PY'
import json, os
rows = [r for r in json.loads(os.environ["PROPOSALS"])["proposals"] if r.get("session_key") == os.environ["SESSION"] and r.get("status") == "proposed"]
print(rows[0]["id"] if rows else "")
PY
)"
[ -n "$pid" ] || fail "no proposal was parked for $session"
echo "proposal $pid is parked"
link=""
for _ in $(seq 1 30); do
  found="$(docker compose logs --no-log-prefix sink 2>/dev/null | tail -n +"$((sink_before + 1))" \
    | { grep -oE '\[Approve[^]]*\]\((http[^)]*card-action\?t=[^)]+)\)' || true; } | tail -1)"
  if [ -n "$found" ]; then
    link="$(printf '%s' "$found" | sed -E 's/^.*\((http[^)]*)\)$/\1/')"
    break
  fi
  sleep 1
done
[ -n "$link" ] || fail "no card in the sink carried an approve link — the pipe dropped the button (card_actions?) or the report never returned"
echo "the card carries the button as a link; pressing it through the pipe's door"
press="$(curl -sf -X POST "$link" -H 'content-type: application/json' -d '{"actor":"stack-smoke"}')" \
  || fail "the pipe refused the press"
PRESS_JSON="$press" python3 - <<'PY' || fail "the press did not forward to the investigator"
import json, os
p = json.loads(os.environ["PRESS_JSON"])
assert p.get("kind") == "approve", p
assert "to-probe-action" in str(p.get("outcome")), f"the press went nowhere: {p}"
print("press recorded and forwarded:", p["outcome"])
PY
pstatus=""
for _ in $(seq 1 60); do
  proposals="$(pcurl "$PROBE/v1/remediations")"
  pstatus="$(PROPOSALS="$proposals" PID="$pid" python3 - <<'PY'
import json, os
print(next((r["status"] for r in json.loads(os.environ["PROPOSALS"])["proposals"] if r["id"] == os.environ["PID"]), ""))
PY
)"
  case "$pstatus" in executed|failed|rejected|superseded) break ;; esac
  sleep 1
done
PROPOSALS="$proposals" PID="$pid" python3 - <<'PY' || fail "the approved procedure did not execute as the rehearsal says it does"
import json, os
row = next(r for r in json.loads(os.environ["PROPOSALS"])["proposals"] if r["id"] == os.environ["PID"])
assert row["status"] == "executed", f"the procedure ended {row['status']}: {row.get('results')}"
assert "stack-smoke" in str(row.get("approved_note")), "the press carried no actor"
results = row.get("results") or []
assert [r["command"] for r in results] == ["df -h /data", "du -sh /data/results"], results
assert all(r["exit"] == 0 for r in results), results
print("both steps ran as argv and exited 0; the approving actor is on the row")
PY

AUDIT_JSON="$(curl -sf "$RELAY/audit/$disk_id")" python3 - <<'PY' || fail "the pipe's audit record does not carry the press"
import json, os
rec = json.loads(os.environ["AUDIT_JSON"])
presses = rec.get("human_actions") or []
assert len(presses) == 1, f"expected one human action on the alert's record, saw {len(presses)}: {presses}"
assert presses[0].get("kind") == "approve" and presses[0].get("actor") == "stack-smoke", presses
sources = [h.get("source") for h in rec.get("hops") or []]
assert "probe-notify" in sources, f"the investigator's report is not on the record: {sources}"
print(f"the alert's audit record holds {len(sources)} hops and the approve press by its actor")
PY

sleep 2
fire alertmanager '{"status":"resolved","commonLabels":{"alertname":"DiskWillFill","env":"prod"},"alerts":[{"status":"resolved","labels":{"alertname":"DiskWillFill","env":"prod","service":"k8s"},"annotations":{"summary":"k8s node disk usage 93%","description":"fell back to 41%"}}]}'
sleep 3
WORK_JSON="$(pcurl "$PROBE/v1/work")" SESSION="$session" python3 - <<'PY' || fail "the work board does not close the loop"
import json, os
session = os.environ["SESSION"]
items = [i for i in json.loads(os.environ["WORK_JSON"]).get("items") or [] if session in (i.get("sessions") or []) or i.get("work_id") == session]
assert items, "the disk investigation is not on the work board"
item = items[0]
assert item["verified"] and item["verified_by"] == "remediation", item
assert item.get("recovered") is True, "the recovery never reached the work item"
assert item["state"] == "done", f"steps ran and the condition ended, yet the item is {item['state']}"
print("work item: done, verified by the procedure, condition ended")
PY
# Exit 0 was not the witness: the recovery was, and the row says so.
PROPOSALS="$(pcurl "$PROBE/v1/remediations")" PID="$pid" python3 - <<'PY' || fail "the procedure's outcome is not the recovery's answer"
import json, os
row = next(r for r in json.loads(os.environ["PROPOSALS"])["proposals"] if r["id"] == os.environ["PID"])
assert row.get("outcome") == "held" and row.get("held_by") == "recovery", (row.get("outcome"), row.get("held_by"), row.get("outcome_reason"))
assert row.get("approved_by") == "stack-smoke", row.get("approved_by")
print("procedure held: the condition ended after it ran, approved by the actor on the row")
PY

# ---------------------------------------------------------------------------
# One page for the whole journey. The checks above read three services to
# follow one alert; the pipe's /trace answers to the investigator's session
# key — a handle the pipe never minted — and already holds the report, the
# press and the recovery. And the ledger's copy of every card is asked for the
# one thing it must not keep: a live button token.
# ---------------------------------------------------------------------------
step "the journey answers to the session key and ends with the recovery and the verdict"
# The verdict is the one hop that arrives AFTER the recovery: the investigator
# tells it through its return door once the recovery has stamped the row, so
# the journey is asked until that return is on it (or fifteen seconds pass).
journey_json=""
for _ in $(seq 1 30); do
  journey_json="$(curl -sf --max-time 10 "$RELAY/trace/$session" || true)"
  printf '%s' "$journey_json" | grep -q '· fix held' && break
  sleep 0.5
done
JOURNEY="$journey_json" DISK_ID="$disk_id" SESSION="$session" python3 - <<'PY' || fail "the pipe cannot tell one alert's journey from its session key"
import json, os, re
trip = json.loads(os.environ["JOURNEY"])
assert trip["origin"]["id"] == int(os.environ["DISK_ID"]), (trip["origin"]["id"], os.environ["DISK_ID"])
sessions = {str((r.get("fields") or {}).get("session") or "") for r in trip["returns"]}
assert os.environ["SESSION"] in sessions, sessions
assert any(a["kind"] == "approve" for a in trip["human_actions"]), trip["human_actions"]
assert trip["recoveries"], "the recovery the checks above relied on is not on the journey"
verdicts = [r for r in trip["returns"] if "· fix held" in str(r.get("title") or "")]
assert len(verdicts) == 1, f"the procedure's verdict is not on the journey: {[r.get('title') for r in trip['returns']]}"
assert verdicts[0]["received_at"] > trip["recoveries"][0]["received_at"], "the verdict must follow the recovery it rests on"
bodies = "\n".join(str(d.get("sent_body") or "") for r in [trip["origin"], *trip["returns"]] for d in r.get("deliveries") or [])
assert "hookrelay_action" in bodies, "no card on this journey carried a button at all"
assert not re.search(r"[A-Za-z0-9_-]{32,}\.[0-9a-f]{64}", bodies), "a live action token on the ledger"
print(f"journey: origin #{trip['origin']['id']}, {len(trip['returns'])} return(s) ending with the verdict, "
      f"{len(trip['human_actions'])} press(es), {len(trip['recoveries'])} recovery, buttons on file with their tokens redacted")
PY

# ---------------------------------------------------------------------------
# A person's ruling on a VERDICT, read back from the judge's ledger. On the
# retired production deployment seven such presses were recorded by the pipe
# as forwarded and never reached a judgement row; the pipe's "forwarded" is
# therefore not the check — the row is.
# ---------------------------------------------------------------------------
step "a person's ruling on a verdict reaches the judge's ledger"
found="$(docker compose logs --no-log-prefix sink 2>/dev/null \
  | { grep -oE '\[Worth waking me\]\((http[^)]*card-action\?t=[^)]+)\)' || true; } | head -1)"
[ -n "$found" ] || fail "no judge card in the sink carried a ruling button"
vlink="$(printf '%s' "$found" | sed -E 's/^.*\((http[^)]*)\)$/\1/')"
vpress="$(curl -sf -X POST "$vlink" -H 'content-type: application/json' -d '{"actor":"stack-smoke"}')" \
  || fail "the pipe refused the ruling press"
printf '%s' "$vpress" | grep -q '"kind": *"useful"' || fail "the press was not a ruling: $vpress"
ruled=""
for _ in $(seq 1 30); do
  ruled="$(JUDGE_JSON="$(curl -sf "$JUDGE/status")" python3 - <<'PY'
import json, os
rows = json.loads(os.environ["JUDGE_JSON"]).get("recent") or []
hit = [r for r in rows if r.get("mattered") == "yes" and r.get("mattered_actor") == "stack-smoke"]
print(hit[0].get("title", "") if hit else "")
PY
)"
  [ -n "$ruled" ] && break
  sleep 1
done
[ -n "$ruled" ] || fail "the judge's ledger holds no ruling by stack-smoke — the press was forwarded and dropped, the shape production lost seven rulings to"
echo "the judge's ledger holds the ruling, on the right verdict: $ruled"

step "wait for the far end"
# Wait on the LAST link, not a midpoint. A brain's ledger reaching four only
# means it judged four — the judgement still has to travel back through the
# pipe and be delivered downstream. Waiting on the brain and then reading the
# sink asserted against a chain that had not finished.
#
# Both signals are read from the PIPE and the sink, never from the brain's own
# schema. A smoke that waits on `summary.judged` cannot be pointed at a node
# that has no such field, and being pointable at one is the whole test below.
for _ in $(seq 1 45); do
  returned=$(curl -sf "$RELAY/status" | RETURN_DOOR="$RETURN_DOOR" python3 -c \
    'import sys,json,os;print(sum(1 for r in json.load(sys.stdin)["recent"] if r["source"]==os.environ["RETURN_DOOR"]))' \
    2>/dev/null || echo 0)
  cards=$(docker compose logs sink 2>/dev/null | python3 -c 'import sys;print(sum("delivery on" in l for l in sys.stdin))' 2>/dev/null || echo 0)
  # Four results, each dressed for two channels.
  if [ "${returned:-0}" -ge 4 ] && [ "${cards:-0}" -ge 8 ]; then break; fi
  sleep 2
done
echo "the node returned ${returned:-0} result(s); sink received ${cards:-0} deliveries"

step "assert the ledger"
curl -sf "$RELAY/status" > /tmp/stack-relay.json || fail "the pipe's ledger is unreadable"
docker compose logs sink > /tmp/stack-sink.log 2>&1 || true

# THE DIALECT, measured from the bus. Runs whatever node is plugged in, and
# asserts only what the async-node contract asks of one: took the handover,
# signed its way back in, returned something the pipe could read and route,
# closed the loop. Nothing here reads the node's own ledger.
python3 scripts/assert_dialect.py /tmp/stack-relay.json /tmp/stack-sink.log \
  --return-door "$RETURN_DOOR" --brain-channel "$BRAIN_CHANNEL" --events 4 \
  || fail "the node plugged in here does not speak the async-node dialect"

# THE REFERENCE IMPLEMENTATION's own ledger — judged counts, the ai/reuse/
# recovery split, priced tokens, identity, recovery inheritance. Every one is a
# property of hookjudge and none is in the dialect, which is exactly why it is
# skippable: `STACK_BRAIN=mine bash scripts/stack-smoke.sh` is how the stated
# acceptance test ("swap hookjudge for a twenty-line judge of your own and this
# is still green") is actually expressed. It used to be unexpressible, because
# these assertions ran unconditionally and a conforming twenty-line node has no
# reason to have `summary.cost`.
if [ "${STACK_BRAIN:-hookjudge}" = "hookjudge" ]; then
  curl -sf "$JUDGE/status" > /tmp/stack-judge.json || fail "the brain's ledger is unreadable"
  python3 scripts/assert_stack.py /tmp/stack-judge.json /tmp/stack-sink.log || fail "the stack ran but produced the wrong answer"
else
  echo "STACK_BRAIN=${STACK_BRAIN} — hookjudge's own ledger assertions skipped; the dialect ones above still ran"
fi

# ---------------------------------------------------------------------------
# The operator's door, last: an agent works what the loop above left waiting,
# as far as a person allows. Last because it ADDS to the ledger and to the
# sink — a hand-over is a card people receive — and the counts above are exact.
# Everything the human loop did above is the control: the same boards, the same
# presses, untouched by there being an agent at the door now.
# ---------------------------------------------------------------------------
step "an agent works the queue through the operator's door; a person still holds everything"
# The two keys the way their CONTAINERS see them (see PROBE_TOKEN above for why).
DOOR_LEASH="$(docker compose exec -T hookstack printenv HOOKSTACK_ADMIN_TOKEN 2>/dev/null || true)"
python3 scripts/smoke_operator_door.py --door "$DOOR" --relay "$RELAY" --judge "$JUDGE" --probe "$PROBE" \
  --probe-token "$PROBE_TOKEN" --leash "$DOOR_LEASH" --cli "$DOOR_CLI" \
  || fail "the operator's door did not carry an agent from shadow to a person's attention"
# The hand-over's card, where an operator would have read it.
for _ in $(seq 1 30); do
  docker compose logs --no-log-prefix sink > /tmp/stack-sink-door.log 2>&1 || true
  grep -q 'Handed to you' /tmp/stack-sink-door.log && break
  sleep 1
done
grep -q 'Handed to you' /tmp/stack-sink-door.log || fail "the hand-over never reached the sink — the operator door or its route is not wired"
grep -q 'handed this over' /tmp/stack-sink-door.log || true
echo "the sink holds the hand-over card, as the chat would have received it"

printf '\n\033[1;32mSTACK GREEN\033[0m\n'
