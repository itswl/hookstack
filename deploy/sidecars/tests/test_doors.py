"""One process, every door: the entrypoint binds the proxy, the read-only proxy,
the gate and every ingress route before anything serves, from one environment."""

from __future__ import annotations

import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_the_entrypoint_binds_all_four_from_one_environment(monkeypatch, tmp_path):
    ports = [_free_port() for _ in range(5)]
    monkeypatch.setenv("EGRESS_PORT", str(ports[0]))
    monkeypatch.setenv("EGRESS_ALLOW", "example.test")
    monkeypatch.setenv("EGRESS_INSPECT_DIR", "")
    monkeypatch.setenv("MCPGATE_PORT", str(ports[1]))
    monkeypatch.setenv("MCPGATE_UPSTREAM", "http://127.0.0.1:1/mcp/")
    monkeypatch.setenv("MCPGATE_CLIENT_WATCH_TOKEN", "watch-token-long-enough")
    monkeypatch.setenv("MCPGATE_CLIENT_WATCH_TOOLS", "chat.list_*")
    monkeypatch.setenv("ROPROXY_PORT", str(ports[2]))
    monkeypatch.setenv("ROPROXY_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ROPROXY_CREDS_ROOT", str(tmp_path / "creds"))
    monkeypatch.setenv("ROPROXY_LEDGER_DIR", str(tmp_path / "ledger"))
    monkeypatch.setenv("INGRESS_FORWARD", f"{ports[3]}:probe-plan:8088,{ports[4]}:probe-watch:8088")
    for name in ("proxy", "ro_proxy", "gate", "forward", "doors"):
        sys.modules.pop(name, None)  # each reads its environment at import or at build
    import doors

    bound = doors.servers()
    try:
        assert sorted(server.server_address[1] for server in bound) == sorted(ports)
        assert len(bound) == 5
    finally:
        for server in bound:
            server.server_close()
