#!/usr/bin/env bash
# The full gate — an exact replica of the CI job. Run before every push.
# A local list that is "close enough" is how a red CI arrives as a surprise.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=${PY:-.venv/bin/python}
step() { printf '\n\033[1;34m── %s\033[0m\n' "$1"; }

# Every tool this gate runs is pinned in requirements.txt, so a missing venv
# means the gate silently degrades into "command not found" — or worse, picks
# up whatever versions happen to be on PATH and disagrees with CI. Say what to
# do instead of failing on a bare path.
if [ ! -x "$PY" ]; then
  printf '\033[1;31mno interpreter at %s\033[0m\n\n' "$PY"
  printf 'One-time setup for this service:\n\n'
  printf '  python3 -m venv .venv\n'
  printf '  .venv/bin/python -m pip install -r requirements.txt\n\n'
  printf 'Or point the gate at your own: PY=/path/to/python bash scripts/gate.sh\n'
  exit 1
fi

step "compileall (syntax, every file)"
$PY -m compileall -q hookstack tests

step "ruff check"
$PY -m ruff check hookstack tests

step "ruff format --check"
$PY -m ruff format --check hookstack tests

step "mypy (types)"
$PY -m mypy hookstack

step "bandit (static security scan)"
$PY -m bandit -q -r hookstack

step "pytest (with a coverage floor)"
# The floor is a REGRESSION catch, not a target: set just below what the suite
# covers today, so a change that deletes tests or leaves a branch unreached fails
# the gate instead of quietly lowering the number. hookstack measured 97% when
# this step was added; `--cov-fail-under` is the part that must not move.
$PY -m pytest -q --cov=hookstack --cov-fail-under=90

step "pip-audit (known-vulnerable dependencies)"
$PY -m pip_audit --progress-spinner off

printf '\n\033[1;32mGATE GREEN\033[0m — matches the CI job.\n'
