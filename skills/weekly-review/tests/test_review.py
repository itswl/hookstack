"""skills/weekly-review: serious egress reasons are flagged, noise is normal, redaction works."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
START = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)  # noqa: UP017 — keep py3.9 host tests runnable
END = START + dt.timedelta(days=1)


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SKILL / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


collect = load("collect")
redact = load("redact")


def metrics(**over):
    base = {"containers": {}, "egress": {"not_allowed": []}, "mcp_gate": {}, "ro_proxy": {}}
    return {**base, **over}


def denied(reason, count, new=True, decision="deny"):
    return {
        "decision": decision,
        "reason": reason,
        "host": "h.example",
        "count": count,
        "new": new,
        "first": "a",
        "last": "b",
    }


def test_serious_egress_reasons_are_flagged_and_isolated_misses_are_normal():
    bad, fine = collect.judge(
        metrics(
            egress={
                "not_allowed": [
                    denied("not_allowlisted", 1, new=True),
                    denied("not_allowlisted", 99, new=False),
                    denied("foreign_credential", 1),
                    denied("sni_mismatch", 1),
                    denied("secret_value", 1),
                    denied("unresolvable", 2),
                ]
            }
        ),
        START,
        END,
    )
    assert len(bad) == 3
    assert any("foreign_credential" in line for line in bad)
    assert any("isolated" in line for line in fine)


def test_repeated_new_off_list_host_is_flagged():
    bad, _ = collect.judge(metrics(egress={"not_allowed": [denied("not_allowlisted", 5, new=True)]}), START, END)
    assert len(bad) == 1 and "off-list host" in bad[0]


def test_ro_proxy_and_gate_failures():
    bad, _ = collect.judge(
        metrics(
            ro_proxy={"github": {"allowed": 10, "upstream_rejected": 2}},
            mcp_gate={"watch": {"call.forwarded": 10, "call.failed": 2, "call.refused": 1}},
        ),
        START,
        END,
    )
    assert any("ro-proxy github" in line for line in bad)
    assert any("mcp-gate watch" in line for line in bad)
    assert any("call.refused" in line for line in bad)


def test_containers_and_drift():
    ok = {"status": "running", "health": "healthy", "oom_killed": False, "compose_applied": True}
    bad, _ = collect.judge(
        metrics(containers={"work-doors": ok, "work-sink": {**ok, "compose_applied": False}}), START, END
    )
    assert len(bad) == 1 and "work-sink" in bad[0]
    assert collect.judge(metrics(containers={"work-doors": ok}), START, END)[0] == []


def test_egress_stats_separate_refusals_and_normalise_aws_hosts(tmp_path):
    ledger = tmp_path / "mcp-gate" / "egress.jsonl"
    ledger.parent.mkdir(parents=True)
    rows = [
        {
            "ts": START.timestamp() - 10,
            "event": "egress.refused",
            "target": "old.example:443",
            "why": "not on the egress allowlist",
        },
        {
            "ts": START.timestamp() + 10,
            "event": "egress.refused",
            "target": "new.example:443",
            "why": "not on the egress allowlist",
            "reason": "not_allowlisted",
        },
        {
            "ts": START.timestamp() + 20,
            "event": "egress.tls",
            "host": "ec2.us-east-1.amazonaws.com",
            "decision": "deny",
            "reason": "foreign_credential",
        },
        {
            "ts": START.timestamp() + 30,
            "event": "egress.tls",
            "host": "api.anthropic.com",
            "decision": "allow",
            "method": "POST",
            "target": "/v1/messages",
        },
    ]
    ledger.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    stats = collect.egress_stats(ledger, START, END)
    assert stats["decisions"] == {"deny": 2, "allow": 1}
    hosts = {(r["host"], r["reason"], r["new"]): r["count"] for r in stats["not_allowed"]}
    assert ("new.example", "not_allowlisted", True) in hosts
    assert ("*.amazonaws.com", "foreign_credential", True) in hosts
    assert not any(r["host"] == "old.example" for r in stats["not_allowed"])


def test_redaction_masks_secrets_and_keeps_hex_digests():
    words = ["Acme Internal"]
    text = (
        "Acme Internal saw Bearer abcdefgh12345678 at "
        "https://open.larksuite.com/open-apis/bot/v2/hook/SECRET-TOKEN-123 and "
        "https://x/?ticket=SECRETTICKET1234567890; commit 0123456789abcdef0123456789abcdef01234567; "
        "id ou_abcdefgh1234; key AKIAFAKE000000000000"
    )
    out = redact.redact(text, words)
    for secret in (
        "Acme Internal",
        "abcdefgh12345678",
        "SECRET-TOKEN-123",
        "SECRETTICKET1234567890",
        "ou_abcdefgh1234",
        "AKIAFAKE000000000000",
    ):
        assert secret not in out
    assert "0123456789abcdef0123456789abcdef01234567" in out
