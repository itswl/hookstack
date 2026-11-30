"""Fan out to several brains, gather what each sent back, compare.

The topology this file pins: one alert arrives, the SAME raw payload goes to
N processing systems, each returns its own reading through its own door, and
the ledger assembles the group. Because the input was identical, differences in
what came back are differences in JUDGEMENT — which is the whole point of
running two brains side by side.

Correlation is a CONTRACT, not a requirement: a brain that quotes back the id
it received gets grouped; one that cannot still lands in the ledger, just
unlinked. Both cases are asserted here.
"""

from __future__ import annotations

import json

from hookrelay.config import Config
from hookrelay.pipeline import handle_hook

ALERT = {"title": "Single top-up over 500", "message": "account 42 topped up 920", "state": "alerting"}

# One door in, two brains out, one return door per brain. The shadow brain's
# reading deliberately does NOT continue to the chat group — comparing two
# brains must not double every notification an operator receives.
FANOUT = {
    "templates": [
        {
            "name": "alert-in",
            "title": "{title}",
            "body": "{message}",
            "level": "{state}",
            "level_map": {"alerting": "high"},
        },
        {
            "name": "brain-return",
            "title": "{meta.alert_name}",
            "body": "{meta.summary}",
            "level": "{meta.importance}",
            "fields": {"correlation_id": "{meta.correlation_id}", "brain": "{meta.brain}"},
        },
    ],
    "sources": [
        {"name": "inbound", "secret": "", "templates": ["alert-in"]},
        {"name": "ww-notify", "secret": "", "templates": ["brain-return"]},
        {"name": "lite-notify", "secret": "", "templates": ["brain-return"]},
    ],
    "channels": [
        {"name": "to-ww", "type": "generic", "url": "https://ww.example/v1/webhook", "options": {"payload": "raw"}},
        {"name": "to-lite", "type": "generic", "url": "https://lite.example/hook", "options": {"payload": "raw"}},
        {"name": "chat", "type": "generic", "url": "https://chat.example/hook"},
    ],
    "routes": [
        {"name": "fan-to-brains", "source": "inbound", "send_to": ["to-ww", "to-lite"], "priority": 100, "stop": True},
        {"name": "ww-to-chat", "source": "ww-notify", "send_to": ["chat"], "priority": 90, "stop": True},
        # lite is the shadow: gathered and compared, never delivered onward.
        {"name": "lite-compare-only", "source": "lite-notify", "send_to": ["chat"], "priority": 0, "stop": True},
    ],
}


def _return_payload(*, brain: str, importance: str, summary: str, correlation: str) -> dict:
    return {
        "meta": {
            "alert_name": ALERT["title"],
            "brain": brain,
            "importance": importance,
            "summary": summary,
            "correlation_id": correlation,
        }
    }


async def test_one_alert_fans_out_to_every_brain_with_identical_input(store):
    cfg = Config.from_dict(FANOUT)
    result = await handle_hook(store, cfg, cfg.sources["inbound"], ALERT, now=1000.0)

    assert result["channels"] == ["to-ww", "to-lite"]
    rows = await store.due_deliveries(now=1001.0)
    payloads = {row["channel"]: json.loads(row["payload_json"]) for row in rows}
    assert payloads["to-ww"] == ALERT
    assert payloads["to-lite"] == ALERT, "a fair comparison needs byte-identical input"


async def test_the_ledger_gathers_both_brains_under_one_alert(store):
    cfg = Config.from_dict(FANOUT)
    origin = await handle_hook(store, cfg, cfg.sources["inbound"], ALERT, now=1000.0)
    correlation = f"hr-{origin['event_id']}"

    # The fast brain answers in under a second; the slow one takes 47.
    await handle_hook(
        store,
        cfg,
        cfg.sources["lite-notify"],
        _return_payload(
            brain="brain-lite", importance="medium", summary="rule verdict: amount threshold", correlation=correlation
        ),
        now=1000.4,
    )
    await handle_hook(
        store,
        cfg,
        cfg.sources["ww-notify"],
        _return_payload(
            brain="brain-full", importance="high", summary="AI: looks like coordinated abuse", correlation=correlation
        ),
        now=1047.0,
    )

    trip = await store.round_trip(origin["event_id"])
    assert trip is not None
    assert trip["origin"]["title"] == ALERT["title"]
    assert [d["channel"] for d in trip["origin"]["deliveries"]] == ["to-ww", "to-lite"]

    # Both readings, side by side, with how long each took.
    by_brain = {r["fields"]["brain"]: r for r in trip["returns"]}
    assert set(by_brain) == {"brain-lite", "brain-full"}
    assert by_brain["brain-lite"]["level"] == "medium" and by_brain["brain-lite"]["latency_seconds"] == 0.4
    assert by_brain["brain-full"]["level"] == "high" and by_brain["brain-full"]["latency_seconds"] == 47.0
    assert "coordinated abuse" in by_brain["brain-full"]["body"]


async def test_the_group_assembles_from_either_end(store):
    """Asking about a RETURN gives the same group as asking about the origin —
    an operator reading the ledger arrives from either direction."""
    cfg = Config.from_dict(FANOUT)
    origin = await handle_hook(store, cfg, cfg.sources["inbound"], ALERT, now=1000.0)
    correlation = f"hr-{origin['event_id']}"
    ret = await handle_hook(
        store,
        cfg,
        cfg.sources["ww-notify"],
        _return_payload(brain="brain-full", importance="high", summary="s", correlation=correlation),
        now=1047.0,
    )

    from_origin = await store.round_trip(origin["event_id"])
    from_return = await store.round_trip(ret["event_id"])
    assert from_return is not None and from_origin is not None
    assert from_return["origin"]["id"] == from_origin["origin"]["id"] == origin["event_id"]
    assert [r["id"] for r in from_return["returns"]] == [r["id"] for r in from_origin["returns"]]


async def test_a_brain_that_cannot_quote_still_lands_in_the_ledger(store):
    """Correlation is a contract, not a requirement: an unlinked return is
    still accounted for, it just is not gathered."""
    cfg = Config.from_dict(FANOUT)
    origin = await handle_hook(store, cfg, cfg.sources["inbound"], ALERT, now=1000.0)
    silent = await handle_hook(
        store,
        cfg,
        cfg.sources["lite-notify"],
        _return_payload(brain="mystery", importance="low", summary="s", correlation=""),
        now=1001.0,
    )

    assert silent["outcome"] == "routed", "it still routes and delivers"
    trip = await store.round_trip(origin["event_id"])
    assert trip is not None and trip["returns"] == [], "but nothing gathers it"
    assert any(e["id"] == silent["event_id"] for e in await store.recent_events(10))
    assert not any(step.get("gate") == "correlate" for step in silent["steps"])


async def test_round_trip_of_an_unknown_event_is_a_named_miss(store):
    assert await store.round_trip(999999) is None


async def test_trace_endpoint_is_read_guarded_and_assembles(client, store):
    """The HTTP surface of the comparison view."""
    assert (await client.get("/trace/1")).status_code == 401
    missing = await client.get("/trace/999999", headers={"X-Read-Token": "read-t"})
    assert missing.status_code == 404

    posted = await client.post("/hook/ci", json={"job": "build", "detail": "x"})
    event_id = posted.json()["event_id"]
    response = await client.get(f"/trace/{event_id}", headers={"X-Read-Token": "read-t"})
    assert response.status_code == 200
    body = response.json()
    assert body["origin"]["id"] == event_id and body["returns"] == []


async def test_migration_adds_the_column_to_an_existing_ledger(tmp_path):
    """The production ledger has real events in it: CREATE TABLE IF NOT EXISTS
    would leave an old table untouched and every correlation query would fail."""
    import sqlite3

    from hookrelay.store import Store

    # Built with the stdlib driver on purpose: this stands in for a ledger
    # written by an OLDER BUILD, so it must not go through our own Store.
    path = tmp_path / "old.db"
    legacy = sqlite3.connect(str(path))
    legacy.execute(
        "CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL,"
        " received_at REAL NOT NULL, fingerprint TEXT NOT NULL, title TEXT NOT NULL,"
        " body TEXT NOT NULL DEFAULT '', level TEXT NOT NULL DEFAULT 'info',"
        " fields_json TEXT NOT NULL DEFAULT '{}', payload_json TEXT NOT NULL DEFAULT '{}')"
    )
    legacy.execute("INSERT INTO events (source, received_at, fingerprint, title) VALUES ('old', 1.0, 'fp', 'legacy')")
    legacy.commit()
    legacy.close()

    store = Store(str(path))
    await store.open()
    try:
        cursor = await store.db.execute("PRAGMA table_info(events)")
        assert "correlation_id" in {str(r["name"]) for r in await cursor.fetchall()}
        preserved = await store.recent_events(5)
        assert [e["title"] for e in preserved] == ["legacy"], "the upgrade keeps the history"
    finally:
        await store.close()


async def test_a_return_quoting_the_bare_id_gathers_too(store):
    """hookprobe returns the bare id it was handed, not the `hr-` form the judge
    echoes. Both are the same correlation, and a trace that only knew one
    spelling reported every investigator return as "nothing came back" while
    the plan sat one row below the origin."""
    cfg = Config.from_dict(FANOUT)
    origin = await handle_hook(store, cfg, cfg.sources["inbound"], ALERT, now=1000.0)
    bare = str(origin["event_id"])  # no "hr-" prefix: the investigator's spelling
    ret = await handle_hook(
        store,
        cfg,
        cfg.sources["ww-notify"],
        _return_payload(brain="investigator", importance="high", summary="the plan", correlation=bare),
        now=1073.0,
    )

    trip = await store.round_trip(origin["event_id"])
    assert trip is not None and [r["id"] for r in trip["returns"]] == [ret["event_id"]]
    assert trip["returns"][0]["latency_seconds"] == 73.0
    # And from the return's end, the same group.
    from_return = await store.round_trip(ret["event_id"])
    assert from_return is not None and from_return["origin"]["id"] == origin["event_id"]


async def test_a_return_of_a_return_joins_the_origin_from_any_end(store):
    """The alert deployment's shape: the investigator is fed by the JUDGE's
    return, so its report quotes the judge-notify event, which quotes the alert.
    alert ← verdict ← investigation is one operation, and it must read as one
    from the alert, from the verdict and from the report — a reader stopping
    one level down showed the judge and never the investigation."""
    cfg = Config.from_dict(FANOUT)
    alert = await handle_hook(store, cfg, cfg.sources["inbound"], ALERT, now=1000.0)
    verdict = await handle_hook(
        store,
        cfg,
        cfg.sources["ww-notify"],
        _return_payload(
            brain="judge", importance="high", summary="worth a look", correlation=f"hr-{alert['event_id']}"
        ),
        now=1005.0,
    )
    report = await handle_hook(
        store,
        cfg,
        cfg.sources["lite-notify"],
        _return_payload(
            brain="investigator", importance="high", summary="root cause", correlation=str(verdict["event_id"])
        ),
        now=1090.0,
    )

    from_alert = await store.round_trip(alert["event_id"])
    assert from_alert is not None
    assert [r["id"] for r in from_alert["returns"]] == [verdict["event_id"], report["event_id"]]
    assert [r["latency_seconds"] for r in from_alert["returns"]] == [5.0, 90.0], "both measured from the alert"

    for end in (verdict["event_id"], report["event_id"]):
        trip = await store.round_trip(end)
        assert trip is not None and trip["origin"]["id"] == alert["event_id"], "same group from either end"
        assert [r["id"] for r in trip["returns"]] == [verdict["event_id"], report["event_id"]]


async def test_audit_record_is_the_operation_with_digests_instead_of_bytes(client, store):
    """The document an auditor is handed: every hop of the transitive group,
    every delivery and return with its cost, every human press — and the bodies
    replaced by their digests, because a compliance record needs to prove the
    bytes on file are the bytes that left, not to reprint alert payloads."""
    assert (await client.get("/audit/1")).status_code == 401
    assert (await client.get("/audit/999999", headers={"X-Read-Token": "read-t"})).status_code == 404

    cfg = Config.from_dict(FANOUT)
    alert = await handle_hook(store, cfg, cfg.sources["inbound"], ALERT, now=1000.0)
    verdict = await handle_hook(
        store,
        cfg,
        cfg.sources["ww-notify"],
        _return_payload(
            brain="judge", importance="high", summary="worth a look", correlation=f"hr-{alert['event_id']}"
        ),
        now=1005.0,
    )
    payload = _return_payload(
        brain="investigator", importance="high", summary="root cause", correlation=str(verdict["event_id"])
    )
    payload["meta"]["cost_usd"] = "0.53"
    report = await handle_hook(store, cfg, cfg.sources["lite-notify"], payload, now=1090.0)
    # A person pressed a button on the card, three minutes in.
    await store.db.execute(
        "INSERT INTO card_actions (jti, kind, event_id, correlation_id, actor, outcome, pressed_at)"
        " VALUES (?,?,?,?,?,?,?)",
        ("j-1", "useful", alert["event_id"], f"hr-{alert['event_id']}", "ou_opaque", "recorded", 1180.0),
    )
    await store.db.commit()

    record = await store.audit_record(report["event_id"])  # from the far end, same operation
    assert record is not None and record["operation"] == alert["event_id"]
    assert [h["id"] for h in record["hops"]] == [alert["event_id"], verdict["event_id"], report["event_id"]]
    origin = record["hops"][0]
    assert set(origin["payload"]) == {"sha256", "bytes"} and "payload" not in json.dumps(record["hops"][0]["decision"])
    assert all("sent_body" not in json.dumps(h) and "body" not in h for h in record["hops"]), "bytes stay in /trace"
    assert origin["deliveries"] and set(origin["deliveries"][0]) >= {"channel", "status", "attempts", "sent"}
    # cost is the sum of what the return doors extracted into fields.cost_usd —
    # exactly what the pipe knows, no more; the test config extracts what it does.
    priced = round(sum(float((h["fields"] or {}).get("cost_usd") or 0) for h in record["hops"]), 6)
    assert record["totals"] == {
        "hops": 3,
        "cost_usd": priced,
        "human_actions": 1,
        # Nobody but a person pressed here; the count is stated anyway, as the
        # pipe states it since agents could press (test_operator_press.py).
        "agent_actions": 0,
        "span_seconds": 180.0,
    }
    assert record["human_actions"][0]["kind"] == "useful" and record["human_actions"][0]["latency_seconds"] == 180.0

    over_http = await client.get(f"/audit/{alert['event_id']}", headers={"X-Read-Token": "read-t"})
    assert over_http.status_code == 200 and over_http.json()["totals"]["hops"] == 3
