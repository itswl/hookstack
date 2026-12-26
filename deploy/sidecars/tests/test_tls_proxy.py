"""The proxy's wiring of tls_gate.py: opt-in, fail-closed, and plain HTTP to an
inspected host is refused before the allowlist can tunnel it."""

from __future__ import annotations

import importlib
import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _generated(directory: Path) -> Path:
    directory.mkdir()
    config = directory / "ca.cnf"
    config.write_text(
        "[req]\ndistinguished_name=dn\nx509_extensions=v3\nprompt=no\n"
        "[dn]\nCN=test egress CA\n"
        "[v3]\nbasicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign,cRLSign\n"
        "subjectKeyIdentifier=hash\nnameConstraints=critical,permitted;DNS:amazonaws.com,permitted;DNS:api.anthropic.com\n"
    )
    key, crt = directory / "ca.key", directory / "ca.crt"
    subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(key)], check=True)
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-new",
            "-sha256",
            "-days",
            "30",
            "-key",
            str(key),
            "-config",
            str(config),
            "-out",
            str(crt),
        ],
        check=True,
        capture_output=True,
    )
    config.unlink()
    (directory / "aws-key-ids").write_text("AKIAEXAMPLE000000OUR\n")
    (directory / "api-keys.sha256").write_text("0" * 64 + "\n")
    (directory / "key-hosts").write_text("api.anthropic.com\n")
    return directory


def _reload(monkeypatch, tmp_path: Path, inspect_dir: str):
    monkeypatch.setenv("EGRESS_ALLOW", "api.anthropic.com,example.test")
    monkeypatch.setenv("EGRESS_PORTS", "80,443")
    monkeypatch.setenv("EGRESS_INTERNAL", "")
    monkeypatch.setenv("EGRESS_LEDGER", str(tmp_path / "egress.jsonl"))
    monkeypatch.setenv("EGRESS_INSPECT_DIR", inspect_dir)
    sys.modules.pop("tls_gate", None)
    import proxy

    return importlib.reload(proxy)


def test_inspection_is_off_by_default_and_fails_closed_when_enabled(tmp_path, monkeypatch) -> None:
    p = _reload(monkeypatch, tmp_path, "")
    assert p.GATE is None
    p = _reload(monkeypatch, tmp_path, str(tmp_path / "missing"))
    try:
        p.build()
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("a missing inspection dir must stop the doors container")


def test_gate_loads_and_covers_aws_and_key_hosts(tmp_path, monkeypatch) -> None:
    generated = _generated(tmp_path / "egress-tls")
    monkeypatch.setenv("EGRESS_TMP_DIR", str(tmp_path / "not-created-yet"))
    p = _reload(monkeypatch, tmp_path, str(generated))
    server = p.build()
    try:
        assert p.GATE is not None
        assert p.GATE.applies_to("sts.amazonaws.com")
        assert p.GATE.applies_to("api.anthropic.com")
        assert not p.GATE.applies_to("example.test")
        assert (tmp_path / "not-created-yet").is_dir()
    finally:
        server.server_close()


def test_plain_http_to_an_inspected_host_is_refused(tmp_path, monkeypatch) -> None:
    generated = _generated(tmp_path / "egress-tls")
    p = _reload(monkeypatch, tmp_path, str(generated))
    server = p.build()
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    try:
        with socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=5) as client:
            client.sendall(b"GET http://api.anthropic.com/v1/messages HTTP/1.1\r\nHost: api.anthropic.com\r\n\r\n")
            first = client.recv(200).decode("latin-1").splitlines()[0]
    finally:
        server.shutdown()
        server.server_close()
    assert first.startswith("HTTP/1.1 403")
    row = json.loads((tmp_path / "egress.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert row["event"] == "egress.refused" and "inspected" in row["why"]
    assert os.environ.get("EGRESS_INSPECT_DIR") == str(generated)
