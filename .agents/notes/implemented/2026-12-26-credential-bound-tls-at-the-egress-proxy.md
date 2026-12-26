---
title: Credential-bound TLS at the egress proxy, borrowed from the reference deployment
status: implemented
date: 2026-12-26
scope: stack
---

## Decision

`deploy/sidecars/tls_gate.py` lets the egress proxy terminate TLS for
`*.amazonaws.com`, EKS endpoints and the API-key hosts in `key-hosts`, and check
each request against ID/hash allowlists generated on the host by
`scripts/egress-tls.py`. Pass-through 443 tunnels now require the ClientHello
SNI to equal the CONNECT target. Inspection is enabled by
`EGRESS_INSPECT_DIR`; empty keeps the previous tunnel-only behaviour so an
existing work deployment does not fail to boot before its operator has run the
generator. When set, a missing or malformed directory stops the doors container
rather than falling back.

The proxy checks only what a credential may do at an allowlisted host: AWS key
IDs must be registered and S3 stays GET/HEAD; EKS tokens must carry a
registered AWS key ID and k8s access is read-only with Secret values reduced to
table listings; API-key hosts require a registered SHA-256 on every presented key
and drop `Cookie`. The CA private key stays in `work-data/egress-tls/`, mounted
into `doors` only; probes mount the public half from `work-data/egress-public/`.

## Why

The allowlist row in `docs/containment.md` was honest about its gap: it bounds
WHERE, not WHOSE credential. A Bash step that reads someone else's AWS key,
Kubernetes token or provider key out of a log, a ConfigMap or a chat message
could still use it against an allowlisted host. The reference deployment solved this exact
problem (`egress-proxy/tls_gate.py`, `scripts/egress-tls.py`) for a single-agent
deployment; hookstack's doors container is the same kind of forward proxy and
its probes carry the same credential class, several of them.

The generator reads the same `.env`, AWS files and kubeconfigs the work compose
already mounts, so the operator has one command after rotating a credential:
run the script, then recreate `doors` and the probes. Query strings and bodies
are never written to the ledger by the inspected path; method and path only.

## Consequences

- Default-off keeps the upgrade path non-breaking, but an operator who does not
  set `EGRESS_INSPECT_DIR` and `EGRESS_CA_CERT` gets no credential pinning —
  this is opt-in, unlike the reference deployment's mandatory inspection.
- Generating leaves needs `openssl` in the doors container (`python:3.15-slim`
  installs `ca-certificates`, which pulls it in); `Gate.__init__` mints one leaf
  for `sts.amazonaws.com` and each key host at boot, so a missing binary fails
  loudly before serving.
- Clients must trust the generated CA. Node (the Claude CLI) gets
  `NODE_EXTRA_CA_CERTS` from the compose anchor; the script rewrites the work
  AWS configs to `ca_bundle` and the kubeconfigs' cluster CA. Any other client
  that ignores the proxy variables or does not trust the CA bypasses or fails
  the check; the probes' `internal: true` network remains what stands under it.
- Still not stopped: a permitted read at an allowlisted host, an allowlisted
  host that accepts arbitrary bodies without our credential, and anything the
  deployment's own registered credential is authorised to do.
