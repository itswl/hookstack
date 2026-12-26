---
title: Estate guard covers every path, TLS inspection is baseline, and work hardening has a live smoke
status: implemented
date: 2026-12-26
scope: stack
---

## Decision

- **Estate guard as its own ci-stack job.** `ci-stack.yml` gained an `estate`
  job that runs on every event, including push-to-main merge commits (the docs
  job still skips those). Pull requests from forks or Dependabot get a named
  note instead of a failure: GitHub does not hand them repository secrets, and
  the previous same-repository condition failed every Dependabot PR for that
  reason. `release.yml`'s stack job also writes `ESTATE_IDENTIFIERS` and runs
  the guard, so a tag cannot ship a tree that skipped the list.
- **Credential-bound TLS inspection is baseline.** `doctor.py` now marks a
  missing `EGRESS_INSPECT_DIR` with a provider credential or Lark webhook as
  MUST, as it does missing generated files, public CA trust and provider-key
  hashes. `deploy_preflight.py` refuses the same conditions instead of printing
  a warning. `scripts/init-work-env.py` scaffolds safe defaults
  (`EGRESS_INSPECT_DIR=/run/egress-tls`, `EGRESS_CA_CERT=/run/egress-tls/ca.crt`)
  along with directories, random secrets and pending user-value keys, never
  overwriting existing lines and never printing values.
- **Live hardening smoke.** `scripts/hardening-smoke.sh` runs `doors.py` on
  `python:3.15-slim` with a generated CA and no external credentials, then
  asserts the container refuses an off-list host, plain HTTP to an inspected
  host, a foreign provider key and a foreign Lark webhook token, enforces
  ro-proxy client-token auth, and writes the expected ledger reasons. It runs
  in the ci-stack stack job and is documented in `STACK.md` and the agent
  deploy runbook.
- **Script tool tests in the gates.** `scripts/tests/test_tools.py` covers the
  init scaffold, preflight/doctor TLS rules and private-content checker; both
  `scripts/gate.sh` and ci-stack run it, and ci-stack lints `scripts/`.

## Why

The estate guard missed merge commits and failed every Dependabot PR for a
GitHub secrets rule rather than a content finding. The TLS inspection was
advised by doctor/preflight but not enforced, so an operator could keep the old
tunnel-only posture while holding a provider key. The unit suites never proved
the actual doors container could mint leaves on a read-only rootfs and refuse a
real TLS request; the live smoke closes that gap without needing a model key.

## Consequences

- Branch and tag protection are not configured by these files; enabling required
  checks on `main` and protecting `v*` tags is a repository-admin action.
- The hardening smoke pulls `python:3.15-slim` and needs Docker; without Docker
  it exits 0 with a skip message (CI's stack job has Docker).
- `init-work-env.py` appends empty lines for operator-owned values, so compose
  intentionally refuses to start until the user fills them.
