"""Writing: checked before done, done under the agent's name, and written down.

Three rungs and these hold each to what it promises.

`off` — not offered. Nothing reaches a service, and the attempt is on the
record, because "the agent tried to approve" is a thing a person wants to know.

`shadow` — checked, not done. The read doors are asked what they see and the
answer says what would have been sent; no write door is touched.

`enforce` — done, with `agent:<name>` on it wherever the service records who,
and told to the pipe wherever a card's button performs the same act, so the
board says who answered.

And through all three: a person's word is the last word. Where a person has
already ruled, approved or labelled, the door answers `moot` and nothing is
sent — an agent cannot overwrite a person, and another agent's answer can be
reconsidered by the next one.
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from hookstack.catalogue import BY_NAME, GRANTS, OPS, WRITE
from hookstack.door import SHADOW_TOLD
from hookstack.settings import Settings
from tests.conftest import LEASH

EVERYTHING = {grant: "enforce" for grant in GRANTS}


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _one(rig: Any, **setups: Any) -> dict[str, str]:
    """One parked procedure, one finished run, one open memory line."""
    proposal = rig.node.park_proposal("probe:inbound:12")
    rig.node.park_run("probe:inbound:13", title="cpu 97%")
    suggestion = rig.node.park_suggestion("probe:inbound:13")
    return {"proposal": proposal, "session": "probe:inbound:12", "suggestion": suggestion}


async def test_at_shadow_a_write_is_checked_recorded_and_not_done(rig: Any) -> None:
    token = await rig.agent("careful", shadow=True)
    ids = await _one(rig)

    answer = await rig.call(
        token, "approve", {"node": "probe", "proposal": ids["proposal"], "reason": "the report names the disk"}
    )

    assert (answer["outcome"], answer["applied"], answer["mode"]) == ("would_have", False, "shadow")
    assert answer["reason"] == "the report names the disk"
    assert answer["would"] == {
        "hash": rig.node.proposals[ids["proposal"]]["hash"],
        "note": "the report names the disk",
        "by": "agent:careful",
    }
    assert answer["proposal"]["status"] == "proposed" and "read side" in answer["checked"]
    assert rig.node.writes == [] and rig.relay.presses == [], "no write door was touched, anywhere"
    row = (await rig.read(token, "list_actions"))["rows"][0]
    assert (row["operation"], row["mode"], row["outcome"], row["reason"]) == (
        "approve",
        "shadow",
        "would_have",
        "the report names the disk",
    )
    assert row["detail"]["told"] == answer["told"] == "checked, not done: nothing is sent to a write door"
    assert answer["recorded"] == row["id"]

    # A dry run is the same answer for an agent that stands at enforce.
    bold = await rig.agent("bold")
    dry = await rig.call(
        bold, "approve", {"node": "probe", "proposal": ids["proposal"], "reason": "just checking"}, dry_run=True
    )
    assert (dry["outcome"], dry["mode"], dry["applied"]) == ("would_have", "shadow", False)
    assert rig.node.writes == [] and rig.node.proposals[ids["proposal"]]["status"] == "proposed"


async def test_at_enforce_the_act_reaches_the_service_under_the_agents_name(rig: Any) -> None:
    token = await rig.agent("night-shift")
    ids = await _one(rig)

    answer = await rig.call(
        token, "approve", {"node": "probe", "proposal": ids["proposal"], "reason": "the report names the disk"}
    )

    assert (answer["outcome"], answer["applied"], answer["mode"]) == ("acted", True, "enforce")
    assert answer["told"] == "approved as read: 1 step(s) are the node's to run"
    assert answer["result"] == {"approved": True, "id": ids["proposal"], "status": "executed"}
    assert answer["written_down"] is True and answer["recorded"]
    assert rig.node.writes == [
        (
            f"/v1/remediations/{ids['proposal']}/approve",
            {
                "hash": rig.node.proposals[ids["proposal"]]["hash"],
                "note": "the report names the disk",
                "by": "agent:night-shift",
            },
        )
    ], "the approval names the version the door read, and who approved"
    assert rig.node.proposals[ids["proposal"]]["approved_by"] == "agent:night-shift"

    # The pipe was told, as a card's press would have told it: same kind, same chain.
    assert rig.relay.presses == [
        {
            "kind": "approve",
            "actor": "agent:night-shift",
            "outcome": answer["told"],
            "pressed_at": rig.relay.presses[0]["pressed_at"],
            "ref": "probe:inbound:12",
        }
    ]

    # Decided is decided: the second press is moot, and reaches nobody.
    again = await rig.call(token, "approve", {"node": "probe", "proposal": ids["proposal"], "reason": "again"})
    assert again["outcome"] == "moot" and again["applied"] is False
    assert "the proposal is executed, not parked" in again["told"]
    assert len(rig.node.writes) == 1 and len(rig.relay.presses) == 1


async def test_without_the_grant_nothing_is_tried_and_the_attempt_is_on_the_record(rig: Any) -> None:
    token = await rig.agent("watcher", role="observer")
    ids = await _one(rig)

    answer = await rig.call(token, "approve", {"node": "probe", "proposal": ids["proposal"], "reason": "looks fine"})

    assert (answer["outcome"], answer["mode"], answer["applied"]) == ("refused", "off", False)
    assert answer["told"] == "not granted: this caller has no approve grant"
    assert "hand_over" in answer["hint"]
    assert rig.node.writes == [] and rig.relay.presses == []
    rows = (await rig.read(token, "list_actions"))["rows"]
    assert [(row["operation"], row["outcome"], row["mode"]) for row in rows] == [("approve", "refused", "off")]
    # And a dry run does not open it either.
    assert (
        await rig.call(token, "approve", {"node": "probe", "proposal": ids["proposal"], "reason": "x"}, dry_run=True)
    )["mode"] == "off"
    # A person's key may: the same operation, enforce, under their own name.
    person = await rig.call(
        "leash-key", "approve", {"node": "probe", "proposal": ids["proposal"], "reason": "I read it"}, actor="Dana"
    )
    assert (person["outcome"], person["mode"]) == ("acted", "enforce")
    assert rig.node.proposals[ids["proposal"]]["approved_by"] == "operator:Dana"


async def test_a_persons_ruling_is_the_last_word_and_an_agents_can_be_reconsidered(rig: Any) -> None:
    agent, other = await rig.agent("night-shift"), await rig.agent("other")
    rig.node.park_run("probe:inbound:1")
    rig.node.park_run("probe:inbound:2")
    rig.node.park_run("probe:inbound:3")
    ruled = {"node": "probe", "session": "probe:inbound:1", "ruling": "useless", "why": "it named no cause"}
    person_ruled = rig.node.runs["probe:inbound:1"]
    person_ruled.update(ruling="useful", ruled_by="ou_dana")

    # A person said useful; the agent says useless: not sent.
    moot = await rig.call(agent, "rule_run", ruled)
    assert moot["outcome"] == "moot" and moot["told"] == "a person already ruled this useful"
    assert rig.node.writes == [] and person_ruled["ruled_by"] == "ou_dana"
    # A ruling with NO name is a person's too: it is what a press on the
    # investigator's own console leaves, and what every ruling was before this.
    rig.node.park_run("probe:inbound:4").update(ruling="useful", ruled_by="")
    answer = await rig.call(agent, "rule_run", {**ruled, "session": "probe:inbound:4"})
    assert (answer["outcome"], answer["told"]) == ("moot", "a person already ruled this useful"), answer
    assert rig.node.writes == []
    # The same ruling is already standing.
    same = await rig.call(agent, "rule_run", {**ruled, "ruling": "useful"})
    assert same["outcome"] == "moot" and "already ruled useful, by ou_dana" in same["told"]
    # An inference is not a person's word: an operator's real answer may replace it.
    rig.node.runs["probe:inbound:2"].update(ruling="useful", ruled_by="patrol:self-review")
    acted = await rig.call(agent, "rule_run", {**ruled, "session": "probe:inbound:2"})
    assert acted["outcome"] == "acted" and ": withdrew 1 runbook this run taught" in acted["told"]
    # Another agent's ruling can be reconsidered by the next agent; the same one, by its own author, stands.
    assert (
        await rig.call(
            other, "rule_run", {**ruled, "session": "probe:inbound:3", "ruling": "useful", "why": "named it"}
        )
    )["outcome"] == "acted"
    assert (await rig.call(agent, "rule_run", {**ruled, "session": "probe:inbound:3"}))["outcome"] == "acted"
    assert (
        await rig.call(
            other, "rule_run", {**ruled, "session": "probe:inbound:3", "ruling": "useful", "why": "named it"}
        )
    )["outcome"] == "acted"
    assert rig.node.runs["probe:inbound:3"]["ruled_by"] == "agent:other"
    assert rig.node.writes[-1] == (
        "/v1/runs/probe:inbound:3/ruling",
        {"ruling": "useful", "by": "agent:other", "why": "named it"},
    ), "the why is filed with the ruling, beside who gave it"

    # The judge's ledgers, by the same rule.
    by_person = rig.judge.verdict(title="a", correlation="hr-1")
    by_agent = rig.judge.verdict(title="b", correlation="hr-2")
    rig.judge.rows[by_person].update(mattered="yes", mattered_actor="ou_dana")
    rig.judge.rows[by_person].update(label_importance="low", label_actor="ou_dana")
    rig.judge.rows[by_agent].update(agent_mattered="no", agent_mattered_actor="agent:retired")
    rig.judge.rows[by_agent].update(label_importance="high", label_actor="agent:retired")
    assert (await rig.call(agent, "rule_judgement", {"judgement_id": by_person, "ruling": "useless", "reason": "x"}))[
        "outcome"
    ] == "moot"
    assert (await rig.call(agent, "label", {"judgement_id": by_person, "importance": "high", "reason": "x"}))[
        "told"
    ] == ("a person already labelled this low")
    assert (await rig.call(agent, "label", {"judgement_id": by_person, "importance": "low", "reason": "x"}))[
        "told"
    ] == ("already labelled low")
    overruled = await rig.call(
        agent, "rule_judgement", {"judgement_id": by_agent, "ruling": "useful", "reason": "it was"}
    )
    assert overruled["outcome"] == "acted" and "on the agent ledger" in overruled["told"]
    relabelled = await rig.call(agent, "label", {"judgement_id": by_agent, "importance": "low", "reason": "it was low"})
    assert relabelled["outcome"] == "acted"
    assert rig.judge.rows[by_agent]["label_actor"] == "agent:night-shift"
    # An unnamed label — a press on the judge's own queue — is a person's as well.
    rig.judge.rows[by_person].update(label_importance="low", label_actor="")
    unnamed = await rig.call(agent, "label", {"judgement_id": by_person, "importance": "high", "reason": "x"})
    assert (unnamed["outcome"], unnamed["told"]) == ("moot", "a person already labelled this low"), unnamed
    assert rig.judge.writes[-1][0] != f"/judgements/{by_person}/label", "the unnamed label was sent over"
    # And the person's row is exactly as the person left it.
    assert (rig.judge.rows[by_person]["mattered"], rig.judge.rows[by_person]["label_importance"]) == ("yes", "low")
    assert rig.relay.presses[-1] == {
        "kind": "label",
        "actor": "agent:night-shift",
        "outcome": "labelled low",
        "pressed_at": rig.relay.presses[-1]["pressed_at"],
        "ref": "hr-2",
    }, "the press joins the alert's chain by the verdict's own handle"


# Every write, with the state its read side needs to say "go on" — so each
# answer below is a checked shadow answer and not a moot one.
_SHADOW: dict[str, tuple[Any, str]] = {
    "silence": (lambda i: {"source": "inbound", "minutes": 30, "reason": "flapping"}, ""),
    "unsilence": (lambda i: {"silence_id": 1, "reason": "it stopped"}, "silence"),
    "retry_delivery": (lambda i: {"delivery_id": 100, "reason": "the chat is back"}, "dead"),
    "label": (lambda i: {"judgement_id": 1, "importance": "medium", "reason": "the platform was right"}, "verdict"),
    "rule_judgement": (lambda i: {"judgement_id": 1, "ruling": "useful", "reason": "it mattered"}, "verdict"),
    "rule_condition": (
        lambda i: {"node": "probe", "title": "disk", "verdict": "not_worth_it", "why": "six a day"},
        "",
    ),
    "rule_run": (
        lambda i: {"node": "probe", "session": "probe:inbound:13", "ruling": "useful", "why": "named it"},
        "",
    ),
    "approve": (lambda i: {"node": "probe", "proposal": i["proposal"], "reason": "ok"}, ""),
    "reject": (lambda i: {"node": "probe", "proposal": i["proposal"], "reason": "no"}, ""),
    "remember": (lambda i: {"node": "probe", "suggestion": i["suggestion"], "reason": "true"}, ""),
    "forget": (lambda i: {"node": "probe", "suggestion": i["suggestion"], "reason": "false"}, ""),
    "write_skill": (
        lambda i: {"node": "probe", "name": "db-latency", "content": "# v1", "reason": "same fix thrice"},
        "",
    ),
    "forget_skill": (lambda i: {"node": "probe", "name": "db-latency", "reason": "wrong"}, "skill"),
    "review_skill": (
        lambda i: {"node": "probe", "name": "db-latency", "verdict": "reviewed", "reason": "read it"},
        "skill",
    ),
    "follow_up": (
        lambda i: {"node": "probe", "session": "probe:inbound:13", "message": "why", "reason": "x"},
        "",
    ),
    "retry_run": (lambda i: {"node": "probe", "session": "probe:inbound:13", "reason": "blip"}, "failed"),
    "stop_run": (lambda i: {"node": "probe", "session": "probe:inbound:13", "reason": "runaway"}, "running"),
    "handoff": (lambda i: {"node": "probe", "session": "probe:inbound:13", "reason": "I read it"}, ""),
    "hand_over": (lambda i: {"key": f"proposal_waiting:probe:{i['proposal']}", "reason": "needs a person"}, ""),
    # A wake carries its reason in the open: the body IS what it woke people for.
    "wake": (lambda i: {"title": "look at this", "body": "the disk is at 97%"}, ""),
    # An investigation a node offers: taking it at shadow takes nothing, and a
    # report on one the caller holds is kept in this door's record and goes nowhere.
    "take_investigation": (lambda i: {"node": "probe", "session": "probe:inbound:40", "reason": "I can look"}, ""),
    "report_investigation": (
        lambda i: {"node": "probe", "session": "probe:inbound:41", "content": "Root cause: x.", "reason": "found it"},
        "",
    ),
    # A card waiting on the pipe's hold; the look reads it, and the hold door is never asked.
    "hold_card": (lambda i: {"key": f"card_held:relay:{i['held']}", "minutes": 10, "reason": "reading the trace"}, ""),
    "release_card": (lambda i: {"key": f"card_held:relay:{i['held']}", "reason": "settled what I could"}, ""),
    "withhold_card": (lambda i: {"key": f"card_held:relay:{i['held']}", "reason": "the fourth flap tonight"}, ""),
    # The pipe is asked to validate, and keeps nothing: no proposal filed, no card.
    "propose_route": (
        lambda i: {"find": "send_to: [ops]", "replace": "send_to: [ops, pager]", "reason": "the pager was left out"},
        "",
    ),
}


async def test_every_write_at_shadow_says_what_it_would_have_sent_and_that_it_was_not(rig: Any) -> None:
    """The whole-stack smoke found the first version of this answer: a ruling
    checked at shadow said `would: {}`. An answer whose whole job is "this is
    what I would have done" owes the what for every operation — and owes the
    "was not", in words, where no reader has to know the envelope to find it."""
    assert {op.name for op in OPS if op.kind == WRITE} == set(_SHADOW), "a write is missing from this table"
    token = await rig.agent("careful", grants={grant: "shadow" for grant in GRANTS})
    ids = await _one(rig)
    rig.relay.silences.append({"id": 1, "source": "inbound", "until_ts": time.time() + 600})
    rig.relay.event(source="inbound", title="a")
    rig.relay.dead_letter(1)
    ids["held"] = rig.relay.event(source="judge-notify", title="a card that waits")
    rig.relay.hold(ids["held"])
    rig.node.offer("probe:inbound:40")
    rig.node.offer("probe:inbound:41")
    rig.node.offers["probe:inbound:41"].update(taken_by="agent:careful", until=None)
    rig.judge.verdict(title="a", correlation="hr-1")
    rig.node.skills["db-latency"] = {"content": "# v1", "reviewed": False}
    rig.relay.traces["probe:inbound:12"] = {
        "origin": {"id": 5},
        "returns": [],
        "human_actions": [],
        "agent_actions": [],
        "recoveries": [],
        "refires": [],
    }

    for op, (args_of, state) in _SHADOW.items():
        if state == "failed":
            rig.node.runs["probe:inbound:13"]["status"] = "failed"
        elif state == "running":
            rig.node.runs["probe:inbound:13"]["status"] = "running"
        else:
            rig.node.runs["probe:inbound:13"]["status"] = "completed"

        answer = await rig.call(token, op, args_of(ids))

        assert (answer["outcome"], answer["mode"], answer["applied"]) == ("would_have", "shadow", False), (op, answer)
        assert answer["told"] == SHADOW_TOLD and answer["checked"] == BY_NAME[op].shadow, op
        assert answer["would"], f"{op} says it would have done something, and not what"
        assert answer["would"].get("by") in (None, "agent:careful"), op
    assert rig.node.writes == [] and rig.judge.writes == [] and rig.relay.presses == [] and rig.relay.signals == []
    assert len(rig.relay.silences) == 1 and rig.relay.proposals == [] and rig.relay.holds == []
    rows = (await rig.read(token, "list_actions"))["rows"]
    assert len(rows) == len(_SHADOW) and {row["outcome"] for row in rows} == {"would_have"}


async def test_the_read_side_answers_before_a_write_door_is_touched(rig: Any) -> None:
    """Each of these would have been a 404 or a 409 from the service. Asked of
    the read doors first, they cost no write, leave no refused row in the
    service's own ledger, and say the same thing."""
    token = await rig.agent("night-shift", grants=EVERYTHING)
    ids = await _one(rig)
    n = rig.node
    n.park_run("probe:inbound:20", status="running")
    n.skills["db-latency"] = {"content": "# v1", "reviewed": False}
    n.suggestions[ids["suggestion"]]["status"] = "accepted"
    n.proposals[ids["proposal"]]["status"] = "executed"
    n.runs["probe:inbound:13"].update(status="failed")
    rig.relay.events[rig.relay.event(source="inbound", title="t")]["deliveries"].append(
        {"id": 8, "channel": "ops", "status": "sent", "attempts": 1, "sent_at": time.time() - 5}
    )

    cases = [
        ("unsilence", {"silence_id": 9, "reason": "x"}, "no live silence has the id 9"),
        ("retry_delivery", {"delivery_id": 8, "reason": "x"}, "is sent, not dead: nothing to retry"),
        ("approve", {"node": "probe", "proposal": "ffff", "reason": "x"}, "no proposal 'ffff'"),
        (
            "approve",
            {"node": "probe", "proposal": ids["proposal"], "reason": "x"},
            "the proposal is executed, not parked",
        ),
        (
            "reject",
            {"node": "probe", "proposal": ids["proposal"], "reason": "x"},
            "the proposal is executed, not parked",
        ),
        ("remember", {"node": "probe", "suggestion": ids["suggestion"], "reason": "x"}, "no open suggestion"),
        ("forget", {"node": "probe", "suggestion": "s9", "reason": "x"}, "no open suggestion"),
        ("forget_skill", {"node": "probe", "name": "nope", "reason": "x"}, "no runbook 'nope'"),
        ("review_skill", {"node": "probe", "name": "nope", "verdict": "reviewed", "reason": "x"}, "no runbook 'nope'"),
        (
            "review_skill",
            {"node": "probe", "name": "db-latency", "verdict": "accept", "reason": "x"},
            "no consolidation proposal",
        ),
        ("follow_up", {"node": "probe", "session": "probe:inbound:20", "message": "why", "reason": "x"}, "still going"),
        (
            "retry_run",
            {"node": "probe", "session": "probe:inbound:12", "reason": "x"},
            "completed, so there is nothing to retry",
        ),
        ("stop_run", {"node": "probe", "session": "probe:inbound:12", "reason": "x"}, "nothing to stop"),
        ("handoff", {"node": "probe", "session": "probe:inbound:20", "reason": "x"}, "still going"),
        (
            "rule_run",
            {"node": "probe", "session": "probe:inbound:99", "ruling": "useful", "why": "x"},
            "no investigation",
        ),
        ("hand_over", {"key": "card_waiting:relay:424242", "reason": "x"}, "not in the queue now"),
    ]
    for op, args, told in cases:
        answer = await rig.call(token, op, args)
        assert answer["outcome"] == "moot", (op, answer)
        assert told in answer["told"], (op, answer["told"])
        assert answer["applied"] is False and answer["mode"] == "enforce"
    assert n.writes == [] and rig.relay.presses == [] and rig.relay.signals == []
    assert {row["outcome"] for row in (await rig.read(token, "list_actions"))["rows"]} == {"moot"}

    # A name the door itself will not pass on is refused here, before any service is asked.
    bad = await rig.call(token, "write_skill", {"node": "probe", "name": "Bad Name", "content": "x", "reason": "x"})
    assert bad["outcome"] == "refused" and "lowercase letters" in bad["told"]

    # A node this door is not told about, and one that does not answer.
    unknown = await rig.call(token, "rule_run", {"node": "elsewhere", "session": "s", "ruling": "useful", "why": "x"})
    assert (unknown["outcome"], unknown["service"]) == ("refused", "elsewhere")
    assert "not told about a node called 'elsewhere'" in unknown["told"] and n.writes == []


async def test_what_the_node_refuses_is_the_outcome_in_the_nodes_own_words(rig: Any) -> None:
    token = await rig.agent("night-shift")
    careful = await rig.agent("careful", shadow=True)
    blocked = rig.node.park_proposal("probe:inbound:1", refusal="matches no allowlist pattern")
    rig.node.park_proposal("probe:inbound:2")

    # At shadow the read side IS the gate's answer.
    checked = await rig.call(careful, "approve", {"node": "probe", "proposal": blocked, "reason": "x"})
    assert (checked["outcome"], checked["mode"]) == ("refused", "shadow")
    assert checked["told"] == "the node's gate would refuse it: matches no allowlist pattern"
    assert rig.node.writes == []

    # At enforce the node's own gate decides, and its words come back.
    refused = await rig.call(token, "approve", {"node": "probe", "proposal": blocked, "reason": "x"})
    assert (refused["outcome"], refused["applied"]) == ("refused", False)
    assert refused["told"] == "step 'look': matches no allowlist pattern" and refused["service"] == "probe"
    assert refused["unreachable"] is False and rig.node.proposals[blocked]["status"] == "proposed"
    assert rig.relay.presses == [], "nothing happened, so the pipe is told nothing"

    # Read, then changed: the node refuses the press, and the door says so.
    rig.node.race = True  # the file is rewritten between the listing and the press
    changed = next(k for k, row in rig.node.proposals.items() if row["session_key"] == "probe:inbound:2")
    raced = await rig.call(token, "approve", {"node": "probe", "proposal": changed, "reason": "x"})
    assert raced["outcome"] == "refused" and "not the one that was read" in raced["told"]
    assert rig.node.proposals[changed]["status"] == "proposed", "a refused press leaves the row as it was"

    rows = (await rig.read(token, "list_actions"))["rows"]
    assert [row["outcome"] for row in rows] == ["refused", "refused"]
    assert rows[0]["detail"]["status"] == 409 and "written_down" not in rows[0]["detail"]


async def test_a_service_that_cannot_be_reached_is_refused_not_acted(rig: Any) -> None:
    token = await rig.agent("night-shift")
    rig.family.hosts.pop("probe")
    try:
        answer = await rig.call(token, "rule_run", {"node": "probe", "session": "s", "ruling": "useful", "why": "x"})
        assert (answer["outcome"], answer["unreachable"], answer["service"]) == ("refused", True, "probe")
        assert "unreachable" in answer["told"]
    finally:
        rig.family.hosts["probe"] = rig.node.app


@pytest.mark.parametrize(
    ("op", "args_of", "received", "by_field"),
    [
        ("silence", lambda i: {"source": "inbound", "minutes": 30, "reason": "flapping"}, "relay", "note"),
        ("label", lambda i: {"judgement_id": 1, "importance": "medium", "reason": "platform was right"}, "judge", "by"),
        ("rule_judgement", lambda i: {"judgement_id": 1, "ruling": "useful", "reason": "it mattered"}, "judge", "by"),
        (
            "rule_condition",
            lambda i: {"node": "probe", "title": "disk", "verdict": "not_worth_it", "why": "six a day"},
            "node",
            "by",
        ),
        (
            "rule_run",
            lambda i: {"node": "probe", "session": "probe:inbound:13", "ruling": "useful", "why": "named it"},
            "node",
            "by",
        ),
        ("approve", lambda i: {"node": "probe", "proposal": i["proposal"], "reason": "ok"}, "node", "by"),
        ("reject", lambda i: {"node": "probe", "proposal": i["proposal"], "reason": "no"}, "node", "by"),
        ("remember", lambda i: {"node": "probe", "suggestion": i["suggestion"], "reason": "true"}, "node", "by"),
        ("forget", lambda i: {"node": "probe", "suggestion": i["suggestion"], "reason": "false"}, "node", "by"),
        (
            "write_skill",
            lambda i: {"node": "probe", "name": "db-latency", "content": "# v1", "reason": "same fix thrice"},
            "node",
            "by",
        ),
        (
            "review_skill",
            lambda i: {"node": "probe", "name": "db-latency", "verdict": "reviewed", "reason": "read it"},
            "node",
            "by",
        ),
        ("retry_run", lambda i: {"node": "probe", "session": "probe:inbound:13", "reason": "blip"}, "node", "by"),
        ("handoff", lambda i: {"node": "probe", "session": "probe:inbound:13", "reason": "I read it"}, "node", "by"),
    ],
)
async def test_every_write_that_can_name_who_names_the_agent(
    rig: Any, op: str, args_of: Any, received: str, by_field: str
) -> None:
    """What a service records as "who" says the agent, by its actor string — so
    a row read on the node itself, with no door in sight, says an agent did it."""
    token = await rig.agent("night-shift", grants=EVERYTHING)
    ids = await _one(rig)
    rig.judge.verdict(title="a", correlation="hr-1")
    if op == "retry_run":
        rig.node.runs["probe:inbound:13"]["status"] = "failed"
    if op == "review_skill":
        rig.node.skills["db-latency"] = {"content": "# v1", "reviewed": False}

    answer = await rig.call(token, op, args_of(ids))

    assert answer["outcome"] == "acted", answer
    body = (
        rig.relay.silences[-1]
        if received == "relay"
        else rig.judge.writes[-1][1]
        if received == "judge"
        else rig.node.writes[-1][1]
    )
    assert body[by_field] == "agent:night-shift" or body[by_field].startswith("by agent:night-shift — "), body


@pytest.mark.parametrize(
    ("op", "args_of", "kind", "ref_of"),
    [
        ("silence", lambda i: {"source": "inbound", "reason": "flapping"}, "silence", lambda i, r: ""),
        (
            "label",
            lambda i: {"judgement_id": 1, "importance": "medium", "reason": "right"},
            "label",
            lambda i, r: "hr-1",
        ),
        (
            "rule_judgement",
            lambda i: {"judgement_id": 1, "ruling": "useless", "reason": "noise"},
            "useless",
            lambda i, r: "hr-1",
        ),
        (
            "rule_condition",
            lambda i: {"node": "probe", "title": "disk", "verdict": "not_worth_it", "why": "six a day"},
            "rule_condition",
            lambda i, r: "",
        ),
        (
            "rule_run",
            lambda i: {"node": "probe", "session": "probe:inbound:13", "ruling": "useful", "why": "named it"},
            "useful",
            lambda i, r: "probe:inbound:13",
        ),
        (
            "approve",
            lambda i: {"node": "probe", "proposal": i["proposal"], "reason": "ok"},
            "approve",
            lambda i, r: "probe:inbound:12",
        ),
        (
            "reject",
            lambda i: {"node": "probe", "proposal": i["proposal"], "reason": "no"},
            "reject",
            lambda i, r: "probe:inbound:12",
        ),
        (
            "remember",
            lambda i: {"node": "probe", "suggestion": i["suggestion"], "reason": "true"},
            "remember",
            lambda i, r: "probe:inbound:13",
        ),
        (
            "follow_up",
            lambda i: {"node": "probe", "session": "probe:inbound:13", "message": "why", "reason": "ask"},
            "followup",
            lambda i, r: "probe:inbound:13",
        ),
        (
            "retry_run",
            lambda i: {"node": "probe", "session": "probe:inbound:13", "reason": "blip"},
            "retry",
            lambda i, r: "probe:inbound:13",
        ),
        (
            "handoff",
            lambda i: {"node": "probe", "session": "probe:inbound:13", "reason": "read"},
            "handoff",
            lambda i, r: "probe:inbound:13",
        ),
    ],
)
async def test_the_pipe_is_told_of_every_press_a_card_could_have_made(
    rig: Any, op: str, args_of: Any, kind: str, ref_of: Any
) -> None:
    token = await rig.agent("night-shift", grants=EVERYTHING)
    ids = await _one(rig)
    rig.judge.verdict(title="a", correlation="hr-1")
    if op == "retry_run":
        rig.node.runs["probe:inbound:13"]["status"] = "failed"

    answer = await rig.call(token, op, args_of(ids))

    assert answer["outcome"] == "acted" and answer["written_down"] is True, answer
    (press,) = rig.relay.presses
    assert (press["kind"], press["actor"], press["ref"]) == (kind, "agent:night-shift", ref_of(ids, rig))
    assert press["outcome"] == answer["told"]


async def test_what_no_card_performs_is_not_written_down_as_a_press(rig: Any) -> None:
    token = await rig.agent("night-shift", grants=EVERYTHING)
    ids = await _one(rig)
    rig.node.skills["db-latency"] = {"content": "# v1", "reviewed": False}
    rig.node.park_run("probe:inbound:20", status="running")
    rig.relay.silences.append({"id": 4, "source": "inbound", "condition": "", "until_ts": time.time() + 60})
    rig.relay.dead_letter(
        next(iter(rig.relay.events)) if rig.relay.events else rig.relay.event(source="inbound", title="t")
    )
    done = [
        await rig.call(token, "unsilence", {"silence_id": 4, "reason": "over"}),
        await rig.call(token, "retry_delivery", {"delivery_id": 100, "reason": "chat is back"}),
        await rig.call(token, "forget", {"node": "probe", "suggestion": ids["suggestion"], "reason": "false"}),
        await rig.call(
            token, "write_skill", {"node": "probe", "name": "db-latency", "content": "# v2", "reason": "thrice"}
        ),
        await rig.call(
            token, "review_skill", {"node": "probe", "name": "db-latency", "verdict": "reviewed", "reason": "read"}
        ),
        await rig.call(token, "stop_run", {"node": "probe", "session": "probe:inbound:20", "reason": "wrong question"}),
    ]
    assert [answer["outcome"] for answer in done] == ["acted"] * 6, done
    assert rig.relay.presses == [] and all(answer["written_down"] for answer in done)


async def test_the_act_stands_when_the_pipe_cannot_be_told(rig: Any) -> None:
    token = await rig.agent("night-shift")
    ids = await _one(rig)
    rig.relay.admin = "rotated"
    try:
        answer = await rig.call(token, "approve", {"node": "probe", "proposal": ids["proposal"], "reason": "ok"})
        assert (answer["outcome"], answer["written_down"]) == ("acted", False)
        assert rig.node.proposals[ids["proposal"]]["status"] == "executed", "the act is done; only the telling failed"
    finally:
        rig.relay.admin = "pipe-admin"


async def test_hand_over_reaches_people_through_the_pipe_and_lets_go_of_the_item(rig: Any) -> None:
    token = await rig.agent("night-shift")
    ids = await _one(rig)
    key = f"proposal_waiting:probe:{ids['proposal']}"
    await rig.call(token, "take_work", {"key": key})
    rig.relay.traces["probe:inbound:12"] = {
        "origin": {"id": 5},
        "returns": [],
        "human_actions": [],
        "agent_actions": [],
        "recoveries": [],
        "refires": [],
    }

    answer = await rig.call(token, "hand_over", {"key": key, "reason": "the step deletes logs on a prod host"})

    assert (answer["outcome"], answer["applied"]) == ("acted", True)
    assert answer["told"] == "handed to people as event 901: the pipe carries it from here"
    # The family's own dialect — the one the judge and the investigator hand
    # back — so the pipe dresses it for any chat. The pipe's own suite pushes
    # this shape through its real pipeline (test_operator_door.py).
    (signal,) = rig.relay.signals
    assert set(signal) == {"meta", "analysis", "identity", "links"}
    assert signal["meta"] == {
        "alert_name": "Handed to you · disk 94%",
        "source": "operator-door",
        "importance": "high",
        "actor": "agent:night-shift",
        "correlation_id": "hr-5",
        "timestamp": signal["meta"]["timestamp"],
    }
    assert 0 < time.time() - signal["meta"]["timestamp"] < 60
    summary = signal["analysis"]["summary"]
    assert signal["analysis"]["event_type"] == "hand-over"
    assert summary.splitlines()[0] == "agent:night-shift handed this over."
    assert "Why: the step deletes logs on a prod host" in summary
    assert "What it is: a procedure is parked, waiting to be approved or refused." in summary
    assert f"key {key}" in summary and "detail" not in signal["analysis"], "a webhook has no thread for a detail"
    assert signal["identity"] == {"by": "agent:night-shift", "key": key}
    assert signal["links"] == [{"text": "the board", "url": "http://127.0.0.1:8100/"}]
    assert answer["written_down"] is True

    # The item says it was handed over, the claim is gone, and the queue still lists it —
    # it is a person's now, not vanished.
    item = next(row for row in (await rig.read(token, "list_work"))["items"] if row["key"] == key)
    assert item["handed_over"]["by"] == "agent:night-shift" and "taken" not in item
    assert item["handed_over"]["reason"] == "the step deletes logs on a prod host"
    given = (await rig.read(token, "shift_review", {"hours": 1}))["hand_overs"]
    assert [(row["key"], row["event_id"], row["outcome"]) for row in given] == [(key, 901, "sent")]

    # In shadow nothing is sent; a person hears nothing until it is enforce.
    careful = await rig.agent("careful", shadow=True)
    checked = await rig.call(careful, "hand_over", {"key": key, "reason": "still unsure"})
    assert (checked["outcome"], len(rig.relay.signals)) == ("would_have", 1)
    assert checked["would"] == {"to": "people, through the pipe", "reason": "still unsure"}


async def test_a_person_is_woken_only_when_an_agent_with_the_grant_says_so(rig: Any) -> None:
    token = await rig.agent("night-shift")
    rig.relay.traces["hr-5"] = {
        "origin": {"id": 5},
        "returns": [],
        "human_actions": [],
        "agent_actions": [],
        "recoveries": [],
        "refires": [],
    }

    woke = await rig.call(
        token,
        "wake",
        {
            "title": "Dead letters on the way to people",
            "body": "The chat bridge is refusing cards.",
            "level": "critical",
            "ref": "hr-5",
        },
    )
    assert (woke["outcome"], woke["told"]) == ("acted", "sent to people as event 901")
    signal = rig.relay.signals[0]
    assert signal["meta"]["alert_name"] == "Dead letters on the way to people"
    assert (signal["meta"]["importance"], signal["analysis"]["event_type"]) == ("critical", "wake")
    assert signal["meta"]["correlation_id"] == "hr-5", "joined to the chain of the alert it is about"
    assert signal["analysis"]["summary"] == (
        "The chat bridge is refusing cards.\n\n— agent:night-shift, through the operator's door"
    )
    assert signal["identity"] == {"by": "agent:night-shift"}
    assert (await rig.call(token, "wake", {"title": "t", "body": "b"}))["result"]["event_id"] == 902

    quiet = await rig.agent("quiet", grants={"escalate": "off"})
    refused = await rig.call(quiet, "wake", {"title": "t", "body": "b"})
    assert refused["outcome"] == "refused" and len(rig.relay.signals) == 2
    bad_level = await rig.client.post(
        "/v1/ops/wake", json={"arguments": {"title": "t", "body": "b", "level": "loud"}}, headers=_bearer(token)
    )
    assert bad_level.status_code == 400


async def test_a_runaway_agent_is_stopped_at_the_doors_ceiling(rig: Any) -> None:
    token = await rig.agent("runaway", grants={"silence": "enforce"})
    for _ in range(60):
        await rig.store.record(
            actor="agent:runaway",
            kind="agent",
            grant="silence",
            operation="silence",
            target="inbound",
            mode="enforce",
            outcome="acted",
            reason="x",
            at=time.time(),
        )
    stopped = await rig.call(token, "silence", {"source": "inbound", "reason": "again"})
    assert (stopped["outcome"], stopped["applied"]) == ("refused", False)
    assert "60 writes a minute is the ceiling for one agent" in stopped["told"]
    assert rig.relay.silences == []
    # The ceiling is on the record — once. A loop is not handed a way to fill
    # the record it was stopped by.
    for _ in range(5):
        again = await rig.call(token, "silence", {"source": "inbound", "reason": "again"})
        assert again["outcome"] == "refused" and "ceiling" in again["told"]
    limited = [row for row in await rig.store.actions("agent:runaway") if (row.get("detail") or {}).get("rate")]
    assert len(limited) == 1 and limited[0]["outcome"] == "refused"

    other = await rig.agent("other", grants={"silence": "enforce"})
    assert (await rig.call(other, "silence", {"source": "inbound", "reason": "fine"}))["outcome"] == "acted"
    # And a person is not rate-limited: the ceiling is for agents.
    assert (await rig.call("leash-key", "silence", {"source": "inbound", "reason": "mine"}))["outcome"] == "acted"


async def test_a_dry_run_lowers_a_rung_and_never_raises_one(rig: Any) -> None:
    off = await rig.agent("off", grants={"silence": "off"})
    shadow = await rig.agent("shadow", grants={"silence": "shadow"})
    enforce = await rig.agent("enforce", grants={"silence": "enforce"})
    args = {"source": "inbound", "reason": "x"}
    assert (await rig.call(off, "silence", args, dry_run=True))["mode"] == "off"
    assert (await rig.call(shadow, "silence", args, dry_run=False))["mode"] == "shadow"
    assert (await rig.call(enforce, "silence", args, dry_run=True))["mode"] == "shadow"
    assert rig.relay.silences == []
    assert (await rig.call(enforce, "silence", args))["mode"] == "enforce" and len(rig.relay.silences) == 1
    for raising in ({"mode": "enforce"}, {"dry_run": "false", "mode": "shadow", **args}):
        answer = await rig.client.post("/v1/ops/silence", json={"arguments": raising}, headers=_bearer(shadow))
        assert answer.status_code == 400 and "takes no argument" in answer.text


async def test_a_callers_mistakes_are_theirs(rig: Any) -> None:
    token = await rig.agent("night-shift")
    assert (await rig.client.post("/v1/ops/nope", json={"arguments": {}}, headers=_bearer(token))).status_code == 404
    assert (await rig.client.get("/v1/ops/approve", headers=_bearer(token))).status_code == 405
    assert (await rig.client.post("/v1/ops/approve", content=b"{not json", headers=_bearer(token))).status_code == 400
    assert (await rig.client.post("/v1/ops/approve", content=b"[]", headers=_bearer(token))).status_code == 400
    for op, args in (
        ("approve", {"node": "probe", "proposal": "x"}),
        ("silence", {"reason": "x"}),
        ("silence", {"source": "inbound", "reason": "x", "minutes": 0}),
        ("label", {"judgement_id": 1, "importance": "loud", "reason": "x"}),
        ("list_work", {"wait": "soon"}),
    ):
        answer = await rig.client.post(f"/v1/ops/{op}", json={"arguments": args}, headers=_bearer(token))
        assert answer.status_code == 400, (op, answer.text)
    assert rig.node.writes == []
    # The bare arguments work as well as the wrapped ones.
    bare = await rig.client.post("/v1/ops/whoami", json={}, headers=_bearer(token))
    assert bare.status_code == 200 and bare.json()["result"]["actor"] == "agent:night-shift"
    got = await rig.client.get("/v1/ops/whoami", headers=_bearer(token))
    assert got.status_code == 200
    listed = await rig.client.get("/v1/ops/list_work?kinds=proposal_waiting&wait=0", headers=_bearer(token))
    assert listed.status_code == 200 and listed.json()["result"]["items"] == []


async def test_a_write_door_a_service_has_switched_off_is_said_before_anything_is_tried(tmp_path: Any) -> None:
    """The pipe with no admin key and the judge with no token have no admin
    surface, by their own design. A shadow answer of "would have silenced it"
    would be a promise the enforce rung cannot keep — so the read side says so
    first, and names the knob, at every rung."""
    import httpx

    from hookstack.app import create_app
    from hookstack.stack import Stack
    from hookstack.store import Store
    from tests.standins import Family

    family = Family()
    for which, op, args, knob in (
        ("relay", "silence", {"source": "inbound", "reason": "flapping"}, "HOOKRELAY_ADMIN_TOKEN"),
        ("relay", "unsilence", {"silence_id": 1, "reason": "over"}, "HOOKRELAY_ADMIN_TOKEN"),
        ("relay", "retry_delivery", {"delivery_id": 100, "reason": "again"}, "HOOKRELAY_ADMIN_TOKEN"),
        (
            "judge",
            "label",
            {"judgement_id": 1, "importance": "low", "reason": "platform was right"},
            "HOOKJUDGE_READ_TOKEN",
        ),
        (
            "judge",
            "rule_judgement",
            {"judgement_id": 1, "ruling": "useful", "reason": "it mattered"},
            "HOOKJUDGE_READ_TOKEN",
        ),
    ):
        # The door holds every service's credential but the one that matters here.
        held = {"relay_admin_token": "pipe-admin", "judge_read_token": "judge-read"}
        held[{"relay": "relay_admin_token", "judge": "judge_read_token"}[which]] = ""
        settings = Settings(db_path=str(tmp_path / f"{which}-{op}.db"), admin_token=LEASH, **held)
        family = Family()
        app = create_app(settings, store=Store(settings.db_path), stack=Stack(settings, transport=family.transport()))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://door") as client,
        ):
            made = await client.post(
                "/v1/agents", json={"name": "night-shift", "grants": EVERYTHING}, headers={"X-Admin-Token": LEASH}
            )
            token = made.json()["token"]
            for dry_run in (True, False):
                answer = await client.post(
                    f"/v1/ops/{op}",
                    json={"arguments": args, "dry_run": dry_run},
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert answer.status_code == 200, answer.text
                body = answer.json()
                assert (body["outcome"], body["applied"]) == ("refused", False), (op, dry_run, body)
                assert "switched off" in body["told"] and knob in body["told"], (op, body["told"])
            assert family.relay.silences == [] and family.judge.writes == [], op
