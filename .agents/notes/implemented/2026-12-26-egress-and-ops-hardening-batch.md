---
title: The rest of the hardening batch, and an agent-run deployment runbook
status: implemented
date: 2026-12-26
scope: stack
---

## Decision

After credential-bound TLS inspection landed, the remaining practices from the reference deployment
were ported in one batch:

- **Read-only proxy** — `deploy/sidecars/ro_proxy.py` runs inside `doors` on
  `:8091` with `ro-proxy`, `github-proxy`, `jira-proxy`, `grafana-proxy`
  aliases. Real upstream credentials live under `work-data/ro-proxy/creds/`
  (mounted into `doors` only); probes hold a per-upstream client token. Methods
  and full paths are allowlisted, override headers/query parameters refused, no
  redirects followed, a disabled upstream never falls back.
  `scripts/ro-proxy-init.py` scaffolds config/token/credential files.
- **Lark webhook pinning and redaction** — `tls_gate.py` inspects
  `open.larksuite.com`: only `/open-apis/bot/v2/hook/<token>` POSTs whose token
  hashes to `lark-webhooks.sha256` pass, other paths are GET/HEAD only.
  `hookprobe/redact.py` gained Lark `access_key=`/`ticket=` and Telegram bot
  token patterns.
- **Egress alarms and ledger rotation** — `proxy.py` sends refusals whose
  reason is in `EGRESS_ALARM_REASONS` to `EGRESS_ALARM_URL` (defaults to
  `HOOKPROBE_ALARM_URL`), rate-limited and folded; `common.Ledger` rotates at
  `EGRESS_LEDGER_MAX_BYTES` with `EGRESS_LEDGER_BACKUPS`. `scripts/audit_egress.py`
  summarises the ledger.
- **Netguard** — `deploy/sidecars/netguard.sh` plus
  `hookprobe/deploy/docker-compose.netguard.yml` (and `iptables` in the probe
  image) gives the prod compose an opt-in default-deny OUTPUT chain that
  verifies itself, drops `NET_ADMIN`/`SETPCAP` and switches to `hookprobe`.
- **Weekly review** — `skills/weekly-review/` ports the reference deployment's read-only
  review skill to hookstack's ledgers/containers (`collect.py`,
  `config_diff.py`, `redact.py`, `SKILL.md`), with tests wired into the stack
  gate and ci-stack.
- **Private pre-commit check** — `scripts/check-private.py` checks tracked and
  untracked-by-git files against `.private-terms`, `.env` credential values and
  credential shapes without printing matches; `.private-terms.example` and
  `.gitignore` carry the template.
- **Prod parity and checks** — `hookprobe/deploy/docker-compose.prod.yml`
  mounts the generated TLS dirs, sets `EGRESS_INSPECT_DIR`, `EGRESS_CA_CERT`
  and the ledger volume; `scripts/doctor.py` and `deploy_preflight.py` warn when
  a provider credential has no inspection and refuse when inspection is enabled
  with missing files.
- **Agent runbook** — `docs/agent-deploy.md` and `docs/zh/agent-deploy.md`
  give the deploying agent the rules, questions, file layout, enable/verify
  commands and day-2 habits.

## Why

Each gap had a concrete incident shape in the reference deployment: real upstream tokens that
can write sitting in a mount the agent can read, a refused off-list request only
visible in a container log that leaves with the container, webhook URLs that are
themselves the credential, a deployment where proxy variables are policy not
topology, and review/private-content practices that only work if they are
written down. Keeping the hardening opt-in where it changes topology (TLS
inspection, netguard, ro-proxy upstreams) avoids breaking existing deploys while
making the hardened path one command away.

## Consequences

- `doors` now binds a fourth listener and needs a `/ro-proxy` mount; an empty
  config dir is valid and every request gets 421 until an upstream is added.
- The stack gate and ci-stack now run `skills/weekly-review/tests` alongside the
  sidecar tests; `deploy/sidecars/tests` grew netguard, ro-proxy, alarm,
  rotation, Lark and script tests.
- `check-private.py` is advisory until installed as a pre-commit hook; nothing
  enforces `.private-terms` on a machine that does not run it.
- Prod TLS inspection still relies on the operator adding the matching CA
  trust for non-Node clients; the compose supplies `NODE_EXTRA_CA_CERTS` and
  the generator patches AWS/kube configs it can find. Netguard is an override,
  not the default prod compose, so the policy-only residual named in
  `docs/containment.md` remains unless that override is used.
