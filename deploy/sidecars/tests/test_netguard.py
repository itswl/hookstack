"""netguard.sh: parses, builds the expected deny rules, and fails closed."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "netguard.sh"


def test_netguard_shell_parses() -> None:
    done = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_dry_run_names_the_chain_proxy_ports_and_default_deny() -> None:
    env = {
        **os.environ,
        "NETGUARD_DRY_RUN": "1",
        "NETGUARD_CHAIN": "TEST-GUARD",
        "NETGUARD_PROXY_PORTS": "8888 1080",
    }
    done = subprocess.run(["bash", str(SCRIPT), "python", "-m", "hookprobe"], capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    out = done.stdout
    assert "chain=TEST-GUARD proxy=egress-proxy:8888 1080" in out
    assert "ESTABLISHED,RELATED" in out and "tcp-reset" in out and "REJECT" in out
    assert "exec: python -m hookprobe" in out
