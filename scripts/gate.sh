#!/usr/bin/env bash
# The whole-repo gate: run every component's OWN gate, then the stack checks
# that no component gate covers (ci-stack's docs/design/notes/locks quartet).
#
# This wrapper delegates — it never replicates a check. Each component's
# scripts/gate.sh is the exact CI replica for that component, pinned by its
# own test_gate_matches_ci contract; duplicating the list here would just be
# a second copy to drift. Two red pushes happened because a cross-component
# change ran one component's tests and nobody ran the other's gate — this is
# the single entry point that makes "before every push" one command.
#
# Usage:
#   bash scripts/gate.sh                       # all components + stack checks
#   bash scripts/gate.sh hookjudge hookrelay   # just the ones you touched
#
# CI-only (both need docker): each workflow's docker-build job, stack-smoke.
set -euo pipefail
cd "$(dirname "$0")/.."

COMPONENTS=("$@")
[ ${#COMPONENTS[@]} -gt 0 ] || COMPONENTS=(hookrelay hookjudge hookprobe hookstack)

for c in "${COMPONENTS[@]}"; do
  [ -f "$c/scripts/gate.sh" ] || { echo "unknown component: $c"; exit 2; }
  printf '\033[1m════ %s ════\033[0m\n' "$c"
  (cd "$c" && bash scripts/gate.sh)
done

printf '\033[1m════ stack ════\033[0m\n'
python3 scripts/check-docs.py
python3 scripts/assert_design.py
python3 scripts/assert_mount_aware.py
python3 scripts/assert_agent_notes.py
# The deployed configs' GRAPH, not their schema — assert_shadow_config.py already
# answers "does it boot". hookrelay's /topology computes the three defects a
# schema cannot see and REPORTS them, because a config reload that could be
# refused is one nobody can iterate an orchestration behind. A gate is the other
# situation: the loop that feeds a brain its own output was guarded by four
# comments in two files, which is the sign a comment was the wrong mechanism.
#
# hookrelay's venv, like the bridge lint below: this needs yaml and the pipe's
# own package, and a check that skips when an interpreter lacks them is a check
# that passes by finding nothing.
hookrelay/.venv/bin/python scripts/assert_topology.py
# scripts/assert_watch_signed.py, against the pipe's ledger of a REAL round
# (2026-09-04, one watch signal) and an empty signer ledger. Inverted on
# purpose — the checker must FAIL here, so this asserts the failure — because a
# checker that has quietly stopped catching anything looks exactly like one
# with nothing to catch. The rest lives in hookrelay/tests/test_watch_signed.py;
# the LIVE check runs in the patrol timer, once per tick.
if hookrelay/.venv/bin/python scripts/assert_watch_signed.py \
     --ledger scripts/fixtures/watch-signed/unsigned-ledger.json \
     --signer-ledger scripts/fixtures/watch-signed/empty-signals.jsonl \
     --since 1788510500 --source watch >/dev/null 2>&1; then
  echo "  FAIL  assert_watch_signed.py passed a signal the signer never signed" >&2
  exit 1
fi
echo "watch signed: the checker still catches a signal that went around the signer"

# The same argument aimed at the SUITE. A green suite proves the code passes its
# tests; it does not prove the tests would catch the code being wrong, which is
# this repository's recurring bug shape — a boundary described everywhere and
# absent in fact. This breaks twelve containment claims on purpose and requires
# a test to notice each one. ~9s, because each mutation runs only the files that
# claim to protect it.
python3 scripts/assert_guards_are_tested.py

# The judge's prompt is versioned and hash-bound to its safety scenarios: a
# prompt edited without re-reviewing them fails here on the hash. Offline (the
# rule floor needs no model); the model's own behaviour is the golden set the
# deploy gate replays. hookjudge's venv, for its package.
hookjudge/.venv/bin/python scripts/assert_prompt_contract.py

# This repository is public. Without .estate-identifiers this SKIPs; copy
# .estate-identifiers.example and fill it in, or set ESTATE_PATTERNS_FILE. CI
# writes the file from a repository secret with ESTATE_GUARD_REQUIRED=1, so a
# missing list fails there instead of passing quietly.
python3 scripts/assert_no_estate_identifiers.py
# Runs here and not inside a component gate on purpose: it compares three
# services' requirements.txt against their locks, and the component that forgot
# to relock is often not the component being tested. Cheap and offline — it
# resolves nothing, it only reads the two files (see the script for what that
# does and does not catch).
python3 scripts/assert_locks.py
# The same two-files-one-truth shape one level down: each service's CI pin and
# the release gate matrix against its Dockerfile's FROM. ci-hookprobe.yml said
# 3.12 beside a comment claiming to test what ships while the image was 3.14;
# nothing read a workflow and a Dockerfile together (2026-10-06).
python3 scripts/assert_python_pins.py
# Also a cross-service check, and for the same reason: it weighs the pipe and
# the brain against the ceilings their own READMEs state. A component gate could
# hold its own number, but not the fact that all three are measured the same way
# and that only two of them are capped.
python3 scripts/assert_weight.py
# Every headline number, in one of two classes: reproducible here (run NOW, and
# fail if it has stopped holding) or measured on the retired deployments and
# named as such. The venvs the component gates just built are what make the two
# pytest-backed claims a real run rather than a skip.
python3 scripts/reproduce_claims.py
# And whether the settings each service reads can be SET on a deployment. There
# is no env_file: the compose `environment:` block is the whole of what reaches a
# container, so a knob no compose names is a default with a docstring — which is
# what 34 of them were on 2026-09-10, every one documented as settable. Cross-
# service because the composes are, and because the same mistake landed in two
# services on one afternoon.
python3 scripts/assert_knobs_are_reachable.py
# Four services build one image tag, and the tag is whichever build ran last.
# probe-watch's build passed no kubectl version, so from 2026-09-29 the work
# image had no kubectl and two nodes measured nothing on their cluster side for
# ten days while every gate was green.
python3 scripts/assert_shared_images_build_alike.py
# Cross-service for the same reason again: it compares one helper's body against
# the copy of it living in another service. `Live.watcher_count` had already gone
# missing from one of three copies, and verify_signature had stripped its
# timestamp in the pipe but not in the brain — neither noticed by anything.
python3 scripts/assert_copies.py
# Cross-service for the third time in two days: three separate places quietly held
# three opinions about which end of a list the newest row goes. /v1/audit served
# newest LAST and said so in a UI label, which made an inherited JSONL append order
# look like a decision.
python3 scripts/assert_ordering.py
# The enumerable half of doc drift. A doc audit found four statements that had
# become false and five features written down nowhere; three of the four were
# prose about behaviour, which nothing can check — the fourth was "Five kinds
# exist" over a tuple of six, and that class is this check.
python3 scripts/assert_docs.py
# The reference tables are GENERATED from settings.py and the route handlers, so a
# description cannot drift from the code that defines it. This asserts the
# committed output still matches — the same contract requirements.lock has.
python3 scripts/gen_reference.py --check
# The site's two front pages are the READMEs re-addressed (scripts/gen_front_pages.py).
python3 scripts/gen_front_pages.py --check
# The root shell scripts run where nobody watches — backup from cron at 04:15,
# smoke from a deploy checklist — and hookprobe's patrol.sh once shipped
# unparseable because only ITS component gate ran bash -n. Same lesson, wider
# net: a script that cannot parse must fail here, not at 04:15.
find scripts deploy -name '*.sh' -print0 | xargs -0 -r -n1 bash -n
echo "shell: every root script parses"
# The bridge was checked by NOTHING — not compiled, not linted, not typed, not
# tested — while being a live production component on the card-callback path. It
# is not inside a service package, so no component gate reaches it, and the stack
# checks had never been told to look. Same shape as the shell scripts, found the
# same way: by editing it and asking what would have caught a typo.
#
# hookrelay's venv supplies ruff because the pipe owns the other half of this
# protocol. Not guarded by an `if` — a check that skips when a tool is missing is
# a check that passes by finding nothing.
step_bridge() { printf '\n\033[1;34m── %s\033[0m\n' "$1"; }
step_bridge "the checks themselves are held to the standard they enforce"
# scripts/ was the one directory nothing checked — no ruff config resolved above
# it, so it fell back to a rule set nobody chose and fifteen files carried a
# shebang without an executable bit for their whole life. The root ruff.toml
# gives it the services' rules; this runs them.
hookrelay/.venv/bin/python -m ruff check scripts
hookrelay/.venv/bin/python -m ruff format --check scripts
for f in scripts/*.py; do
  head -1 "$f" | grep -q '^#!' && [ ! -x "$f" ] && { echo "$f has a shebang and no executable bit"; exit 1; }
done
hookrelay/.venv/bin/python -m pytest -q scripts/tests
echo "scripts: OK"


step_bridge "the sidecars and the watch wrapper parse, lint and hold their lists"
# Four single-file containers sharing deploy/sidecars/common.py, reached by no
# component gate, each in the path of something an agent does: the egress
# proxy, the MCP gate, the watch signer, the console ingress. deploy/watch is
# the scanner and the wrapper the watcher runs; its tests cover the one
# decision the wrapper makes.
python3 -m compileall -q deploy/sidecars deploy/watch skills/weekly-review
hookrelay/.venv/bin/python -m ruff check deploy/sidecars deploy/watch skills/weekly-review
hookrelay/.venv/bin/python -m ruff format --check deploy/sidecars deploy/watch skills/weekly-review
hookrelay/.venv/bin/python -m pytest -q deploy/sidecars/tests deploy/watch/tests skills/weekly-review/tests
echo "sidecars + watch wrapper + weekly-review: OK"

step_bridge "the lark bridge parses and lints"
python3 -m compileall -q deploy/lark-bridge
hookrelay/.venv/bin/python -m ruff check deploy/lark-bridge
hookrelay/.venv/bin/python -m ruff format --check deploy/lark-bridge
# The renderer and the protocol door have tests of their own, and the pipe's
# test_bridge_channel.py asserts the same fixture — the contract is checked from
# both ends (docs/bridge-protocol.md).
hookrelay/.venv/bin/python -m pytest -q deploy/lark-bridge/tests
echo "lark-bridge: OK"

# A Dockerfile is the one file no test opens. `COPY hookjudge/examples/` was
# correct read from the repo root and wrong for a build context of hookjudge/,
# and nothing local said so: the gates passed, the tag went out, and the
# release job found it eleven seconds after CI had already failed. `docker
# build --check` does NOT catch a missing COPY source — measured; it reports
# "no warnings found" on exactly this — so only a real build does.
#
# One second with a warm layer cache, and the release workflow builds these
# anyway. hookprobe is deliberately absent: its image carries Node, apt
# packages and the Claude CLI, so a cold build is minutes, and a gate people
# start skipping protects nothing. Its own CI job covers it.
#
# The gate needs the build to succeed and nothing from the image, so `-q`
# printed an ID that `>/dev/null` threw away and the image stayed. On a
# containerd image store every build hands back a new one, cached or not —
# measured 2026-11-25: three builds of one context, three IDs — so each gate
# left two untagged images behind, and the first prune of the machine that
# runs this gate most found 59. The gate now drops what it built, and only
# that: an image that carries a tag, or that a container uses, stopped or
# running, stays. On a store where a warm build hands back the ID of an image
# that already exists — one the work stack may run under a tag — the ID is
# no proof that the gate made it.
build_and_drop() {
  local id
  id="$(docker build -q "$1")" || return
  if [ "$(docker image inspect -f '{{len .RepoTags}}' "$id" 2>/dev/null)" = "0" ] \
     && [ -z "$(docker ps -aq --filter ancestor="$id")" ]; then
    docker image rm "$id" >/dev/null 2>&1 || :
  fi
}
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  echo "docker build (hookrelay, hookjudge, hookstack)"
  build_and_drop ./hookrelay
  build_and_drop ./hookjudge
  build_and_drop ./hookstack
  echo "images build: OK"
else
  echo "docker not available — image builds skipped (CI still runs them)"
fi

printf '\033[1;32mSTACK GATE GREEN\033[0m — every component gate + the stack checks.\n'
