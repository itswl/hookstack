"""A press that happened off a card, and who the press ledger says pressed.

Since 2026-11-30 an agent with a token of its own works hookstack's queue
through the operator's door (docs/agents.md). It approves at the node, as a
person at the console does, and the pipe is told through `POST /actions`. What
these tests hold in place is the two halves of that:

  the press is WRITTEN — the ledger row and the hop in the chain, so the board's
    answer stage lights up and says who answered, where before it stayed dark
    on an approval that had run a procedure;

  a number that meant "a person" still means one — the cold-alert sweep, the
    attention figures and `human_actions` all leave an agent's press out, so an
    agent ruling a dozen cards an hour cannot move "a real person's presses",
    and cannot stop the sweep noticing that nobody woke.
"""

from __future__ import annotations

import time
from dataclasses import replace

import httpx
import pytest

from hookrelay import actions
from hookrelay.actors import agent_name, is_agent
from hookrelay.app import create_app
from hookrelay.config import Config
from hookrelay.delivery import process_due
from hookrelay.pipeline import handle_hook

RAW = {"title": "Payment gateway 5xx", "message": "gateway-2 failing", "state": "alerting"}
ADMIN = {"X-Admin-Token": "admin-t"}
READ = {"X-Read-Token": "read-t"}


def _cfg(escalation: dict | None = None) -> Config:
    """A pipe whose cards offer an approve the investigator owns and a silence the
    pipe does itself — the two shapes a press can have."""
    body: dict = {
        "sources": [
            {
                "name": "grafana",
                "secret": "",
                "title": "{title}",
                "body": "{message}",
                "level": "{state}",
                "level_map": {"alerting": "critical"},
            }
        ],
        "channels": [
            {"name": "ops-feishu", "type": "bridge", "url": "https://feishu.example/hook"},
            {"name": "probe-action", "type": "generic", "url": "https://probe.example/hooks/action"},
        ],
        "routes": [{"name": "all", "source": "*", "send_to": ["ops-feishu"]}],
        "card_actions": {"approve": {"forward_to": "probe-action"}, "silence": {}},
    }
    if escalation is not None:
        body["escalation"] = escalation
    return Config.from_dict(body)


async def _delivered_alert(store, cfg, settings, monkeypatch, now: float) -> int:
    """One alert, routed and delivered: the precondition for a press."""
    import hookrelay.delivery as delivery_mod

    async def ok_send(client, channel, message):
        return True, "http 200", b"{}"

    monkeypatch.setattr(delivery_mod.channels, "send", ok_send)
    result = await handle_hook(store, cfg, cfg.sources["grafana"], RAW, now=now)
    await process_due(store, cfg, settings, object(), now=now)
    return int(result["event_id"])


async def _press(client: httpx.AsyncClient, event_id: int, kind: str, actor: str, **extra) -> httpx.Response:
    return await client.post(
        "/actions",
        headers=ADMIN,
        json={"kind": kind, "actor": actor, "outcome": f"{kind}ed", "ref": f"hr-{event_id}", **extra},
    )


# ── who an actor is ──────────────────────────────────────────────────────────


def test_the_prefix_is_the_whole_of_the_test() -> None:
    assert is_agent("agent:night-shift") and agent_name("agent:night-shift") == "night-shift"
    # A person is everything else, including an opaque id that merely starts
    # with the word, nobody at all, and a malformed value.
    for person in ("ou_0123456789abcdef", "operator", "", None, "agents:x", "Agent:night-shift"):
        assert not is_agent(person), person
        assert agent_name(person) == ""


def test_every_operator_kind_is_a_word_the_pipe_knows() -> None:
    assert set(actions.KINDS) < set(actions.OPERATOR_KINDS)
    assert len(set(actions.OPERATOR_KINDS)) == len(actions.OPERATOR_KINDS), "a kind spelled twice is two readers"


# ── the door ─────────────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_the_door_is_the_admins(client) -> None:
    refused = await client.post("/actions", json={"kind": "approve", "actor": "agent:x", "outcome": "ran"})
    assert refused.status_code == 403, "whoever calls this vouches for an act and for who did it"


@pytest.mark.anyio
async def test_a_press_is_written_down_whole(client, monkeypatch) -> None:
    store = client._transport.app.state.store  # type: ignore[attr-defined]
    app_cfg = client._transport.app.state.config  # type: ignore[attr-defined]
    settings = client._transport.app.state.settings  # type: ignore[attr-defined]
    now = time.time()
    event_id = await _delivered_alert(store, app_cfg, settings, monkeypatch, now)

    answer = await _press(client, event_id, "approve", "agent:night-shift", reason="disk at 93% and climbing")
    assert answer.status_code == 200, answer.text
    written = answer.json()
    assert written["recorded"] is True and written["event_id"] == event_id and written["jti"]

    # The press ledger row, with the outcome known at the write.
    rows = await store.recent_actions(10)
    assert [(r["kind"], r["actor"], r["outcome"], r["event_id"]) for r in rows] == [
        ("approve", "agent:night-shift", "approveed", event_id)
    ]
    assert rows[0]["correlation_id"] == f"hr-{event_id}"

    # And the hop: in the alert's chain, under the source the board's answer
    # stage reads, carrying who pressed in the field it reads.
    trip = (await client.get(f"/trace/{event_id}", headers=READ)).json()
    press_hops = [r for r in trip["returns"] if r["source"] == "card-action"]
    assert [r["id"] for r in press_hops] == [written["hop_id"]]
    assert press_hops[0]["fields"] == {"kind": "approve", "actor": "agent:night-shift", "outcome": "approveed"}
    assert press_hops[0]["correlation_id"] == f"hr-{event_id}"
    assert press_hops[0]["outcome"] == "routed" and press_hops[0]["channels"] == []

    # What the board's list is drawn from says the same thing.
    board = (await client.get("/status", headers=READ)).json()["recent"]
    hop = next(r for r in board if r["id"] == written["hop_id"])
    assert hop["source"] == "card-action" and hop["fields"]["actor"] == "agent:night-shift"
    assert hop["deliveries"] == [], "nothing is forwarded: the act already happened at the node"


@pytest.mark.anyio
async def test_the_person_list_and_the_agent_list_are_two_lists(client, monkeypatch) -> None:
    store = client._transport.app.state.store  # type: ignore[attr-defined]
    app_cfg = client._transport.app.state.config  # type: ignore[attr-defined]
    settings = client._transport.app.state.settings  # type: ignore[attr-defined]
    now = time.time()
    event_id = await _delivered_alert(store, app_cfg, settings, monkeypatch, now)
    await store.spend_action(
        "j-person", kind="useful", event_id=event_id, correlation_id=f"hr-{event_id}", actor="ou_alpha", now=now
    )
    await _press(client, event_id, "approve", "agent:night-shift")

    trip = (await client.get(f"/trace/{event_id}", headers=READ)).json()
    assert [a["actor"] for a in trip["human_actions"]] == ["ou_alpha"], "people only, as every reader relied on"
    assert [a["actor"] for a in trip["agent_actions"]] == ["agent:night-shift"]

    audit = (await client.get(f"/audit/{event_id}", headers=READ)).json()
    assert audit["totals"]["human_actions"] == 1 and audit["totals"]["agent_actions"] == 1
    assert "night-shift" in str(audit["agent_actions"]) and "night-shift" not in str(audit["human_actions"])


@pytest.mark.anyio
async def test_a_press_about_nothing_the_ledger_knows_is_a_row_and_no_hop(client) -> None:
    answer = await client.post(
        "/actions",
        headers=ADMIN,
        json={"kind": "retry", "actor": "agent:night-shift", "outcome": "retrying", "ref": "nowhere"},
    )
    assert answer.status_code == 200, answer.text
    written = answer.json()
    assert written["event_id"] is None and written["hop_id"] is None and written["jti"]
    rows = await client._transport.app.state.store.recent_actions(10)  # type: ignore[attr-defined]
    assert [(r["kind"], r["actor"], r["event_id"]) for r in rows] == [("retry", "agent:night-shift", None)]
    # No hop: a row on everybody's board that opens onto nothing helps nobody.
    board = (await client.get("/status", headers=READ)).json()["recent"]
    assert not [r for r in board if r["source"] == "card-action"]


@pytest.mark.anyio
async def test_what_the_door_refuses(client) -> None:
    good = {"kind": "approve", "actor": "agent:night-shift", "outcome": "ran"}
    before = len(await client._transport.app.state.store.recent_actions(500))  # type: ignore[attr-defined]
    for broken, why in (
        ({**good, "kind": "explode"}, "a kind is a closed vocabulary"),
        ({**good, "kind": ""}, "and empty is not in it"),
        ({**good, "actor": ""}, "who pressed is the question the record exists to answer"),
        ({**good, "outcome": ""}, "what it did is the other half"),
        ({"actor": "agent:night-shift", "outcome": "ran"}, "no kind at all"),
    ):
        answer = await client.post("/actions", headers=ADMIN, json=broken)
        assert answer.status_code == 400, (broken, why)
    # Nothing of the refused reached the press ledger.
    after = await client._transport.app.state.store.recent_actions(500)  # type: ignore[attr-defined]
    assert len(after) == before and not [r for r in after if r["actor"] == "agent:night-shift"]
    not_json = await client.post("/actions", headers=ADMIN, content=b"not json")
    assert not_json.status_code == 400


# ── what a number that meant "a person" still means ──────────────────────────


@pytest.mark.anyio
async def test_an_agents_press_does_not_wake_the_sweep(client, settings, monkeypatch) -> None:
    """The sweep exists for the alert nobody wakes for. An agent ruling on it
    says nothing about whether a person heard, so it changes nothing here: the
    alert is as cold as it was."""
    cfg = _cfg(escalation={"after_minutes": 30, "send_to": ["ops-feishu"]})

    app = create_app(settings=replace(settings, action_secret="s3cret"), cfg=cfg)
    async with (
        httpx.ASGITransport(app=app) as transport,
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://t") as c,
    ):
        store = app.state.store
        now = time.time()
        cold_at = now - 3600
        event_id = await _delivered_alert(store, cfg, app.state.settings, monkeypatch, cold_at)
        await _press(c, event_id, "useful", "agent:night-shift")
        cold = await store.cold_events(before=now - 1800, levels=())
        assert [int(r["id"]) for r in cold] == [event_id], "no PERSON touched it"

        # And a person's press is what it always was.
        await _press(c, event_id, "useful", "ou_alpha")
        assert await store.cold_events(before=now - 1800, levels=()) == []


@pytest.mark.anyio
async def test_attention_counts_people_and_agents_apart(client) -> None:
    store = client._transport.app.state.store  # type: ignore[attr-defined]
    now = time.time()
    for jti, kind, actor, when in (
        ("p1", "approve", "ou_alpha", now - 3600),
        ("a1", "approve", "agent:night-shift", now - 3000),
        ("a2", "useless", "agent:night-shift", now - 2400),
        ("a3", "silence", "agent:reviewer", now - 1800),
    ):
        await store.spend_action(jti, kind=kind, event_id=None, correlation_id="", actor=actor, now=when)

    body = (await client.get("/attention", headers=READ)).json()
    assert [p["kind"] for p in body["presses"]] == ["approve"] and body["people"] == 1
    assert sorted(p["kind"] for p in body["agent_presses"]) == ["approve", "silence", "useless"]
    assert body["agents"] == 2, "two agents pressed; their names are the record's to keep"
    assert {p["agent"] for p in body["agent_presses"]} == {"night-shift", "reviewer"}
    assert "ou_" not in str(body), "people are counted and never named, agents or no agents"
