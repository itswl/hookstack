"""The read-only proxy: real upstream credentials stay in doors, clients get a token."""

from __future__ import annotations

import io
import json
import socket
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ro_proxy  # noqa: E402

CFG = {
    "upstream": "https://grafana.example.invalid",
    "allow": [{"method": "GET", "path": "/api/health"}],
    "connect_check_timeout": 5,
    "unreachable_hint": "VPN is down",
}


def upstream(port: int | None = None, ledger_dir: Path | None = None) -> ro_proxy.Upstream:
    up = ro_proxy.Upstream("grafana", dict(CFG), str(ledger_dir) if ledger_dir else None)
    if port is not None:
        up.address = ("127.0.0.1", port)
    return up


def test_slow_dns_answers_within_the_bound_and_is_cached(monkeypatch, tmp_path):
    up = upstream(ledger_dir=tmp_path)

    def slow(*_args, **_kwargs):
        time.sleep(3)
        raise socket.gaierror

    monkeypatch.setattr(socket, "getaddrinfo", slow)
    started = time.monotonic()
    assert up.unreachable() == "DNSTimeout"
    assert time.monotonic() - started < ro_proxy.DNS_CHECK_SECONDS + 0.5
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: (_ for _ in ()).throw(AssertionError("cached")))
    assert up.unreachable() == "DNSTimeout"


class BrokenWriter:
    def write(self, _data: bytes) -> int:
        raise BrokenPipeError

    def flush(self) -> None:
        pass


def _handler(path: str, host: str = "grafana-proxy:8091", method: str = "GET", headers: dict | None = None):
    handler = ro_proxy.Proxy.__new__(ro_proxy.Proxy)
    handler.command, handler.path = method, path
    handler.headers = {"Host": host, "Authorization": "Bearer tok", **(headers or {})}
    handler.request_version, handler.requestline = "HTTP/1.1", f"{method} {path} HTTP/1.1"
    handler.client_address, handler.close_connection = ("127.0.0.1", 1), False
    handler._headers_buffer = []
    handler.wfile = io.BytesIO()
    return handler


class FakeResponse:
    status = 200

    def __init__(self) -> None:
        self.headers = {"Content-Type": "application/json"}

    def read(self, _n: int = -1) -> bytes:
        return b"{}"

    def close(self) -> None:
        pass


def test_deny_records_before_answering_even_if_the_client_left(tmp_path):
    up = upstream(ledger_dir=tmp_path)
    up.client_token, up.auth = "tok", "Bearer upstream"
    handler = _handler("/api/health")
    handler.wfile = BrokenWriter()
    with pytest.raises(BrokenPipeError):
        handler._deny(up, 503, "cannot reach upstream", time.monotonic())
    rows = [json.loads(line) for line in (tmp_path / "grafana.jsonl").read_text().splitlines()]
    assert [(r["decision"], r["status"]) for r in rows] == [("deny", 503)]


def test_unknown_host_and_wrong_token_are_refused(tmp_path, monkeypatch):
    up = upstream(ledger_dir=tmp_path)
    up.client_token, up.auth = "tok", "Bearer upstream"
    monkeypatch.setattr(ro_proxy.Proxy, "unrouted", ro_proxy.Ledger(str(tmp_path / "_unrouted.jsonl")))
    with mock.patch.dict(ro_proxy.Proxy.upstreams, {"grafana": up}, clear=True):
        start = time.monotonic()
        assert _handler("/api/health", host="evil-proxy:8091")._route(start) is None
        handler = _handler("/api/health", headers={"Authorization": "Bearer wrong"})
        handler.headers = {"Host": "grafana-proxy:8091", "Authorization": "Bearer wrong"}
        assert handler._route(start) is None
    rows = [json.loads(line) for line in (tmp_path / "grafana.jsonl").read_text().splitlines()]
    assert sorted(r["status"] for r in rows) == [401]
    unrouted = tmp_path / "_unrouted.jsonl"
    assert unrouted.exists() and "unknown upstream host" in unrouted.read_text()


def test_disabled_upstream_never_falls_back(tmp_path):
    up = upstream(ledger_dir=tmp_path)
    up.problem = "cannot read credential"
    up.client_token = "tok"
    with mock.patch.dict(ro_proxy.Proxy.upstreams, {"grafana": up}, clear=True):
        assert _handler("/api/health")._route(time.monotonic()) is None
    rows = [json.loads(line) for line in (tmp_path / "grafana.jsonl").read_text().splitlines()]
    assert [(r["decision"], r["status"]) for r in rows] == [("deny", 503)]
    assert "cannot read credential" in rows[0]["reason"]


def test_raw_utf8_path_is_percent_encoded_before_forwarding(tmp_path):
    up = upstream(ledger_dir=tmp_path)
    up.client_token, up.auth = "tok", "Bearer upstream"
    up.unreachable = lambda: ""
    raw = "/api/health?q=" + "测试".encode().decode("iso-8859-1") + "&a=%20b"
    handler = _handler(raw)
    seen: list[str] = []

    def fake_open(request, timeout=None):  # noqa: ANN001, ARG001
        seen.append(request.full_url)
        return FakeResponse()

    up.opener = mock.Mock(open=fake_open)
    with mock.patch.dict(ro_proxy.Proxy.upstreams, {"grafana": up}, clear=True):
        handler._forward()
    assert seen == ["https://grafana.example.invalid/api/health?q=%E6%B5%8B%E8%AF%95&a=%20b"]
    assert b" 200 " in handler.wfile.getvalue().split(b"\r\n", 1)[0]
    rows = [json.loads(line) for line in (tmp_path / "grafana.jsonl").read_text().splitlines()]
    assert [(r["decision"], r["status"], r["path"]) for r in rows] == [
        ("allow", 200, "/api/health?q=%E6%B5%8B%E8%AF%95&a=%20b")
    ]


def test_method_override_and_suspicious_paths_are_refused_before_any_upstream_call(tmp_path):
    up = upstream(ledger_dir=tmp_path)
    up.client_token, up.auth = "tok", "Bearer upstream"
    up.unreachable = lambda: ""
    called: list[str] = []
    up.opener = mock.Mock(open=lambda *a, **k: called.append("x") or FakeResponse())
    for path in ("/api/health?_method=DELETE", "/api/../admin", "/api//health"):
        handler = _handler(path)
        with mock.patch.dict(ro_proxy.Proxy.upstreams, {"grafana": up}, clear=True):
            handler._forward()
        assert b" 403 " in handler.wfile.getvalue().split(b"\r\n", 1)[0]
    assert called == []


def test_unexpected_forward_error_is_answered_and_recorded(tmp_path):
    up = upstream(ledger_dir=tmp_path)
    up.client_token, up.auth = "tok", "Bearer upstream"
    up.unreachable = lambda: ""
    up.opener = mock.Mock(open=mock.Mock(side_effect=ValueError("boom")))
    handler = _handler("/api/health")
    with mock.patch.dict(ro_proxy.Proxy.upstreams, {"grafana": up}, clear=True):
        handler._forward()
    assert b" 502 " in handler.wfile.getvalue().split(b"\r\n", 1)[0]
    rows = [json.loads(line) for line in (tmp_path / "grafana.jsonl").read_text().splitlines()]
    assert [(r["decision"], r["status"]) for r in rows] == [("deny", 502)]


def test_missing_credentials_disable_only_that_upstream(tmp_path):
    config = tmp_path / "config"
    creds = tmp_path / "creds"
    ledger = tmp_path / "ledger"
    config.mkdir()
    (config / "github.json").write_text(
        json.dumps({"upstream": "https://api.github.com", "allow": [{"method": "GET", "path": "/.*"}]})
    )
    (config / "jira.json").write_text(
        json.dumps({"upstream": "https://jira.example.invalid", "allow": [{"method": "GET", "path": "/.*"}]})
    )
    for name in ("github", "jira"):
        folder = creds / f"{name}-proxy"
        folder.mkdir(parents=True)
        (folder / "client-token").write_text(f"{name}-client-token\n")
    (creds / "github-proxy" / "upstream-authorization").write_text("Bearer real-token\n")
    loaded = ro_proxy.load_upstreams(str(config), str(creds), str(ledger))
    assert loaded["github"].problem == ""
    assert "cannot read" in loaded["jira"].problem


def test_bad_config_refuses_to_load(tmp_path):
    with pytest.raises(SystemExit):
        ro_proxy.Upstream(
            "x", {"upstream": "https://x.invalid", "allow": [{"method": "PUT", "path": "/.*"}]}, str(tmp_path)
        )
    with pytest.raises(SystemExit):
        ro_proxy.Upstream(
            "x", {"upstream": "https://x.invalid", "allow": [{"method": "POST", "path": "/.*"}]}, str(tmp_path)
        )
