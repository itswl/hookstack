"""external: a turn offered to an investigator outside this node — judged on what it can promise.

The other adapters drive a model here, on a network with no route out, and the
Runtime Contract asks five things of them. This one drives nothing: the turn
waits for an agent that takes it through the operator's door and reports back.
Two of the five it cannot meet in the sense the contract meant — nobody here
sees a tool call — so it is held to the honest version of each: every result
says `unaudited`, the audit records who took the turn and who answered, the
cost is None and never zero, and the service reads an unaudited report as
words for a person. No line of it acts.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from hookprobe import remediation, suggestions
from hookprobe.app import _summary, create_app
from hookprobe.engine_external import ExternalEngine, TakenError, session_id_for
from hookprobe.runs import COMPLETED, RunStore
from hookprobe.runtimes import build_engine
from hookprobe.service import RunService
from tests.helpers import FakeEngine, make_settings

KEY = "probe:inbound:7"
BRIEF = "Title: disk 94% on db-1\n\nInvestigate, read-only, and report."
# Every line in this report that would ACT if a model inside the node had
# written it: a memory line, a ruling on a condition, a ruling on another run,
# and a procedure to park.
LOADED = """Root cause: /data and / are one filesystem on db-1.

MEMORY-SUGGESTION: db-1 has no separate data volume
AI-RULING: {"title": "disk 94% on db-1", "verdict": "not_worth_it", "why": "always resolves"}
RUN-RULING: {"sessionKey": "probe:inbound:6", "ruling": "useless", "why": "nothing found"}

```remediation
[{"action": "clean", "command": "rm -rf /data/cache", "risk": "low"}]
```
"""


def _engine(tmp_path: Path, **how: Any) -> ExternalEngine:
    return ExternalEngine(make_settings(tmp_path, runtime="external"), **how)


async def _offered(engine: ExternalEngine, key: str = KEY) -> None:
    for _ in range(200):
        if any(row["session"] == key for row in engine.offers()):
            return
        await asyncio.sleep(0.005)
    raise AssertionError("the turn was never offered")


def test_the_registry_builds_it_and_it_says_what_it_is(tmp_path: Path) -> None:
    engine = build_engine(make_settings(tmp_path, runtime="external"))
    assert isinstance(engine, ExternalEngine)
    inputs = engine.describe_inputs(resume="external-abc")
    assert (inputs["runtime"], inputs["unaudited"], inputs["model"], inputs["resumed"]) == ("external", True, "", True)
    assert inputs["offer_seconds"] == 300.0, "the offer's own clock is a setting, and five minutes unless said"


def test_a_node_on_this_runtime_names_no_model_it_does_not_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """Left at the defaults, every card from such a node said `claude-opus-5`
    at `api.anthropic.com` about a report written somewhere else."""
    from hookprobe.settings import Settings

    monkeypatch.delenv("HOOKPROBE_MODEL", raising=False)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://gateway.example/v1")
    monkeypatch.setenv("HOOKPROBE_RUNTIME", "external")
    monkeypatch.setenv("HOOKPROBE_EXTERNAL_OFFER_SECONDS", "45")
    outside = Settings.load()
    assert (outside.runtime, outside.model, outside.model_endpoint) == ("external", "external", "")
    assert outside.external_offer_seconds == 45
    monkeypatch.setenv("HOOKPROBE_RUNTIME", "claude")
    inside = Settings.load()
    assert (inside.model, inside.model_endpoint) == ("claude-opus-5", "gateway.example")
    assert inside.external_offer_seconds == 45


def test_a_turn_is_offered_taken_and_answered_and_nothing_is_priced(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    events: list[dict[str, Any]] = []

    async def scenario() -> Any:
        turn = asyncio.ensure_future(engine.run(message=BRIEF, session_key=KEY, on_event=events.append))
        await _offered(engine)
        (row,) = engine.offers()
        assert (row["session"], row["taken_by"], row["taken_at"]) == (KEY, "", None)
        brief = engine.take(KEY, "agent:night-shift")
        assert brief["brief"] == BRIEF, "the taker is handed exactly what a model here would have been"
        assert engine.take(KEY, "agent:night-shift")["taken_at"] == brief["taken_at"], "asking again took it again"
        assert engine.offers()[0]["taken_by"] == "agent:night-shift"
        with pytest.raises(TakenError):
            engine.take(KEY, "agent:other")
        with pytest.raises(TakenError):
            engine.report(KEY, "agent:other", text="mine")
        engine.report(KEY, "agent:night-shift", text="Root cause: one filesystem.")
        return await turn

    result = asyncio.run(scenario())
    assert (result.text, result.error) == ("Root cause: one filesystem.", None)
    # Obligation five: nobody here counted. None — a zero would say it was free.
    assert result.cost_usd is None and result.usage is None and result.unaudited is True
    # Obligation three and four: the id is derived, and it is the first thing out.
    assert result.session_id == session_id_for(KEY) == session_id_for(KEY)
    assert events[0] == {"type": "session", "id": session_id_for(KEY)}
    assert [e["text"] for e in events[1:]] == [
        "offered to an investigator outside this node",
        "taken by agent:night-shift",
        "Root cause: one filesystem.",
    ]
    assert engine.offers() == [], "an answered turn is still on offer"
    # Obligation two, as far as it goes: who took it and who answered, marked
    # so no reader takes either line for a call this node made.
    lines = [json.loads(line) for line in (tmp_path / "audit").glob("*.jsonl").__next__().read_text().splitlines()]
    assert [(row["tool"], row["detail"], row["external"]) for row in lines] == [
        ("external", "taken by agent:night-shift", True),
        ("external", "reported by agent:night-shift", True),
    ]
    assert all(row["session"] == KEY for row in lines)


def test_an_offer_nobody_takes_fails_the_turn_and_says_so(tmp_path: Path) -> None:
    engine = _engine(tmp_path, offer_seconds=0.05)
    result = asyncio.run(engine.run(message=BRIEF, session_key=KEY))
    assert result.error == "nobody took the investigation in the 0.05s it was on offer" and result.text == ""
    assert result.cost_usd is None and result.unaudited is True and engine.offers() == []
    with pytest.raises(LookupError):
        engine.take(KEY, "agent:late")


def test_a_report_needs_a_taker_and_a_turn_can_be_given_back(tmp_path: Path) -> None:
    engine = _engine(tmp_path)

    async def scenario() -> Any:
        turn = asyncio.ensure_future(engine.run(message=BRIEF, session_key=KEY))
        await _offered(engine)
        with pytest.raises(TakenError):
            engine.report(KEY, "agent:night-shift", text="a report on a turn nobody took")
        with pytest.raises(LookupError):
            engine.take("probe:inbound:999", "agent:night-shift")
        engine.take(KEY, "agent:night-shift")
        engine.report(KEY, "agent:night-shift", failure="it needs a credential I do not hold")
        return await turn

    result = asyncio.run(scenario())
    assert result.text == "" and result.error == ("the investigator gave it back: it needs a credential I do not hold")


def test_a_stop_names_no_turn_so_it_ends_none_and_a_cancelled_one_leaves_the_rest_standing(tmp_path: Path) -> None:
    """`stop()` in the contract means "the turn that is running", and here many
    stand at once. Ending them all because ONE run's clock ran out would take
    every other investigator's turn with it — so this adapter answers False,
    and the service cancels the one run it meant."""
    engine = _engine(tmp_path)

    async def scenario() -> None:
        mine = asyncio.ensure_future(engine.run(message=BRIEF, session_key=KEY))
        theirs = asyncio.ensure_future(engine.run(message=BRIEF, session_key="probe:inbound:8"))
        await _offered(engine)
        await _offered(engine, "probe:inbound:8")
        engine.take("probe:inbound:8", "agent:b")
        engine.take(KEY, "agent:a")
        assert await engine.stop() is False, "an engine-wide stop ended turns it was never asked about"
        assert {row["session"] for row in engine.offers()} == {KEY, "probe:inbound:8"}
        mine.cancel()
        with pytest.raises(asyncio.CancelledError):
            await mine
        assert [row["session"] for row in engine.offers()] == ["probe:inbound:8"], "the other turn went with it"
        engine.report("probe:inbound:8", "agent:b", text="still mine to answer")
        assert (await theirs).text == "still mine to answer"

    asyncio.run(scenario())
    lines = [json.loads(line) for line in next((tmp_path / "audit").glob("*.jsonl")).read_text().splitlines()]
    assert ("external", "ended before a report from agent:a") in [(row["tool"], row["detail"]) for row in lines]


def test_one_runs_clock_fails_that_run_and_no_other(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, runtime="external", max_concurrent=4)
    engine = ExternalEngine(settings)

    async def scenario() -> Any:
        service = RunService(settings, engine, RunStore(tmp_path / "results"))
        service.start({"message": BRIEF, "sessionKey": KEY, "timeoutSeconds": 1}, origin="relay")
        service.start({"message": BRIEF, "sessionKey": "probe:inbound:8"}, origin="relay")
        await _offered(engine)
        await _offered(engine, "probe:inbound:8")
        service.take_offer(KEY, "agent:a")
        service.take_offer("probe:inbound:8", "agent:b")
        short = await _finished(service)
        still = [row["session"] for row in service.offers()]
        service.report_offer("probe:inbound:8", "agent:b", text="Root cause: found.")
        return short, still, await _finished(service, "probe:inbound:8")

    short, still, other = asyncio.run(scenario())
    assert short.status != COMPLETED and "timed out after 1s" in str(short.error), short.error
    assert short.meta["external"]["by"] == "agent:a", "the record no longer says who had it"
    assert still == ["probe:inbound:8"], "the other investigator's turn ended with it"
    assert other.status == COMPLETED and "Root cause: found." in other.text


def _finished(service: RunService, key: str = KEY) -> Any:
    async def wait() -> Any:
        for _ in range(500):
            await asyncio.sleep(0.01)
            run = service.get(key)
            if run is not None and run.finished:
                return run
        raise AssertionError("the run never finished")

    return wait()


def test_through_the_service_an_unaudited_report_is_words_and_nothing_in_it_acts(tmp_path: Path) -> None:
    """The agent outside holds a `report` grant and nothing else. Each marker
    below is a way a report written INSIDE the node acts — and each of those
    acts is an operation the door offers behind a grant of its own."""
    settings = make_settings(tmp_path, runtime="external", memory_auto_apply=True)
    engine = ExternalEngine(settings)

    async def scenario() -> Any:
        service = RunService(settings, engine, RunStore(tmp_path / "results"))
        service.start({"message": BRIEF, "sessionKey": KEY}, origin="relay")
        await _offered(engine)
        (offer,) = service.offers()
        assert offer["session"] == KEY and offer["taken_by"] == ""
        taken = service.take_offer(KEY, "agent:night-shift")
        assert taken["brief"].endswith(BRIEF) or BRIEF in taken["brief"]
        with pytest.raises(TakenError):
            service.report_offer(KEY, "agent:other", text="not mine")
        service.report_offer(
            KEY,
            "agent:night-shift",
            text=LOADED,
            spend={"cost_usd": 0.42, "tokens": 18000, "seconds": True, "note": "cheap", "model": "x"},
        )
        return await _finished(service), service

    run, service = asyncio.run(scenario())
    assert run.status == COMPLETED and run.error is None
    assert run.text.startswith(
        "Reported by agent:night-shift, from outside this node. Nothing it ran was recorded here"
    )
    assert LOADED in run.text, "the report is not what the investigator handed in"
    # Nothing acted. No memory line queued — let alone applied, with the knob on —
    # no ruling filed, no other run ruled, no procedure parked, no runbook made.
    assert suggestions.load(tmp_path) == [] and not (tmp_path / suggestions.QUEUE_FILE).exists()
    assert "memory_suggestions" not in run.meta and "memory_applied" not in run.meta
    assert not (tmp_path / "rulings.jsonl").exists(), "a ruling on a condition was filed from an unaudited report"
    assert "remediation_proposal" not in run.meta
    assert remediation.pending_duplicate(tmp_path, remediation.extract(LOADED)) is None, "a procedure was parked"
    assert remediation.extract(LOADED), "the report carries no procedure, so this proved nothing"
    assert run.distilled == {"skipped": "an unaudited report teaches nothing"}
    # This node's bill is untouched: nobody counted, which is not the same as free.
    assert run.cost_usd is None and service.window_spend() == 0.0
    external = run.meta["external"]
    assert (external["by"], external["unaudited"]) == ("agent:night-shift", True)
    assert external["reported_at"] >= external["taken_at"]
    # What the investigator SAID it spent: numbers only, three of them at most.
    assert external["spend"] == {"cost_usd": 0.42, "tokens": 18000.0}
    assert service.offers() == []
    # The session list says whose word it is, not only the report's first line.
    assert _summary(run)["reported_by"] == "agent:night-shift"


def test_an_offer_that_lapses_fails_the_run_where_a_person_will_see_it(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, runtime="external")
    engine = ExternalEngine(settings, offer_seconds=0.05)

    async def scenario() -> Any:
        service = RunService(settings, engine, RunStore(tmp_path / "results"))
        service.start({"message": BRIEF, "sessionKey": KEY}, origin="relay")
        return await _finished(service)

    run = asyncio.run(scenario())
    assert run.status != COMPLETED and "nobody took the investigation" in str(run.error)
    assert "external" not in run.meta, "nobody took it, and the record says somebody did"
    assert _summary(run)["reported_by"] == ""


def _client(tmp_path: Path, engine: Any, **settings: Any) -> TestClient:
    made = make_settings(tmp_path, token="console-token", **settings)
    return TestClient(create_app(made, RunService(made, engine, RunStore(tmp_path / "results"))))


AUTH = {"Authorization": "Bearer console-token"}


def test_the_doors_take_and_report_and_say_whose_turn_it_is(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, runtime="external")
    with _client(tmp_path, ExternalEngine(settings), runtime="external") as client:
        assert client.get("/v1/offers").status_code == 401, "the offers are behind the console token"
        assert client.get("/v1/offers", headers=AUTH).json() == {"runtime": "external", "offers": []}
        started = client.post("/hooks/agent", json={"message": BRIEF, "sessionKey": KEY}, headers=AUTH)
        assert started.status_code in (200, 202), started.text
        offers: list[dict[str, Any]] = []
        for _ in range(200):
            offers = client.get("/v1/offers", headers=AUTH).json()["offers"]
            if offers:
                break
        assert [row["session"] for row in offers] == [KEY]

        early = client.post(f"/v1/runs/{KEY}/report", json={"by": "agent:a", "text": "x"}, headers=AUTH)
        assert early.status_code == 409 and early.json()["detail"].startswith("nobody has taken that investigation")
        for body, said in (
            ({}, "by is required"),
            ({"by": "  "}, "by is required"),
        ):
            refused = client.post(f"/v1/runs/{KEY}/take", json=body, headers=AUTH)
            assert refused.status_code == 400 and said in refused.json()["detail"]
        taken = client.post(f"/v1/runs/{KEY}/take", json={"by": "agent:a"}, headers=AUTH)
        assert taken.status_code == 200 and BRIEF in taken.json()["brief"] and taken.json()["taken_by"] == "agent:a"
        other = client.post(f"/v1/runs/{KEY}/take", json={"by": "agent:b"}, headers=AUTH)
        assert other.status_code == 409
        assert other.json()["detail"] == "agent:a has taken that investigation: it is theirs to report on"
        stolen = client.post(f"/v1/runs/{KEY}/report", json={"by": "agent:b", "text": "mine"}, headers=AUTH)
        assert stolen.status_code == 409 and "agent:a has taken" in stolen.json()["detail"]
        for body in ({"by": "agent:a"}, {"by": "agent:a", "text": "x", "failure": "y"}, {"text": "x"}):
            assert client.post(f"/v1/runs/{KEY}/report", json=body, headers=AUTH).status_code == 400, body

        reported = client.post(
            f"/v1/runs/{KEY}/report", json={"by": "agent:a", "text": "Root cause: one filesystem."}, headers=AUTH
        )
        assert reported.status_code == 200 and reported.json() == {
            "reported": True,
            "sessionKey": KEY,
            "unaudited": True,
        }
        again = client.post(f"/v1/runs/{KEY}/report", json={"by": "agent:a", "text": "twice"}, headers=AUTH)
        assert again.status_code == 404 and "already answered" in again.json()["detail"]
        run: dict[str, Any] = {}
        for _ in range(300):
            run = client.get(f"/v1/runs/{KEY}", headers=AUTH).json()
            if run.get("finished_at"):
                break
        assert run["status"] == COMPLETED and run["text"].startswith("Reported by agent:a, from outside this node.")
        assert run["meta"]["external"]["unaudited"] is True and run["cost_usd"] is None


def test_a_node_that_runs_its_own_engine_offers_nothing_and_takes_no_report(tmp_path: Path) -> None:
    """The doors exist on every node; on one that drives a model they say so
    and change nothing — a report cannot be handed to an investigation a model
    is running."""
    with _client(tmp_path, FakeEngine()) as client:
        assert client.get("/v1/offers", headers=AUTH).json() == {"runtime": "claude", "offers": []}
        started = client.post("/hooks/agent", json={"message": BRIEF, "sessionKey": KEY}, headers=AUTH)
        assert started.status_code in (200, 202)
        for path, body in (("take", {"by": "agent:a"}), ("report", {"by": "agent:a", "text": "x"})):
            answer = client.post(f"/v1/runs/{KEY}/{path}", json=body, headers=AUTH)
            assert answer.status_code == 404 and "this node runs its own engine" in answer.json()["detail"], answer.text
