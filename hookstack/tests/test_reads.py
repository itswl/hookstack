"""Looking: the queue, the brief, the handover, a service's board, the record.

An agent that cannot see the queue cannot work it, so reads need no grant.
What these hold is that what an agent SEES is true and joined: every kind of
waiting from three services in one list, each item saying what would settle it
for THIS caller; one call that gathers what a board does not join; and — the
part people care about — that a person's numbers stay a person's while an
agent's are shown beside them.
"""

from __future__ import annotations

import json
import time
from typing import Any

from tests.conftest import LEASH
from tests.standins import NOW, Family, press


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class Parked:
    """One of every kind of waiting, as three services would hold it."""

    def __init__(self, rig: Any) -> None:
        node = rig.node
        self.proposal = node.park_proposal("probe:inbound:12")
        node.park_run("probe:inbound:13", title="cpu 97%")
        self.suggestion = node.park_suggestion("probe:inbound:13")
        node.park_run("probe:inbound:14", title="io wait", status="failed")
        self.alert = rig.relay.event(source="inbound", title="disk 94%")
        self.disagreement = rig.judge.verdict(title="gateway 5xx", correlation=f"hr-{self.alert}")
        rig.relay.chain(
            str(self.alert),
            [
                {"id": self.alert, "at": NOW - 7200, "door": "inbound", "title": "disk 94%", "outcome": "routed"},
                {
                    "id": self.alert + 1,
                    "at": NOW - 7100,
                    "door": "probe-notify",
                    "title": "disk 94% · investigation",
                    "outcome": "routed",
                    "session": "probe:inbound:12",
                    "asked": ["Approve: df -h", "Ask why"],
                },
            ],
            "probe:inbound:12",
        )
        self.dead = rig.relay.dead_letter(self.alert)
        self.blocked = rig.relay.event(source="watch", title="log cleanup")
        rig.relay.chain(
            str(self.blocked),
            [
                {"id": self.blocked, "at": NOW - 5000, "door": "watch", "title": "log cleanup", "outcome": "routed"},
                {
                    "id": self.blocked + 1,
                    "at": NOW - 4900,
                    "door": "plan-notify",
                    "title": "the plan",
                    "outcome": "routed",
                    "session": f"probe:watch:{self.blocked}",
                    "asked": ["Hand off"],
                },
                {
                    "id": self.blocked + 2,
                    "at": NOW - 4000,
                    "door": "card-action",
                    "title": "card action: handoff",
                    "outcome": "routed",
                },
                {
                    "id": self.blocked + 3,
                    "at": NOW - 3900,
                    "door": "plan-approved",
                    "title": "plan handed off",
                    "outcome": "routed",
                    "session": f"probe:watch:{self.blocked}",
                    "by_work": True,
                },
                {
                    "id": self.blocked + 4,
                    "at": NOW - 3000,
                    "door": "work-notify",
                    "title": "plan handed off · investigation",
                    "outcome": "routed",
                    "session": f"probe:plan-approved:{self.blocked + 3}",
                    "fields": {"changed_files": "0", "blocked": "2", "probe_status": "completed"},
                },
            ],
        )

    def keys(self, rig: Any) -> dict[str, str]:
        return {item["kind"]: item["key"] for item in rig.queue}


async def _queue(rig: Any, token: str, **args: Any) -> dict[str, Any]:
    return dict(await rig.read(token, "list_work", args))


async def test_the_queue_is_every_kind_of_waiting_from_three_services_in_one_list(rig: Any) -> None:
    token = await rig.agent("night-shift")
    parked = Parked(rig)
    queue = await _queue(rig, token)

    assert {item["kind"] for item in queue["items"]} == {
        "proposal_waiting",
        "run_unruled",
        "suggestion_open",
        "run_failed",
        "disagreement",
        "card_waiting",
        "work_blocked",
        "delivery_dead",
    }
    by_kind = {item["kind"]: item for item in queue["items"]}
    assert by_kind["proposal_waiting"]["where"] == "probe" and by_kind["disagreement"]["where"] == "judge"
    assert by_kind["card_waiting"]["where"] == "relay"
    assert queue["counts"]["run_unruled"] == 2 and queue["problems"] == []
    assert queue["items"] == sorted(queue["items"], key=lambda item: item["since"]), "oldest first"

    proposal = by_kind["proposal_waiting"]
    assert proposal["key"] == f"proposal_waiting:probe:{parked.proposal}"
    assert proposal["why"] == "a procedure is parked, waiting to be approved or refused"
    assert proposal["refs"] == {"proposal": parked.proposal, "session": "probe:inbound:12", "trace": "probe:inbound:12"}
    assert proposal["can"] == {"approve": "enforce", "reject": "enforce", "hand_over": "enforce"}
    assert 0 <= proposal["age_s"] < 3600 and proposal["asked"] == ["df -h"]

    card = by_kind["card_waiting"]
    assert card["asked"] == ["Approve: df -h", "Ask why"] and card["refs"] == {"trace": f"hr-{parked.alert}"}
    assert card["can"] == {"hand_over": "enforce"}, "a card is answered through its brief, or handed over"
    assert by_kind["work_blocked"]["refs"] == {"trace": f"hr-{parked.blocked}"}
    assert by_kind["delivery_dead"]["refs"]["delivery"] == parked.dead
    assert "503" in by_kind["delivery_dead"]["asked"][0]
    assert by_kind["suggestion_open"]["can"] == {"hand_over": "enforce"}, "an operator may not touch memory"
    assert by_kind["run_failed"]["can"] == {"retry_run": "enforce", "follow_up": "enforce", "hand_over": "enforce"}
    assert by_kind["run_unruled"]["cost_usd"] == 0.42


async def test_what_would_settle_an_item_is_said_for_the_caller_at_their_rungs(rig: Any) -> None:
    Parked(rig)
    can = {}
    for name, role, shadow in (
        ("operator", "operator", False),
        ("reviewer", "reviewer", False),
        ("watcher", "observer", True),
    ):
        token = await rig.agent(name, role=role, shadow=shadow)
        can[name] = {item["kind"]: item["can"] for item in (await _queue(rig, token))["items"]}
    assert can["operator"]["suggestion_open"] == {"hand_over": "enforce"}
    assert can["reviewer"]["suggestion_open"] == {"remember": "enforce", "forget": "enforce"}
    assert can["reviewer"]["proposal_waiting"] == {}, "nothing a reviewer may do about a parked procedure"
    assert can["watcher"]["proposal_waiting"] == {"hand_over": "shadow"}, "a shadow agent may try, and does nothing"
    person = {item["kind"]: item["can"] for item in (await _queue(rig, LEASH))["items"]}
    assert person["suggestion_open"] == {"remember": "enforce", "forget": "enforce", "hand_over": "enforce"}
    assert person["proposal_waiting"]["approve"] == "enforce"


async def test_the_queue_can_be_narrowed_and_made_to_wait(rig: Any) -> None:
    token = await rig.agent("night-shift")
    parked = Parked(rig)
    only = await _queue(rig, token, kinds="proposal_waiting, run_unruled")
    assert {item["kind"] for item in only["items"]} == {"proposal_waiting", "run_unruled"}
    assert only["timed_out"] is False

    late = await _queue(rig, token, after=time.time() - 10)
    assert late["items"] == [] and late["counts"]["proposal_waiting"] == 1, "counts describe the whole queue"

    held = await _queue(rig, token, after=time.time() - 10, wait=0.15)
    assert held["items"] == [] and held["timed_out"] is True, "nothing came, and it said so"
    at_once = await _queue(rig, token, after=time.time() - 10**6, wait=30)
    assert [item["key"] for item in at_once["items"]] and at_once["timed_out"] is False, "full queue: no waiting"

    # An empty queue that fills while the call holds: the call returns with it.
    for session in list(rig.node.runs):
        rig.node.runs[session]["status"] = "done_ok"  # nothing a board counts as open
    for row in rig.node.proposals.values():
        row["status"] = "rejected"
    for row in rig.node.suggestions.values():
        row["status"] = "accepted"
    rig.judge.rows[parked.disagreement]["label_importance"] = "high"
    rig.relay.chains.clear()
    rig.relay.events[parked.alert]["deliveries"].clear()
    assert (await _queue(rig, token))["items"] == []

    async def fill() -> None:
        await asyncio.sleep(0.06)
        rig.node.park_proposal("probe:inbound:99")

    import asyncio

    waited_for, _ = await asyncio.gather(_queue(rig, token, wait=5), fill())
    fresh = next(k for k, row in rig.node.proposals.items() if row["session_key"] == "probe:inbound:99")
    assert [item["key"] for item in waited_for["items"]] == [
        "run_unruled:probe:probe:inbound:99",
        f"proposal_waiting:probe:{fresh}",
    ], "oldest first, as the queue always is"
    assert waited_for["timed_out"] is False


async def test_unruled_reports_are_capped_and_the_rest_are_counted(rig: Any) -> None:
    token = await rig.agent("night-shift")
    for n in range(9):
        run = rig.node.park_run(f"probe:inbound:{n}", title=f"report {n}")
        run["finished_at"] = NOW - 1000 + n
    queue = await _queue(rig, token, kinds="run_unruled")
    assert len(queue["items"]) == 5 and queue["counts"]["run_unruled"] == 9
    assert {item["title"] for item in queue["items"]} == {f"report {n}" for n in range(4, 9)}, "the freshest five"


async def test_a_service_that_cannot_be_read_is_a_problem_not_a_quiet_absence(rig: Any, tmp_path: Any) -> None:
    """A queue that quietly leaves out a node nobody can reach looks exactly like
    a node with nothing waiting — the worse lie, because it reads as a quiet day."""
    from dataclasses import replace

    from hookstack.stack import Stack
    from hookstack.work import derive

    family = Family()
    settings = replace(
        rig.settings,
        db_path=str(tmp_path / "far.db"),
        nodes={"probe": "http://probe", "far": "http://nowhere"},
        node_tokens={"probe": family.node.token, "far": ""},
        relay_read_token=family.relay.read,
        relay_admin_token=family.relay.admin,
        judge_read_token=family.judge.token,
    )
    stack = Stack(settings, transport=family.transport())
    try:
        queue = await derive(stack, settings)
        assert [problem["service"] for problem in queue["problems"]] == ["far"]
        assert queue["problems"][0]["status"] == 0 and "unreachable" in queue["problems"][0]["detail"]
    finally:
        await stack.aclose()

    Parked(rig)
    token = await rig.agent("night-shift")
    listed = await _queue(rig, token)
    assert {item["where"] for item in listed["items"]} >= {"probe", "judge", "relay"}
    assert listed["problems"] == []


async def test_a_deployment_with_no_judge_is_not_a_judge_nobody_can_reach(rig: Any, tmp_path: Any) -> None:
    """A deployment may route with no brain behind the pipe — a watcher, a
    planner, a work node. A door told of no judge reads none: before this the
    default address was asked on every call and every queue opened with a
    standing "judge unreachable", which a reader learns to scroll past — and
    then scrolls past the day a node really is down."""
    from dataclasses import replace

    import httpx

    from hookstack.app import create_app
    from hookstack.stack import Stack
    from hookstack.store import Store

    family = Family()
    del family.hosts["judge"]  # nothing answers there: one read of it would be a problem in the answer
    alert = family.relay.event(source="inbound", title="disk 94%")
    family.relay.chain(
        str(alert),
        [
            {"id": alert, "at": NOW - 7200, "door": "inbound", "title": "disk 94%", "outcome": "routed"},
            {
                "id": alert + 1,
                "at": NOW - 7100,
                "door": "probe-notify",
                "title": "disk 94% · investigation",
                "outcome": "routed",
                "asked": ["Ask why"],
            },
        ],
    )
    settings = replace(
        rig.settings,
        db_path=str(tmp_path / "no-judge.db"),
        judge_url="",
        judge_read_token="",
        relay_read_token=family.relay.read,
        relay_admin_token=family.relay.admin,
        node_tokens={"probe": family.node.token},
    )
    stack = Stack(settings, transport=family.transport())
    assert stack.services() == ["relay", "probe"] and not stack.knows("judge")
    app = create_app(settings, store=Store(settings.db_path), stack=stack)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://door") as client,
    ):
        made = await client.post(
            "/v1/agents", json={"name": "night-shift", "grants": {"rule": "enforce"}}, headers={"X-Admin-Token": LEASH}
        )
        bearer = _bearer(made.json()["token"])

        async def op(name: str, **arguments: Any) -> httpx.Response:
            return await client.post(f"/v1/ops/{name}", json={"arguments": arguments}, headers=bearer)

        queue = (await op("list_work")).json()["result"]
        assert queue["problems"] == [], "no judge is not a problem: there is nothing there to reach"
        assert [item["kind"] for item in queue["items"]] == ["card_waiting"] and queue["counts"]["disagreement"] == 0
        brief = (await op("get_brief", key=f"card_waiting:relay:{alert}")).json()["result"]
        assert brief["problems"] == [] and "judgement" not in brief
        assert brief["can"] == {"hand_over": "enforce"}, "nothing is offered about a verdict nobody gave"
        assert (await op("whoami")).json()["result"]["services"]["judge"] == ""
        # Its two operations say why, at either rung, and its board is nobody's.
        for name, arguments in (
            ("label", {"judgement_id": 1, "importance": "low", "reason": "the platform was right"}),
            ("rule_judgement", {"judgement_id": 1, "ruling": "useless", "reason": "noise"}),
        ):
            told = (await op(name, **arguments)).json()
            assert (told["outcome"], told["applied"]) == ("refused", False), told
            assert "has no judge" in told["told"] and "HOOKSTACK_JUDGE_URL" in told["told"]
        for name, arguments in (
            ("get_status", {"service": "judge"}),
            ("read", {"service": "judge", "path": "/status"}),
        ):
            assert (await op(name, **arguments)).status_code == 400, name


async def test_an_item_may_be_taken_and_who_holds_it_is_said(rig: Any) -> None:
    mine, yours = await rig.agent("mine"), await rig.agent("yours")
    parked = Parked(rig)
    key = f"proposal_waiting:probe:{parked.proposal}"

    taken = await rig.call(mine, "take_work", {"key": key, "minutes": 5})
    assert taken["outcome"] == "acted" and taken["result"]["taken"] is True
    item = next(row for row in (await _queue(rig, yours))["items"] if row["key"] == key)
    assert item["taken"]["by"] == "agent:mine" and item["taken"]["until"] > time.time()

    assert (await rig.call(yours, "take_work", {"key": key}))["result"] == {
        "key": key,
        "taken": False,
        "held_by": "agent:mine",
        "until": item["taken"]["until"],  # when it becomes free again, not this caller's own offer
    }
    assert (await rig.call(mine, "take_work", {"key": key}))["result"]["taken"] is True, "the holder may take it again"
    assert (await rig.call(yours, "release_work", {"key": key}))["result"]["released"] is False, "not yours to release"
    assert (await rig.call(mine, "release_work", {"key": key, "note": "over to you"}))["result"]["released"] is True
    assert "taken" not in next(row for row in (await _queue(rig, yours))["items"] if row["key"] == key)

    # A claim runs out: nothing is lost if an agent forgets it.
    await rig.store.take(key, "agent:mine", at=time.time() - 3600, until=time.time() - 60)
    assert (await rig.call(yours, "take_work", {"key": key}))["result"]["taken"] is True
    for bad in ("nonsense", "proposal_waiting:probe", "unknown:probe:1", "proposal_waiting::x"):
        answer = await rig.client.post("/v1/ops/take_work", json={"arguments": {"key": bad}}, headers=_bearer(yours))
        assert answer.status_code == 400 and "not an item key" in answer.text, bad


async def test_the_brief_gathers_what_no_board_joins(rig: Any) -> None:
    token = await rig.agent("night-shift")
    parked = Parked(rig)

    brief = await rig.read(token, "get_brief", {"key": f"proposal_waiting:probe:{parked.proposal}"})
    assert brief["kind"] == "proposal_waiting" and brief["where"] == "probe"
    assert brief["proposal"]["hash"] == rig.node.proposals[parked.proposal]["hash"]
    assert brief["proposal"]["refusal"] == "" and brief["run"]["text"] == "report of probe:inbound:12"
    assert brief["run"]["meta"]["title"] == "disk 94%"
    assert brief["budget"]["worth"].startswith("2 investigations")
    assert brief["trace"]["origin"]["id"] == parked.alert, "the chain, from the session key"
    assert brief["can"]["approve"] == "enforce" and brief["problems"] == []

    failed = await rig.read(token, "get_brief", {"key": "run_failed:probe:probe:inbound:14"})
    assert failed["run"]["status"] == "failed" and failed["can"]["retry_run"] == "enforce"
    line = await rig.read(token, "get_brief", {"key": f"suggestion_open:probe:{parked.suggestion}"})
    assert line["suggestion"]["line"].startswith("db-1") and "remember" not in line["can"]

    judged = await rig.read(token, "get_brief", {"key": f"disagreement:judge:{parked.disagreement}"})
    assert judged["judgement"]["title"] == "gateway 5xx"
    assert judged["trace"]["origin"]["id"] == parked.alert, "the verdict quotes the alert's own handle"
    assert judged["can"] == {"label": "enforce", "rule_judgement": "enforce", "hand_over": "enforce"}


async def test_the_brief_of_a_waiting_card_finds_the_verdict_the_investigation_and_the_procedure(
    rig: Any,
) -> None:
    """A card carries `hr-<n>` and nothing else. The brief walks it: the chain,
    the verdict about that alert, the node whose investigation is in the chain,
    and the procedure that investigation parked — so an agent reading a card can
    act on what is BEHIND it instead of handing it over for want of a handle."""
    token = await rig.agent("night-shift")
    parked = Parked(rig)
    brief = await rig.read(token, "get_brief", {"key": f"card_waiting:relay:{parked.alert}"})

    assert brief["trace"]["origin"]["id"] == parked.alert
    assert brief["judgement"]["id"] == parked.disagreement
    assert list(brief["runs"]) == ["probe"] and brief["runs"]["probe"]["session_key"] == "probe:inbound:12"
    assert brief["proposal"]["id"] == parked.proposal
    assert brief["can"] == {
        "hand_over": "enforce",
        "rule_judgement": "enforce",
        "label": "enforce",
        "rule_run": "enforce",
        "approve": "enforce",
        "reject": "enforce",
        "follow_up": "enforce",
    }
    # And the same brief, opened from the other end: the dead letter of that alert.
    dead = await rig.read(token, "get_brief", {"key": f"delivery_dead:relay:{parked.dead}"})
    assert dead["trace"]["origin"]["id"] == parked.alert


async def test_a_settled_or_unknown_item_says_so_instead_of_answering_with_a_guess(rig: Any) -> None:
    token = await rig.agent("night-shift")
    parked = Parked(rig)
    rig.node.proposals[parked.proposal]["status"] = "executed"
    gone = await rig.client.post(
        "/v1/ops/get_brief",
        json={"arguments": {"key": f"proposal_waiting:probe:{parked.proposal}"}},
        headers=_bearer(token),
    )
    assert gone.status_code == 400 and "no parked proposal" in gone.text
    for key in ("proposal_waiting:probe:ffff", "card_waiting:relay:424242", "disagreement:judge:99"):
        answer = await rig.client.post("/v1/ops/get_brief", json={"arguments": {"key": key}}, headers=_bearer(token))
        assert answer.status_code == 400, key
    unknown = await rig.client.post("/v1/ops/get_brief", json={"arguments": {"key": "nope"}}, headers=_bearer(token))
    assert unknown.status_code == 400 and "not an item key" in unknown.text
    trace = await rig.client.post("/v1/ops/get_trace", json={"arguments": {"ref": "hr-424242"}}, headers=_bearer(token))
    assert trace.status_code == 404 and trace.json()["detail"] == "no such event", (
        "the pipe's own words, its own status"
    )


async def test_the_handover_keeps_peoples_numbers_peoples_and_shows_an_agents_beside_them(rig: Any) -> None:
    token = await rig.agent("night-shift")
    parked = Parked(rig)
    press(rig.relay, "useful", "ou_dana")
    rig.node.park_run("probe:inbound:20", title="mem")
    await rig.call(
        token, "rule_run", {"node": "probe", "session": "probe:inbound:20", "ruling": "useful", "why": "named it"}
    )
    await rig.call(token, "hand_over", {"key": f"card_waiting:relay:{parked.alert}", "reason": "the step touches prod"})

    review = await rig.read(token, "shift_review", {"hours": 24})
    assert review["people"] == {"cards": 3, "presses": 1, "by_kind": {"useful": 1}}
    assert review["agents"]["presses"] == 1 and review["agents"]["by_agent"] == {"night-shift": 1}
    assert review["agents"]["through_the_door"] == {"agent:night-shift": 2}
    assert review["agents"]["by_outcome"] == {"acted": 2}
    assert [row["key"] for row in review["hand_overs"]] == [f"card_waiting:relay:{parked.alert}"]
    assert review["hand_overs"][0]["reason"] == "the step touches prod"
    assert review["hand_overs"][0]["event_id"] == 901
    assert {row["operation"] for row in review["actions"]} == {"rule_run", "hand_over"}
    assert f"card_waiting:relay:{parked.alert}" in {row["key"] for row in review["waiting"]}
    assert review["figures"]["chains"] == 2 and review["problems"] == []

    # The brief counts the whole team; one agent's rows are its own alone.
    other = await rig.agent("other")
    await rig.call(other, "silence", {"source": "inbound", "reason": "theirs"})
    review = await rig.read(token, "shift_review", {"hours": 24})
    assert review["agents"]["through_the_door"] == {"agent:night-shift": 2, "agent:other": 1}
    assert {row["actor"] for row in review["actions"]} == {"agent:night-shift"}, "another agent's rows leaked"
    assert "theirs" not in json.dumps(review["actions"])
    every = await rig.read(LEASH, "shift_review", {"hours": 24})
    assert {row["actor"] for row in every["actions"]} == {"agent:night-shift", "agent:other"}


async def test_a_services_board_is_read_whole_and_an_unknown_name_is_a_callers_mistake(rig: Any) -> None:
    token = await rig.agent("night-shift")
    parked = Parked(rig)
    relay = await rig.read(token, "get_status", {"service": "relay"})
    assert relay["status"]["queue"] == {"queued": 0, "sent": 12, "dead": 1}
    assert relay["attention"]["cards"] == [NOW - 60] * 3 and relay["figures"]["dead"] == 1
    assert relay["queue"]["delivery_dead"] == 1
    judge = await rig.read(token, "get_status", {"service": "judge"})
    assert [row["id"] for row in judge["disagreements"]["queue"]] == [parked.disagreement]
    node = await rig.read(token, "get_status", {"service": "probe", "hours": 6})
    assert node["work"]["items"] and node["budget"]["ruled_by_agents"] == 0 and node["automation"] == []
    for bad in ("nowhere", "Probe"):
        answer = await rig.client.post(
            "/v1/ops/get_status", json={"arguments": {"service": bad}}, headers=_bearer(token)
        )
        assert answer.status_code == 400 and "unknown service" in answer.text, bad
    nameless = await rig.client.post("/v1/ops/get_status", json={"arguments": {}}, headers=_bearer(token))
    assert nameless.status_code == 400 and "needs service" in nameless.text


async def test_read_reaches_a_closed_list_with_the_services_own_credential(rig: Any) -> None:
    token = await rig.agent("night-shift")
    Parked(rig)
    got = await rig.read(token, "read", {"service": "probe", "path": "/v1/memory/suggestions"})
    assert got["data"]["open"][0]["line"].startswith("db-1") and (got["service"], got["path"]) == (
        "probe",
        "/v1/memory/suggestions",
    )
    waited = await rig.read(token, "read", {"service": "relay", "path": "status", "query": "limit=1"})
    assert waited["data"]["queue"]["dead"] == 1
    for service, path in (
        ("probe", "/v1/remediations/abc/approve"),
        ("probe", "/hooks/action"),
        ("probe", "/v1/skills/x/history/1700000000/restore"),
        ("relay", "/actions"),
        ("relay", "/silences"),
        ("judge", "/judgements/1/label"),
        ("relay", "/status/../../config"),
        ("relay", "//evil.example/status"),
    ):
        answer = await rig.client.post(
            "/v1/ops/read", json={"arguments": {"service": service, "path": path}}, headers=_bearer(token)
        )
        assert answer.status_code == 400 and "read paths" in answer.text, (service, path)
    missing = await rig.client.post(
        "/v1/ops/read", json={"arguments": {"service": "relay", "path": "/trace/hr-777"}}, headers=_bearer(token)
    )
    assert missing.status_code == 404


async def test_the_record_is_yours_unless_you_hold_the_leash(rig: Any) -> None:
    mine, other = await rig.agent("mine"), await rig.agent("other")
    await rig.call(mine, "silence", {"source": "inbound", "reason": "flapping"})
    await rig.call(other, "silence", {"source": "inbound", "reason": "also flapping"})
    await rig.call(mine, "approve", {"node": "probe", "proposal": "ffff", "reason": "x"})

    rows = (await rig.read(mine, "list_actions"))["rows"]
    assert [(row["operation"], row["outcome"]) for row in rows] == [
        ("approve", "moot"),
        ("silence", "acted"),
    ]
    assert (await rig.read(mine, "list_actions"))["tally"] == {"approve moot": 1, "silence acted": 1}
    assert len((await rig.read(other, "list_actions"))["rows"]) == 1
    everything = (await rig.read(LEASH, "list_actions"))["rows"]
    assert {row["actor"] for row in everything} == {"agent:mine", "agent:other"}
    assert len((await rig.read(LEASH, "list_actions", {"agent": "mine"}))["rows"]) == 2
    since = time.time() + 3600
    assert (await rig.read(LEASH, "list_actions", {"since": since}))["rows"] == []
    asking = await rig.client.post(
        "/v1/ops/list_actions", json={"arguments": {"agent": "other"}}, headers=_bearer(mine)
    )
    assert asking.status_code == 400 and "leash key" in asking.text
    assert len((await rig.read(LEASH, "list_actions", {"limit": 1}))["rows"]) == 1


async def test_whoami_tells_an_agent_where_it_stands_and_what_it_may_read(rig: Any) -> None:
    token = await rig.agent("night-shift", role="responder")
    who = await rig.read(token, "whoami")
    assert (who["kind"], who["actor"], who["name"], who["role"], who["made_shadow"]) == (
        "agent",
        "agent:night-shift",
        "night-shift",
        "responder",
        False,
    )
    assert who["grants"]["approve"] == "off" and who["grants"]["investigate"] == "enforce"
    assert "approve" not in who["operations"] and "follow_up" in who["operations"]
    assert who["reads"] == [
        "whoami",
        "list_work",
        "get_brief",
        "get_trace",
        "shift_review",
        "get_status",
        "list_actions",
        "read",
    ]
    assert who["services"] == {"relay": "http://relay", "judge": "http://judge", "nodes": {"probe": "http://probe"}}
    assert who["read_paths"]["node"][0] == "/v1/work" and who["ceiling_per_minute"] == 60 and who["can_signal"] is True
    person = await rig.read(LEASH, "whoami")
    assert (
        person["kind"] == "person"
        and person["holds"] == ["leash"]
        and set(person["operations"].values()) == {"enforce"}
    )
