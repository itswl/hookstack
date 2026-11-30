"""A card waits a short while, and an agent that may settle its item gets there first.

The pipe decides which cards wait and for how long, and sends each one when its
window ends whatever anybody does (`hookrelay/tests/test_holds.py` holds that
half). What the door adds is who may reach into the window: an agent granted
`hold` — which no role starts with — may keep a waiting card back a bounded
while longer, let it go now, or withhold it with its reason on the record.

What is held here is what a person is owed while that goes on: the card is on
the queue with the moment it goes out by itself; an agent cannot take another
agent's card; what was withheld is in the handover brief by name; handing a
held card over lets it go; and stopping an agent, or taking the grant away,
releases every card it was holding.
"""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Any

import httpx

from hookstack.app import create_app
from hookstack.catalogue import GRANTS, ROLES
from hookstack.door import SHADOW_TOLD
from hookstack.stack import Stack
from hookstack.store import Store
from tests.conftest import LEASH

ADMIN = {"X-Admin-Token": LEASH}


def _held(rig: Any, title: str = "disk 94%", **how: Any) -> tuple[int, str]:
    event = rig.relay.event(source="judge-notify", title=title)
    rig.relay.hold(event, **how)
    return event, f"card_held:relay:{event}"


async def test_a_held_card_is_on_the_queue_first_with_the_moment_it_goes_out_by_itself(rig: Any) -> None:
    assert "hold" in GRANTS and not any("hold" in grants for grants in ROLES.values()), "a role came with hold"
    old = rig.relay.event(source="inbound", title="an old dead letter")
    rig.relay.dead_letter(old)
    event, key = _held(rig, minutes=5)
    holder = await rig.agent("holder", role="observer", grants={"hold": "enforce"})
    queue = await rig.read(holder, "list_work")
    first = queue["items"][0]
    assert (first["key"], first["kind"], first["where"]) == (key, "card_held", "relay")
    assert first["why"].startswith("a card is waiting a short while before it goes to people")
    assert time.time() + 290 <= first["until"] <= time.time() + 301 and first["held_by"] == ""
    assert first["asked"] == ["ops"] and first["refs"] == {"trace": str(event)}
    # A clock comes before age: the card goes out in minutes, the dead letter waits.
    assert [item["kind"] for item in queue["items"]] == ["card_held", "delivery_dead"]
    assert first["can"] == {
        "hold_card": "enforce",
        "release_card": "enforce",
        "withhold_card": "enforce",
        "hand_over": "enforce",
    }
    assert queue["counts"]["card_held"] == 1
    # An operator-role agent — every role's grants, and not this one — is shown
    # the card and offered no way to keep it from people.
    plain = await rig.agent("night-shift")
    (seen, *_) = (await rig.read(plain, "list_work"))["items"]
    assert seen["key"] == key and seen["can"] == {"hand_over": "enforce"}
    refused = await rig.call(plain, "withhold_card", {"key": key, "reason": "it is noise"})
    assert (refused["outcome"], refused["mode"]) == ("refused", "off") and rig.relay.holds == []


async def test_an_agent_holds_a_card_for_a_bounded_while_and_the_pipe_is_told_who(rig: Any) -> None:
    event, key = _held(rig)
    holder = await rig.agent("holder", role="observer", grants={"hold": "shadow"})
    looked = await rig.call(holder, "hold_card", {"key": key, "minutes": 10, "reason": "reading the trace"})
    assert (looked["outcome"], looked["told"]) == ("would_have", SHADOW_TOLD)
    assert looked["would"] == {
        "event_id": event,
        "move": "take",
        "by": "agent:holder",
        "reason": "reading the trace",
        "minutes": 10,
    }
    assert rig.relay.holds == [], "a shadow hold reached the pipe: the card would have waited for nobody"

    await rig.client.put("/v1/agents/holder/grants/hold", json={"mode": "enforce"}, headers=ADMIN)
    taken = await rig.call(holder, "hold_card", {"key": key, "minutes": 10, "reason": "reading the trace"})
    assert (taken["outcome"], taken["applied"]) == ("acted", True), taken
    assert rig.relay.holds == [looked["would"]], "the pipe was sent something other than what shadow said"
    assert taken["told"].startswith("held: the pipe sends it in about 10 min whatever you do")
    (item, *_) = (await rig.read(holder, "list_work"))["items"]
    assert item["held_by"] == "agent:holder" and item["until"] > time.time() + 590

    # Another agent with the same grant: the card is not theirs, in any direction.
    other = await rig.agent("other", role="observer", grants={"hold": "enforce"})
    for op in ("hold_card", "release_card", "withhold_card"):
        answer = await rig.call(other, op, {"key": key, "reason": "mine now"})
        assert answer["outcome"] == "moot" and answer["told"].startswith("agent:holder has that card"), (op, answer)
    assert len(rig.relay.holds) == 1
    # A person holding the leash key moves any card.
    freed = await rig.call(LEASH, "release_card", {"key": key, "reason": "I want to see it"})
    assert freed["outcome"] == "acted" and rig.relay.holds[-1]["by"] == "operator:on-call"


async def test_released_is_sent_now_and_withheld_is_in_the_brief_by_name(rig: Any) -> None:
    _, first = _held(rig, title="disk 94%")
    event, second = _held(rig, title="the nightly flap")
    holder = await rig.agent("holder", role="observer", grants={"hold": "enforce"})
    released = await rig.call(holder, "release_card", {"key": first, "reason": "ruled it; a person should see it"})
    assert (released["outcome"], released["told"]) == ("acted", "released: the card goes to people now")
    reason = "the fourth of these tonight, ruled not worth it at 02:10"
    withheld = await rig.call(holder, "withhold_card", {"key": second, "reason": reason})
    assert withheld["outcome"] == "acted" and withheld["told"].startswith("withheld from 1 channel(s)")
    assert [body["move"] for body in rig.relay.holds] == ["release", "withhold"]
    assert rig.relay.events[event]["deliveries"][0]["status"] == "withheld"
    # Neither is waiting any more…
    assert [i for i in (await rig.read(holder, "list_work"))["items"] if i["kind"] == "card_held"] == []
    again = await rig.call(holder, "withhold_card", {"key": second, "reason": "again"})
    assert again["outcome"] == "moot" and "not waiting any more" in again["told"]
    # …and what was kept from people is the part of the brief they could not have seen.
    brief = await rig.read(LEASH, "shift_review", {"hours": 1})
    (row,) = brief["withheld"]
    assert (row["actor"], row["target"], row["reason"]) == ("agent:holder", second, reason)


async def test_what_is_not_a_held_card_is_moot_before_the_pipe_is_asked(rig: Any) -> None:
    holder = await rig.agent("holder", role="observer", grants={"hold": "enforce"})
    gone = rig.relay.event(source="judge-notify", title="it already went")
    rig.relay.hold(gone, minutes=-1)  # its window ended a minute ago
    for key, said in (
        (f"card_held:relay:{gone}", "not waiting any more"),
        ("card_held:relay:99999", "not waiting any more"),
        ("card_held:relay:the-first-one", "is not a card waiting on a hold"),
        ("delivery_dead:relay:100", "is not a card waiting on a hold"),
    ):
        answer = await rig.call(holder, "hold_card", {"key": key, "reason": "x"})
        assert answer["outcome"] == "moot" and said in answer["told"], (key, answer)
    assert rig.relay.holds == []
    # And a card that went out between the look and the act: the pipe's own words.
    event, key = _held(rig)

    async def race(request: Any) -> Any:
        rig.relay.events[event]["deliveries"][0]["held_until"] = None
        return await original(request)

    original = rig.relay.move_hold
    rig.relay.app.router.routes = [
        route if getattr(route, "path", "") != "/holds" else type(route)("/holds", race, methods=["POST"])
        for route in rig.relay.app.router.routes
    ]
    late = await rig.call(holder, "withhold_card", {"key": key, "reason": "a flap"})
    assert late["outcome"] == "refused" and "has no card waiting on a hold" in late["told"], late


async def test_handing_a_held_card_to_people_lets_it_go(rig: Any) -> None:
    """The hand-over card says why; the card itself follows now, not when the window ends."""
    event, key = _held(rig)
    agent = await rig.agent("holder", role="observer", grants={"hold": "enforce"})
    await rig.call(agent, "hold_card", {"key": key, "reason": "reading"})
    given = await rig.call(agent, "hand_over", {"key": key, "reason": "it names a credential only a person holds"})
    assert given["outcome"] == "acted" and len(rig.relay.signals) == 1
    assert rig.relay.holds[-1] == {
        "event_id": event,
        "by": "agent:holder",
        "move": "release",
        "reason": "it names a credential only a person holds",
    }
    assert rig.relay.events[event]["deliveries"][0]["held_until"] is None


async def test_stopping_an_agent_or_taking_the_grant_away_releases_what_it_held(rig: Any) -> None:
    """An agent that can no longer answer for a card does not keep it from people."""
    held = {}
    for name in ("one", "two", "three", "bystander"):
        token = await rig.agent(name, role="observer", grants={"hold": "enforce"})
        held[name] = _held(rig, title=f"{name}'s card")
        await rig.call(token, "hold_card", {"key": held[name][1], "reason": "mine"})
    rig.relay.holds.clear()

    assert (await rig.client.post("/v1/agents/one/revoke", headers=ADMIN)).status_code == 200
    lowered = await rig.client.put("/v1/agents/two/grants/hold", json={"mode": "shadow"}, headers=ADMIN)
    assert lowered.status_code == 200
    # From the page too — the form a person on a phone stops an agent with.
    page = (await rig.client.get("/", headers=ADMIN)).text
    seal = page.split('name=csrf value="')[1].split('"')[0]
    stopped = await rig.client.post(
        "/", data={"csrf": seal, "agent": "three", "move": "revoke"}, headers=ADMIN, follow_redirects=False
    )
    assert stopped.status_code == 303
    assert rig.relay.holds == [{"by": f"agent:{name}", "move": "release"} for name in ("one", "two", "three")]
    waiting = {
        name: rig.relay.events[event]["deliveries"][0]["held_until"] is not None for name, (event, _) in held.items()
    }
    assert waiting == {"one": False, "two": False, "three": False, "bystander": True}

    # Moving a grant that is not `hold`, or raising `hold`, lets nothing go.
    rig.relay.holds.clear()
    await rig.client.put("/v1/agents/bystander/grants/rule", json={"mode": "enforce"}, headers=ADMIN)
    await rig.client.put("/v1/agents/bystander/grants/hold", json={"mode": "enforce"}, headers=ADMIN)
    assert rig.relay.holds == []
    # And a pipe that cannot be told is not an error on the leash: the clock sends the card.
    rig.relay.admin = "rotated"
    assert (await rig.client.post("/v1/agents/bystander/revoke", headers=ADMIN)).status_code == 200


async def test_a_door_with_no_admin_key_for_the_pipe_holds_nothing_and_says_which_knob(rig: Any, tmp_path: Any) -> None:
    settings = replace(rig.settings, db_path=str(tmp_path / "no-admin.db"), relay_admin_token="")
    app = create_app(settings, store=Store(settings.db_path), stack=Stack(settings, rig.family.transport()))
    _, key = _held(rig)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://door") as client,
    ):
        made = await client.post(
            "/v1/agents", json={"name": "holder", "role": "observer", "grants": {"hold": "enforce"}}, headers=ADMIN
        )
        answer = (
            await client.post(
                "/v1/ops/withhold_card",
                json={"arguments": {"key": key, "reason": "x"}},
                headers={"Authorization": f"Bearer {made.json()['token']}"},
            )
        ).json()
    assert answer["outcome"] == "refused" and "HOOKSTACK_RELAY_ADMIN_TOKEN" in answer["told"]
    assert rig.relay.holds == []
