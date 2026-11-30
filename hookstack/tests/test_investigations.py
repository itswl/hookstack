"""An investigation a node offers, taken by an agent outside it and reported back.

A node on the `external` runtime runs no model: each turn waits to be taken
(`hookprobe/tests/test_engine_external.py` holds that half, and the rule that
an unaudited report is words for a person and nothing else). What the door
adds is who may take one: an agent granted `report`, which no role starts with.

What is held here: an offered investigation is on the queue with the moment
the offer lapses; one agent takes it and no other can; the report goes in
under the name of whoever took it and nobody else's; at shadow nothing reaches
the node and the report is kept in the door's own record; and what the agent
says it spent travels as its word.
"""

from __future__ import annotations

import time
from typing import Any

from hookstack.catalogue import BY_NAME, GRANTS, ROLES
from hookstack.door import SHADOW_TOLD
from tests.conftest import LEASH

KEY = "probe:inbound:40"
ITEM = f"investigation_offered:probe:{KEY}"
REPORT = "Root cause: /data and / are one filesystem on db-1.\n\nWhat I ran: df -h, lsblk."


async def test_an_offered_investigation_is_on_the_queue_first_with_when_the_offer_lapses(rig: Any) -> None:
    assert "report" in GRANTS and not any("report" in grants for grants in ROLES.values()), "a role came with report"
    old = rig.relay.event(source="inbound", title="an old dead letter")
    rig.relay.dead_letter(old)
    rig.node.offer(KEY, minutes=5)
    outside = await rig.agent("outside", role="observer", grants={"report": "enforce"})
    queue = await rig.read(outside, "list_work")
    first = queue["items"][0]
    assert (first["key"], first["kind"], first["where"], first["title"]) == (
        ITEM,
        "investigation_offered",
        "probe",
        "disk 94% on db-1",
    )
    assert first["why"] == "a node is offering this investigation to an investigator outside it"
    assert time.time() + 290 <= first["until"] <= time.time() + 301 and first["taken_by"] == ""
    assert first["refs"] == {"session": KEY, "trace": KEY}
    assert first["can"] == {"take_investigation": "enforce", "report_investigation": "enforce", "hand_over": "enforce"}
    assert queue["counts"]["investigation_offered"] == 1 and queue["problems"] == []
    # Every role's grants, and not this one: shown the offer, offered no way to take it.
    plain = await rig.agent("night-shift")
    (seen, *_) = (await rig.read(plain, "list_work"))["items"]
    assert seen["key"] == ITEM and seen["can"] == {"hand_over": "enforce"}
    refused = await rig.call(plain, "take_investigation", {"node": "probe", "session": KEY, "reason": "I can"})
    assert (refused["outcome"], refused["mode"]) == ("refused", "off") and rig.node.writes == []


async def test_one_agent_takes_it_is_handed_the_brief_and_no_other_can(rig: Any) -> None:
    rig.node.offer(KEY, brief="Title: disk 94% on db-1\n\nInvestigate, read-only, and report.")
    outside = await rig.agent("outside", role="observer", grants={"report": "enforce"})
    taken = await rig.call(outside, "take_investigation", {"node": "probe", "session": KEY, "reason": "I can look"})
    assert (taken["outcome"], taken["applied"]) == ("acted", True), taken
    assert taken["result"]["brief"] == "Title: disk 94% on db-1\n\nInvestigate, read-only, and report."
    assert taken["result"]["taken_by"] == "agent:outside" and taken["told"].startswith(
        "taken: the brief is in `result`"
    )
    assert rig.node.writes == [(f"/v1/runs/{KEY}/take", {"by": "agent:outside"})]
    # On the queue it is still there, taken, and no longer on the offer's clock.
    (item,) = [i for i in (await rig.read(outside, "list_work"))["items"] if i["kind"] == "investigation_offered"]
    assert item["taken_by"] == "agent:outside" and "until" not in item

    other = await rig.agent("other", role="observer", grants={"report": "enforce"})
    for op, extra in (("take_investigation", {}), ("report_investigation", {"content": "mine"})):
        answer = await rig.call(other, op, {"node": "probe", "session": KEY, "reason": "mine now", **extra})
        assert answer["outcome"] == "moot" and "agent:outside has taken that investigation" in answer["told"], answer
    assert len(rig.node.writes) == 1, "a second agent reached the node's doors"


async def test_the_report_goes_in_under_the_takers_name_with_what_it_says_it_spent(rig: Any) -> None:
    rig.node.offer(KEY)
    outside = await rig.agent("outside", role="observer", grants={"report": "enforce"})
    early = await rig.call(
        outside, "report_investigation", {"node": "probe", "session": KEY, "content": REPORT, "reason": "found it"}
    )
    assert (
        early["outcome"] == "moot" and early["told"] == "nobody has taken that investigation: take_investigation first"
    )
    await rig.call(outside, "take_investigation", {"node": "probe", "session": KEY, "reason": "I can look"})
    reported = await rig.call(
        outside,
        "report_investigation",
        {
            "node": "probe",
            "session": KEY,
            "content": REPORT,
            "cost_usd": 0.42,
            "tokens": 18000,
            "reason": "one filesystem; nothing to clean",
        },
    )
    assert (reported["outcome"], reported["applied"]) == ("acted", True), reported
    assert reported["told"].startswith("reported: filed as unaudited — your word, opening with your name.")
    assert reported["result"] == {"reported": True, "sessionKey": KEY, "unaudited": True}
    assert rig.node.writes[-1] == (
        f"/v1/runs/{KEY}/report",
        {"by": "agent:outside", "spend": {"cost_usd": 0.42, "tokens": 18000.0}, "text": REPORT},
    )
    # Answered: it is no longer on offer, and a second report is moot.
    assert [i for i in (await rig.read(outside, "list_work"))["items"] if i["kind"] == "investigation_offered"] == []
    again = await rig.call(
        outside, "report_investigation", {"node": "probe", "session": KEY, "content": "twice", "reason": "x"}
    )
    assert again["outcome"] == "moot" and "is offering no investigation" in again["told"]
    # The record has the one-line conclusion beside the act, under the agent's name.
    rows = (await rig.read(LEASH, "list_actions", {"agent": "outside"}))["rows"]
    done = next(row for row in rows if row["operation"] == "report_investigation" and row["outcome"] == "acted")
    assert (done["actor"], done["reason"], done["target"]) == (
        "agent:outside",
        "one filesystem; nothing to clean",
        f"probe {KEY}",
    )


async def test_a_turn_is_given_back_with_a_sentence_and_a_report_is_one_or_the_other(rig: Any) -> None:
    rig.node.offer(KEY)
    outside = await rig.agent("outside", role="observer", grants={"report": "enforce"})
    await rig.call(outside, "take_investigation", {"node": "probe", "session": KEY, "reason": "I can look"})
    for extra in ({}, {"content": REPORT, "failure": "and also none"}):
        neither = await rig.call(
            outside, "report_investigation", {"node": "probe", "session": KEY, "reason": "x", **extra}
        )
        assert neither["outcome"] == "refused" and "one of the two" in neither["told"], neither
    given = await rig.call(
        outside,
        "report_investigation",
        {"node": "probe", "session": KEY, "failure": "it needs a credential I do not hold", "reason": "not mine"},
    )
    assert given["outcome"] == "acted" and given["told"].startswith("given back: the run fails with your sentence")
    assert rig.node.writes[-1][1] == {
        "by": "agent:outside",
        "spend": {},
        "failure": "it needs a credential I do not hold",
    }


async def test_at_shadow_nothing_reaches_the_node_and_the_report_is_kept_in_the_doors_record(rig: Any) -> None:
    """A second opinion, before anybody decides an agent's word should reach a
    person as a report: the look reads the node, the write is not sent, and the
    record row holds what would have been said."""
    rig.node.offer(KEY)
    careful = await rig.agent("careful", role="observer", grants={"report": "shadow"})
    took = await rig.call(careful, "take_investigation", {"node": "probe", "session": KEY, "reason": "I can look"})
    assert (took["outcome"], took["told"], took["would"]) == ("would_have", SHADOW_TOLD, {"by": "agent:careful"})
    assert took["checked"] == BY_NAME["take_investigation"].shadow and rig.node.writes == []
    # The brief is a read, and reads need no grant: the run's own record has it.
    assert rig.node.offers[KEY]["taken_by"] == "", "a shadow take took the investigation"

    # A report at shadow needs an investigation the caller holds; say a person
    # gave it this one by hand, to see what it would have written.
    rig.node.offers[KEY].update(taken_by="agent:careful", until=None)
    long = "x" * 9000
    wrote = await rig.call(
        careful,
        "report_investigation",
        {"node": "probe", "session": KEY, "content": long, "seconds": 310, "reason": "what I would have said"},
    )
    assert (wrote["outcome"], wrote["applied"]) == ("would_have", False), wrote
    assert wrote["would"]["chars"] == 9000 and wrote["would"]["text"] == "x" * 4000, "the row holds a capped copy"
    assert wrote["would"]["by"] == "agent:careful" and wrote["would"]["spend"] == {"seconds": 310.0}
    assert rig.node.writes == [] and KEY in rig.node.offers, "a shadow report reached the node"
    rows = (await rig.read(careful, "list_actions"))["rows"]
    assert {(row["operation"], row["outcome"]) for row in rows} == {
        ("take_investigation", "would_have"),
        ("report_investigation", "would_have"),
    }


async def test_what_is_not_on_offer_is_moot_and_a_node_built_before_the_door_is_not_a_problem(rig: Any) -> None:
    outside = await rig.agent("outside", role="observer", grants={"report": "enforce"})
    absent = await rig.call(outside, "take_investigation", {"node": "probe", "session": KEY, "reason": "x"})
    assert absent["outcome"] == "moot" and absent["told"] == f"node 'probe' is offering no investigation {KEY!r}"
    unknown = await rig.call(outside, "take_investigation", {"node": "nowhere", "session": KEY, "reason": "x"})
    assert unknown["outcome"] == "refused" and "not told about a node called 'nowhere'" in unknown["told"]
    # The node's own refusal — it lapsed between the look and the act — in its words.
    rig.node.offer(KEY)

    async def lapse(request: Any) -> Any:
        rig.node.offers.pop(KEY, None)
        return await original(request)

    original = rig.node.take
    rig.node.app.router.routes = [
        route
        if getattr(route, "path", "") != "/v1/runs/{session}/take"
        else type(route)(route.path, lapse, methods=["POST"])
        for route in rig.node.app.router.routes
    ]
    late = await rig.call(outside, "take_investigation", {"node": "probe", "session": KEY, "reason": "x"})
    assert late["outcome"] == "refused" and late["told"].startswith("nothing is on offer under that session")
    # A node from before `/v1/offers` existed answers 404 there. The queue is
    # whole all the same, and says nothing is wrong: there is nothing to read.
    rig.node.app.router.routes = [r for r in rig.node.app.router.routes if getattr(r, "path", "") != "/v1/offers"]
    queue = await rig.read(outside, "list_work")
    assert queue["problems"] == [] and queue["counts"]["investigation_offered"] == 0
