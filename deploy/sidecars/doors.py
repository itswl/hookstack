#!/usr/bin/env python3
"""The doors between the two networks, in one container.

The egress proxy (proxy.py), the read-only proxy (ro_proxy.py), the MCP gate
(gate.py) and the console ingress (forward.py) are the things that sit on BOTH
networks: the probes' internal one and the host-facing one. Each is a
stateless stdlib server; three of them were separate containers until
2026-10-06, and the read-only proxy came from the reference design on 2026-12-26. This
runs all of them in one process — one mount, one restart policy — and changes
nothing about what each refuses: the proxy still holds the allowlist, the
read-only proxy holds the real upstream credentials and read-only paths, the
gate holds the tool lists, the ingress forwards only where it was told. The
container keeps the old service names as network aliases, so the probes' proxy
variables, their MCP config and every document that names `egress-proxy`,
`mcp-gate` or `probe-ingress` still resolve; `ro-proxy` is the fourth alias.

What is NOT merged: the watch signer. It holds the door's secret and sits on
the probes' network only, with no route to the host — a process that also
carried the proxy's reach would carry that reach for the secret too.

One process failing takes the doors down together; they are stateless and
`restart: unless-stopped` brings them back as one. The gate's and read-only
proxy's ledgers are the only things written, into their own volume.
"""

from __future__ import annotations

import sys
import threading

import forward
import gate
import proxy
import ro_proxy


def servers() -> list:
    """All doors bound, none serving yet; a port that cannot be had raises here
    and stops the container, before anything answers."""
    return [proxy.build(), ro_proxy.build(), gate.build(), *forward.build()]


def main() -> int:
    bound = servers()
    for server in bound[1:]:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.current_thread().name = "doors"
    bound[0].serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
