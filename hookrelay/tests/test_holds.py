"""A card waits a short while, so an agent that may settle the item gets to it first.

The number this family exists to move is interruptions. An agent working the
queue BEHIND the cards does not move it: by the time it reads an item, the
card has gone out. So a card to the channels people read may wait — a first,
short window from the moment it is enqueued — and inside that window an agent
may take it for a bounded while, withhold it with its reason on the record, or
let it go.

What is held here is what makes that safe for the people on the other end: the
window ends by the clock whatever anybody does; a card an agent itself handed
in never waits; critical never waits unless a config says so by name; what an
agent withheld is on the board and a person sends it; and with no `hold` block
nothing ever waits.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from hookrelay.app import create_app
from hookrelay.config import Config, ConfigError
from hookrelay.delivery import process_due
from hookrelay.store import Store

ADMIN = {"X-Admin-Token": "admin-t"}
CONFIG = """
sources:
  - name: judged
    secret: ""
    title: "{meta.alert_name}"
    body: "{analysis.summary}"
    level: "{meta.importance}"
  - name: operator
    secret: ""
    title: "{meta.alert_name}"
    body: "{analysis.summary}"
    level: "{meta.importance}"
  - name: inbound
    secret: ""
    title: "{title}"
    level: "{level}"
channels:
  - name: ops
    type: bridge
    url: https://chat.example/hook
    options: {payload: processed}
  - name: archive
    type: generic
    url: https://archive.example/in
routes:
  - name: judged-out
    source: judged
    send_to: [ops, archive]
    stop: true
  - name: operator-out
    source: operator
    send_to: [ops]
    stop: true
  - name: inbound-out
    source: inbound
    send_to: [ops]
"""
# `operator` is listed on purpose: the rule that an agent's own card never
# waits has to hold against a config that says otherwise.
HOLD = """
hold:
  minutes: 5
  taken_for_minutes: 20
  channels: [ops]
  sources: [judged, operator]
"""


def _card(title: str, importance: str = "medium", actor: str = "") -> dict[str, Any]:
    meta: dict[str, Any] = {"alert_name": title, "source": "judge", "importance": importance}
    if actor:
        meta["actor"] = actor
    return {"meta": meta, "analysis": {"summary": f"{title}: what the judge made of it"}}


async def _pipe(settings: Any, tmp_path: Path, text: str) -> Any:
    config = tmp_path / "config.yaml"
    config.write_text(text, encoding="utf-8")
    # Every delivery in this module is sent by hand (`_send`, at a clock the
    # test chooses) or by a door, and the app's own worker is live under the
    # lifespan. On a machine slow enough for one of its ticks to land between
    # a card's arrival and the test's send, the worker reaches the unheld row
    # first, fails it against the real network and backs it off 30 s, and the
    # test's send finds only the held one (measured: 12/12 runs of the take-
    # and-release test on a single-core host, on main's own lock). One tick at
    # startup, then none inside a test.
    served = dataclasses.replace(
        settings,
        config_path=str(config),
        read_token="",
        worker_interval_seconds=3600.0,
    )
    app = create_app(settings=served)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    client.app, client.settings = app, served  # type: ignore[attr-defined]
    return client


@pytest.fixture
async def pipe(settings: Any, tmp_path: Path) -> Any:
    client = await _pipe(settings, tmp_path, CONFIG + HOLD)
    async with client.app.router.lifespan_context(client.app), client:
        yield client


async def _arrive(pipe: Any, door: str, payload: dict[str, Any]) -> dict[str, Any]:
    answer = await pipe.post(f"/hook/{door}", json=payload)
    assert answer.status_code == 200 and answer.json()["outcome"] == "routed", answer.text
    return dict(answer.json())


async def _rows(pipe: Any, event_id: int) -> dict[str, dict[str, Any]]:
    """One event's deliveries as /status shows them, by channel."""
    recent = (await pipe.get("/status?limit=50")).json()["recent"]
    (event,) = [row for row in recent if row["id"] == event_id]
    return {row["channel"]: row for row in event["deliveries"]}


async def _send(pipe: Any, at: float) -> list[str]:
    """Run the worker once at `at`; the channels that were sent to."""
    sent: list[str] = []

    def chat(request: httpx.Request) -> httpx.Response:
        sent.append(request.url.host.split(".")[0])
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(chat)) as outbound:
        app = pipe.app
        await process_due(app.state.store, app.state.config, pipe.settings, outbound, at)
    return sorted(sent)


async def _hold(pipe: Any, **body: Any) -> httpx.Response:
    return await pipe.post("/holds", json=body, headers=ADMIN)


async def test_a_covered_card_waits_on_the_channel_people_read_and_goes_by_the_clock(pipe: Any) -> None:
    before = time.time()
    arrived = await _arrive(pipe, "judged", _card("disk 94%"))
    assert {"gate": "hold", "channels": ["ops"], "minutes": 5} in arrived["steps"], (
        "the trace does not say why it waits"
    )
    rows = await _rows(pipe, arrived["event_id"])
    assert rows["archive"]["held_until"] is None, "the copy that is not for people waited too"
    held = rows["ops"]
    assert (held["status"], held["held_by"], held["held_note"]) == ("queued", "", "")
    assert before + 299 <= held["held_until"] <= time.time() + 301

    # The worker sends what is due. Nobody takes the card, nobody releases it:
    # the same worker sends it when the window ends, because the wait IS the
    # row's own due time.
    assert await _send(pipe, time.time()) == ["archive"]
    assert await _send(pipe, held["held_until"] - 1) == []
    assert await _send(pipe, held["held_until"] + 1) == ["chat"]
    assert (await _rows(pipe, arrived["event_id"]))["ops"]["status"] == "sent"


async def test_what_never_waits(pipe: Any) -> None:
    """Each of these is a card that must reach a person as it always did."""
    critical = await _arrive(pipe, "judged", _card("db down", importance="critical"))
    # In through a door the config lists — and it is somebody asking for a
    # person, under their own name: an agent's hand-over, a person's wake.
    handed = await _arrive(pipe, "operator", _card("Handed to you · disk", actor="agent:night-shift"))
    woke = await _arrive(pipe, "operator", _card("look at this now", actor="operator:dana"))
    unlisted = await _arrive(pipe, "inbound", {"title": "raw", "level": "medium"})
    for arrived in (critical, handed, woke, unlisted):
        assert not [step for step in arrived["steps"] if step.get("gate") == "hold"], arrived["steps"]
        rows = await _rows(pipe, arrived["event_id"])
        assert all(row["held_until"] is None for row in rows.values()), rows
    # The same door, a card that names no author: covered, as the config says.
    unsigned = await _arrive(pipe, "operator", _card("a report"))
    assert (await _rows(pipe, unsigned["event_id"]))["ops"]["held_until"] is not None
    # And the dry run says the card would wait, and keeps nothing.
    explained = await pipe.post("/explain/judged", json=_card("disk 94%"), headers=ADMIN)
    assert {"gate": "hold", "channels": ["ops"], "minutes": 5} in explained.json()["steps"]


async def test_levels_named_in_the_config_are_the_ones_that_wait(settings: Any, tmp_path: Path) -> None:
    listed = await _pipe(settings, tmp_path, CONFIG + HOLD + "  levels: [low, critical]\n")
    async with listed.app.router.lifespan_context(listed.app), listed:
        waits = {}
        for level in ("low", "medium", "critical"):
            arrived = await _arrive(listed, "judged", _card(f"a {level} one", importance=level))
            waits[level] = (await _rows(listed, arrived["event_id"]))["ops"]["held_until"] is not None
        # `critical` waits only because this config says so by name.
        assert waits == {"low": True, "medium": False, "critical": True}


async def test_an_agent_takes_a_card_for_a_bounded_while_and_no_other_agent_takes_it_over(pipe: Any) -> None:
    arrived = await _arrive(pipe, "judged", _card("disk 94%"))
    event_id = arrived["event_id"]
    first = (await _rows(pipe, event_id))["ops"]["held_until"]

    taken = await _hold(pipe, event_id=event_id, by="agent:a", move="take", minutes=10, reason="reading the trace")
    assert taken.status_code == 200, taken.text
    assert taken.json()["deliveries"] == 1 and first + 290 <= taken.json()["until"] <= first + 310
    row = (await _rows(pipe, event_id))["ops"]
    assert (row["held_by"], row["held_note"]) == ("agent:a", "reading the trace")

    # Asked for an hour: the config's bound is twenty minutes FROM THE CARD'S
    # ARRIVAL, so taking again and again cannot keep a card back for ever.
    again = await _hold(pipe, event_id=event_id, by="agent:a", move="take", minutes=60)
    assert first + 15 * 60 - 10 <= again.json()["until"] <= first + 15 * 60 + 10

    for move in ("take", "release", "withhold"):
        other = await _hold(pipe, event_id=event_id, by="agent:b", move=move, reason="mine now")
        assert other.status_code == 409 and other.json()["detail"].startswith("agent:a has this card"), other.text
    assert (await _rows(pipe, event_id))["ops"]["held_by"] == "agent:a"

    # A person moves any card, whoever has it.
    released = await _hold(pipe, event_id=event_id, by="operator:dana", move="release")
    assert released.status_code == 200 and released.json()["deliveries"] == 1
    assert await _send(pipe, time.time()) == ["archive", "chat"]
    gone = await _hold(pipe, event_id=event_id, by="agent:a", move="take")
    assert gone.status_code == 409 and "no card waiting on a hold" in gone.json()["detail"]

    # Both ends are on the alert's chain, under the name of whoever said it.
    trace = (await pipe.get(f"/trace/{event_id}")).json()
    assert [(a["kind"], a["actor"]) for a in trace["agent_actions"]] == [("hold", "agent:a")] * 2
    assert trace["agent_actions"][0]["outcome"].startswith("held for up to 10 more min — reading the trace")
    assert [(a["kind"], a["actor"], a["outcome"]) for a in trace["human_actions"]] == [
        ("hold", "operator:dana", "released: the card goes out now")
    ]


async def test_the_window_ends_by_the_clock_whoever_holds_the_card(pipe: Any) -> None:
    arrived = await _arrive(pipe, "judged", _card("disk 94%"))
    until = (await _hold(pipe, event_id=arrived["event_id"], by="agent:a", move="take", minutes=10)).json()["until"]
    assert await _send(pipe, until - 1) == ["archive"]
    # The agent never came back. The card goes out, late by the window and no more.
    assert await _send(pipe, until + 1) == ["chat"]


async def test_a_withheld_card_is_not_sent_is_on_the_board_and_a_person_sends_it(pipe: Any) -> None:
    arrived = await _arrive(pipe, "judged", _card("the nightly flap"))
    event_id = arrived["event_id"]
    silent = await _hold(pipe, event_id=event_id, by="agent:a", move="withhold")
    assert silent.status_code == 400 and "reason a person can read" in silent.json()["detail"]

    reason = "the fourth of these tonight; ruled not worth it at 02:10"
    withheld = await _hold(pipe, event_id=event_id, by="agent:a", move="withhold", reason=reason)
    assert withheld.status_code == 200 and withheld.json()["deliveries"] == 1
    row = (await _rows(pipe, event_id))["ops"]
    assert (row["status"], row["held_by"], row["held_note"], row["held_until"]) == ("withheld", "agent:a", reason, None)
    # The worker never sends it, however long it waits; the other copy is untouched.
    assert await _send(pipe, time.time() + 86400) == ["archive"]
    assert (await pipe.get("/status?limit=1")).json()["queue"]["withheld"] == 1
    trace = (await pipe.get(f"/trace/{event_id}")).json()
    assert trace["agent_actions"][0]["outcome"] == f"withheld — {reason}" and trace["human_actions"] == []
    # The escalation sweep is the net under this: it asks whether a PERSON
    # touched the alert, and an agent holding or withholding its card is not
    # that. A deployment that escalates cold alerts still does, to people.
    cold = await pipe.app.state.store.cold_events(before=time.time() + 86400, levels=())
    assert [row["id"] for row in cold] == [event_id]
    # It cannot be withheld, taken or released twice…
    assert (await _hold(pipe, event_id=event_id, by="agent:a", move="release")).status_code == 409
    # …and a person who disagrees sends it, with the press every board has.
    sent = await pipe.post(f"/deliveries/{row['id']}/retry", headers=ADMIN)
    assert sent.status_code == 200, sent.text
    assert await _send(pipe, time.time()) == ["chat"]
    after = (await _rows(pipe, event_id))["ops"]
    assert (after["status"], after["held_by"]) == ("sent", "agent:a"), "who withheld it is no longer on the row"


async def test_a_person_sends_a_held_card_now_from_the_same_door(pipe: Any) -> None:
    arrived = await _arrive(pipe, "judged", _card("disk 94%"))
    row = (await _rows(pipe, arrived["event_id"]))["ops"]
    assert (await pipe.post(f"/deliveries/{row['id']}/retry", headers=ADMIN)).status_code == 200
    assert await _send(pipe, time.time()) == ["archive", "chat"]
    # A card that has gone is not a held one: the door says so.
    assert (await pipe.post(f"/deliveries/{row['id']}/retry", headers=ADMIN)).status_code == 404


async def test_release_with_no_event_lets_go_of_everything_one_actor_holds(pipe: Any) -> None:
    """What the leash needs when an agent is stopped: its cards go out now,
    and nobody else's move."""
    events = [(await _arrive(pipe, "judged", _card(f"alert {n}")))["event_id"] for n in range(3)]
    for event_id, who in zip(events, ("agent:a", "agent:a", "agent:b"), strict=True):
        assert (await _hold(pipe, event_id=event_id, by=who, move="take")).status_code == 200
    freed = await _hold(pipe, by="agent:a", move="release")
    assert freed.status_code == 200 and freed.json() == {"move": "release", "by": "agent:a", "deliveries": 2}
    assert [(await _rows(pipe, e))["ops"]["held_until"] is None for e in events] == [True, True, False]
    assert (await _hold(pipe, by="agent:a", move="withhold", reason="x")).status_code == 400


async def test_what_the_hold_door_refuses(pipe: Any) -> None:
    arrived = await _arrive(pipe, "judged", _card("disk 94%"))
    for body, said in (
        ({"event_id": arrived["event_id"], "by": "agent:a", "move": "keep"}, "move is take, release or withhold"),
        ({"event_id": arrived["event_id"], "move": "take"}, "by is who says so"),
        ({"event_id": "the first one", "by": "agent:a", "move": "take"}, "are numbers"),
        ({"by": "agent:a", "move": "take"}, "only release may name no event"),
    ):
        refused = await _hold(pipe, **body)
        assert refused.status_code == 400 and said in refused.json()["detail"], (body, refused.text)
    assert (await pipe.post("/holds", json={}, headers={"X-Admin-Token": "wrong"})).status_code == 403
    assert (await pipe.post("/holds", content=b"[1]", headers=ADMIN)).status_code == 400
    nothing = await _hold(pipe, event_id=99999, by="agent:a", move="take")
    assert nothing.status_code == 409 and "no card waiting on a hold" in nothing.json()["detail"]
    assert (await _rows(pipe, arrived["event_id"]))["ops"]["held_by"] == ""


async def test_with_no_hold_block_nothing_ever_waits(settings: Any, tmp_path: Path) -> None:
    """Off unless written: the pipe every deployment here runs today."""
    plain = await _pipe(settings, tmp_path, CONFIG)
    async with plain.app.router.lifespan_context(plain.app), plain:
        assert plain.app.state.config.hold is None
        arrived = await _arrive(plain, "judged", _card("disk 94%"))
        assert not [step for step in arrived["steps"] if step.get("gate") == "hold"]
        assert all(row["held_until"] is None for row in (await _rows(plain, arrived["event_id"])).values())
        assert await _send(plain, time.time()) == ["archive", "chat"]
        refused = await _hold(plain, event_id=arrived["event_id"], by="agent:a", move="take")
        assert refused.status_code == 409


def test_what_a_hold_block_may_not_be() -> None:
    import yaml

    base = yaml.safe_load(CONFIG)
    for block, said in (
        ({"minutes": 0, "channels": ["ops"], "sources": ["judged"]}, "at least 1"),
        ({"minutes": 40, "channels": ["ops"], "sources": ["judged"]}, "no more than taken_for_minutes"),
        ({"minutes": 5, "taken_for_minutes": 240, "channels": ["ops"], "sources": ["judged"]}, "120 at most"),
        ({"minutes": 5, "channels": [], "sources": ["judged"]}, "channels names nothing"),
        ({"minutes": 5, "channels": ["ops"]}, "sources names nothing"),
        ({"minutes": 5, "channels": ["pager"], "sources": ["judged"]}, "unconfigured name(s) pager"),
        ({"minutes": 5, "channels": ["ops"], "sources": ["*"]}, "unconfigured name(s) *"),
    ):
        with pytest.raises(ConfigError) as refused:
            Config.from_dict({**base, "hold": block})
        assert said in str(refused.value), (block, str(refused.value))
    hold = Config.from_dict({**base, "hold": {"minutes": 5, "channels": ["ops"], "sources": ["judged"]}}).hold
    assert hold is not None and (hold.minutes, hold.taken_for_minutes, hold.levels) == (5, 30, ())


async def test_a_ledger_from_before_holds_gains_the_columns_and_keeps_its_rows(tmp_path: Path) -> None:
    """A running pipe upgrades in place: CREATE TABLE IF NOT EXISTS adds no
    column to a table that is already there."""
    path = tmp_path / "old.db"
    fresh = Store(str(path))
    await fresh.open()
    event = await fresh.insert_event("s", "fp", {"title": "t", "body": "", "level": "info", "fields": {}}, "{}", 1.0)
    await fresh.enqueue_delivery(event, "ops", 1.0)
    await fresh.close()
    # `closing`, because a sqlite3 connection used as a context manager commits and stays open.
    with contextlib.closing(sqlite3.connect(path)) as raw:
        for column in ("held_until", "held_by", "held_note"):
            raw.execute(f"ALTER TABLE deliveries DROP COLUMN {column}")
        raw.commit()
        assert "held_until" not in [row[1] for row in raw.execute("PRAGMA table_info(deliveries)")]
    upgraded = Store(str(path))
    await upgraded.open()
    try:
        (row,) = (await upgraded.recent_events(5))[0]["deliveries"]
        assert (row["channel"], row["held_until"], row["held_by"], row["held_note"]) == ("ops", None, "", "")
        assert await upgraded.move_hold("release", by="agent:a", now=2.0) == 0
    finally:
        await upgraded.close()


async def test_only_a_card_from_the_front_of_the_pipeline_is_ever_held(pipe: Any) -> None:
    """Decided once, where an event is enqueued. A delivery made any other way —
    a retry, an escalation, a forwarded press — carries no hold: each of those
    is already somebody's decision that the thing should go."""
    arrived = await _arrive(pipe, "judged", _card("disk 94%"))
    store = pipe.app.state.store
    await store.enqueue_delivery(arrived["event_id"], "ops", time.time())  # what the escalation sweep calls
    rows = (await pipe.get("/status?limit=5")).json()["recent"][0]["deliveries"]
    assert [row["held_until"] is not None for row in rows if row["channel"] == "ops"] == [True, False]
    assert json.dumps(rows)  # and the row is plain data, as every reader expects
