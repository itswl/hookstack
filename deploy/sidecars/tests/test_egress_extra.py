"""Egress ledger rotation and the out-of-band refusal alarm."""

from __future__ import annotations

import importlib
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import common  # noqa: E402


def test_ledger_rotates_at_the_cap_and_keeps_backups(tmp_path):
    ledger = common.Ledger(str(tmp_path / "egress.jsonl"), max_bytes=120, backups=2)
    for index in range(6):
        ledger.write(event="egress.refused", n=index, pad="x" * 20)
    files = sorted(p.name for p in tmp_path.iterdir())
    assert files == ["egress.jsonl", "egress.jsonl.1", "egress.jsonl.2"]
    assert 'n": 5' in (tmp_path / "egress.jsonl").read_text(encoding="utf-8")
    assert 'n": 4' in (tmp_path / "egress.jsonl.1").read_text(encoding="utf-8")
    assert 'n": 3' in (tmp_path / "egress.jsonl.2").read_text(encoding="utf-8")


def test_ledger_with_zero_backups_truncates_instead_of_keeping_history(tmp_path):
    ledger = common.Ledger(str(tmp_path / "calls.jsonl"), max_bytes=80, backups=0)
    for index in range(4):
        ledger.write(event="call.forwarded", n=index, pad="x" * 20)
    assert [p.name for p in tmp_path.iterdir()] == ["calls.jsonl"]
    assert 'n": 3' in (tmp_path / "calls.jsonl").read_text(encoding="utf-8")


def test_alarm_is_rate_limited_and_folds_suppressed_count(monkeypatch, tmp_path):
    def _with(extra: str = "") -> object:
        monkeypatch.setenv("EGRESS_ALLOW", "example.com")
        monkeypatch.setenv("EGRESS_PORTS", "443")
        monkeypatch.setenv("EGRESS_INTERNAL", "")
        monkeypatch.setenv("EGRESS_LEDGER", str(tmp_path / "egress.jsonl"))
        monkeypatch.setenv("EGRESS_INSPECT_DIR", "")
        monkeypatch.setenv("EGRESS_ALARM_URL", "http://alarm.invalid/hook")
        monkeypatch.setenv("EGRESS_ALARM_MIN_INTERVAL_SECONDS", "300")
        monkeypatch.setenv("EGRESS_ALARM_REASONS", extra)
        sys.modules.pop("proxy", None)
        import proxy

        return importlib.reload(proxy)

    p = _with()
    sent: list[bytes] = []
    done = []

    def fake_post(body: bytes) -> None:
        sent.append(body)
        done.append(json.loads(body))

    p.ALARM._post = fake_post
    p.ALARM.notify("evil.test:443", "not_allowlisted")
    p.ALARM.notify("evil.test:443", "not_allowlisted")
    p.ALARM.notify("evil.test:443", "foreign_credential")
    for _ in range(50):
        if done:
            break
        time.sleep(0.02)
    assert len(done) == 1
    assert "not_allowlisted" in done[0]["content"]["text"]
    # Move the quiet window back and let the next notice fold the two suppressed.
    p.ALARM._last = time.time() - 301
    p.ALARM.notify("evil.test:443", "not_allowlisted")
    for _ in range(50):
        if len(done) == 2:
            break
        time.sleep(0.02)
    assert len(done) == 2 and "2 more folded" in done[1]["content"]["text"]

    p = _with("sni_mismatch")
    p.ALARM._post = fake_post
    done.clear()
    p.ALARM.notify("evil.test", "not_allowlisted")
    time.sleep(0.05)
    assert done == [], "a reason outside EGRESS_ALARM_REASONS is recorded but not alarmed"
