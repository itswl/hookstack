"""An agent's judgement is an operator's — and is never read as a person's.

Since 2026-11-30 an agent with a token of its own works hookstack's queue through
the operator's door (docs/agents.md): it rules investigations, approves and
rejects procedures, tends the library. Its actor is `agent:<name>` wherever a
person's is an opaque id or a typed name.

What these tests hold is the one line that makes that safe in a node whose every
"was it worth it" number is read by somebody deciding whether to pay. Four
readers in this service meant "a person" by "not a patrol": the worth counts,
what verifies a work item, whose decision argues for a higher automation tier,
and whose standing verdict outranks the patrol's. Each now leaves the agent's
prefix out as well, so each still says what it said — and an agent's answer
stands as an operator's everywhere else: it is recorded, it settles the ask, and
it can withdraw a runbook.

And the last two pieces of the door's work: a rejection says who refused, and the
approval gate answers on the read side, so an operator is never offered a press
that cannot work.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest

from hookprobe import actors, automation, remediation, rulings, suggestions, work
from hookprobe.app import create_app
from hookprobe.engine import EngineResult
from hookprobe.ops import _worth_line
from hookprobe.runs import COMPLETED, INFERRED_BY_PREFIX, Run, RunStore
from hookprobe.service import PERSON_RULED, RunService
from tests.helpers import FakeEngine, approve_as_read, make_settings

TOKEN = "secret-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
AGENT_BEARER = {"Authorization": "Bearer agent-token"}
TITLE = "DiskWillFill on node-3"
# A procedure a test may actually run: it prints a word and touches nothing.
STEPS = [{"action": "rotate the logs", "command": "echo rotated", "target": "node-3", "risk": "low"}]
REPORT = """Root cause: the disk is full of old logs.

```remediation
[{"action": "rotate the logs", "command": "echo rotated", "target": "node-3",
  "risk": "low", "rollback": "none needed; the old logs are not wanted"}]
```
"""
NO_ALLOWLIST = (
    "step 'rotate the logs': no allowlist configured (HOOKPROBE_REMEDIATION_ALLOWLIST); "
    "proposals collect, nothing executes"
)


def _service(tmp_path: Path, **overrides: Any) -> tuple[RunService, Any]:
    settings = make_settings(tmp_path, **overrides)
    return (
        RunService(
            settings, FakeEngine(result=EngineResult(text=REPORT, message_count=1)), RunStore(tmp_path / "results")
        ),
        settings,
    )


def _client(tmp_path: Path, **overrides: Any) -> Any:
    service, settings = _service(tmp_path, **overrides)
    from fastapi.testclient import TestClient

    return TestClient(create_app(settings, service)), service, settings


async def _finished(service: RunService, number: int = 1) -> Run:
    """One investigation about condition (`alerts`, `t`) that proposed STEPS."""
    key = f"probe:alerts:{number}"
    service.start(
        {"message": "Title: t\ngo", "sessionKey": key, "_meta": {"source": "alerts", "title": "t"}}, origin="relay"
    )
    for _ in range(300):
        run = service.get(key)
        if run and run.finished:
            return run
        await asyncio.sleep(0.01)
    raise AssertionError("never finished")


def _run(key: str, *, ruling: str = "", ruled_by: str = "") -> Run:
    run = Run(session_key=key, run_id=key, status=COMPLETED, text="report")
    run.meta = {"title": TITLE, "source": "ww", "kind": "alert"}
    run.created_at = run.finished_at = time.time() - 60
    run.turns = [{"cost_usd": 0.1, "message": "m", "finished_at": run.finished_at}]
    run.ruling, run.ruled_by = ruling, ruled_by
    return run


# ── who an actor is ──────────────────────────────────────────────────────────


def test_the_prefix_is_the_whole_of_the_test() -> None:
    assert actors.is_agent("agent:night-shift") and actors.agent_name("agent:night-shift") == "night-shift"
    for person in ("ou_0123456789abcdef", "operator", "patrol:self-review", "", None, "Agent:night-shift"):
        assert not actors.is_agent(person), person
        assert actors.agent_name(person) == ""


# ── the worth figures ────────────────────────────────────────────────────────


def test_an_agents_ruling_is_counted_apart_from_a_persons_and_a_patrols(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    for key, ruled_by in (
        ("by-person", "ou_abc"),
        ("by-patrol", f"{INFERRED_BY_PREFIX}hook:patrol:1"),
        ("by-agent", "agent:night-shift"),
    ):
        store.checkpoint(_run(key, ruling="useful", ruled_by=ruled_by))

    investigations, useful, useless, inferred, by_agents = store.rulings_since(time.time() - 3600)

    assert (investigations, useful, useless, inferred, by_agents) == (3, 3, 0, 1, 1)
    assert useful - inferred - by_agents == 1, "and that subtraction is how many PEOPLE answered"


def test_the_worth_line_names_each_kind_of_ruling_that_is_not_a_persons() -> None:
    head = "3 investigations, $6.29, 3 of 3 ruled found the cause"
    assert _worth_line(3, 6.29, 3, 0) == head
    assert _worth_line(3, 6.29, 3, 0, inferred=1) == head + " (1 inferred, not a person's)"
    assert _worth_line(3, 6.29, 3, 0, by_agents=2) == head + " (2 by an agent, not a person's)"
    # Both kinds under one person's quota: said apart, each with its own reason.
    assert _worth_line(3, 6.29, 3, 0, inferred=1, by_agents=2) == head + (
        " (none a person's: 1 inferred, not a person's; 2 by an agent, not a person's)"
    )
    # Both kinds, and a person's answer among them: then only the kinds are named.
    assert _worth_line(5, 6.29, 3, 0, inferred=1, by_agents=1) == (
        "5 investigations, $6.29, 3 of 3 ruled found the cause "
        "(1 inferred, not a person's; 1 by an agent, not a person's)"
    )
    assert _worth_line(1, 0.1, 1, 0, by_agents=1) == (
        "1 investigation, $0.10, 1 of 1 ruled found the cause (all by an agent, not a person's)"
    )
    assert _worth_line(3, 6.29, 0, 3, by_agents=1) == (
        "3 investigations, $6.29, 0 of 3 ruled found the cause (1 by an agent, not a person's)"
    )
    # The founding case still reads as it did: nobody has said.
    assert _worth_line(108, 6.29, 0, 0) == "108 investigations, $6.29 — none ruled yet"


def test_an_agents_useful_settles_the_ask_and_does_not_verify_the_work() -> None:
    """A patrol's inference and an agent's ruling agree on both halves: the debt
    is settled — asking a person who never answers is noise — and nothing is
    said about whether the work was any good, because both are a model's word
    about a model's report."""
    (unruled,) = work.resolve([_run("probe:ww:1")])
    assert [o["kind"] for o in unruled.open] == ["ruling"] and not unruled.verified

    (agent,) = work.resolve([_run("probe:ww:1", ruling="useful", ruled_by="agent:night-shift")])
    assert agent.open == [] and not agent.verified and agent.verified_by == ""

    (person,) = work.resolve([_run("probe:ww:1", ruling="useful", ruled_by="ou_abc")])
    assert person.verified and person.verified_by == "ruling"


# ── the automation record ────────────────────────────────────────────────────


def test_an_agents_decision_is_no_argument_for_a_higher_tier(tmp_path: Path) -> None:
    """Graduation is justified by what a HUMAN decided. An agent approving its
    own kind twenty times over would be the record grading its own homework."""
    automation.record(tmp_path, "remediation", "p1", "proposed")
    automation.record(tmp_path, "remediation", "p1", "approved", actor="agent:night-shift")

    stats = automation.stats(tmp_path, "remediation")
    assert (stats["approved"], stats["dismissed"], stats["by_agents"], stats["pending"]) == (0, 0, 1, 0)
    assert automation.supports(stats, "auto_apply")[0] is False

    for n in range(25):
        automation.record(tmp_path, "remediation", f"a{n}", "proposed")
        automation.record(tmp_path, "remediation", f"a{n}", "approved", actor="agent:night-shift")
    stats = automation.stats(tmp_path, "remediation")
    assert (stats["approved"], stats["by_agents"]) == (0, 26)
    assert "only 0 decided" in automation.supports(stats, "auto_apply")[1]

    # A person's sampling review afterwards is the human's decision on that one.
    automation.record(tmp_path, "remediation", "p1", "regretted")
    stats = automation.stats(tmp_path, "remediation")
    assert (stats["regretted"], stats["by_agents"]) == (1, 25)

    # And people's approvals carry the ceiling exactly as they did.
    for n in range(20):
        automation.record(tmp_path, "remediation", f"p{n}", "proposed")
        automation.record(tmp_path, "remediation", f"p{n}", "approved")
    stats = automation.stats(tmp_path, "remediation", window=50)
    assert stats["approved"] == 20 and automation.supports(stats, "auto_apply")[0] is True


# ── standing verdicts on a condition ─────────────────────────────────────────


def test_a_person_outranks_an_agent_and_an_agent_outranks_the_patrol(tmp_path: Path) -> None:
    def filed(identity: str, verdict: str, **kw: Any) -> None:
        rulings.record_local(tmp_path, [{"identity": identity, "verdict": verdict, "why": "q"}], model="m", **kw)

    filed(f"ww|{TITLE}|origin=x", "worth_it")
    standing = rulings.standing(tmp_path, TITLE, ttl_days=14)
    assert standing is not None and standing["verdict"] == "worth_it"

    row = rulings.file_operator_ruling(
        tmp_path, title=TITLE, verdict="not_worth_it", why="six times a day", by="agent:reviewer"
    )
    assert row["identity"] == f"operator|{TITLE}", "an operator's, filed where an operator's go"
    standing = rulings.standing(tmp_path, TITLE, ttl_days=14)
    assert standing is not None and (standing["verdict"], standing["ruled_by"]) == ("not_worth_it", "agent:reviewer")

    # Thursday comes, later: the agent's still stands.
    filed(f"ww|{TITLE}|origin=x", "worth_it")
    standing = rulings.standing(tmp_path, TITLE, ttl_days=14)
    assert standing is not None and standing["ruled_by"] == "agent:reviewer"

    # And a person's is the last word, over both.
    rulings.file_operator_ruling(tmp_path, title=TITLE, verdict="worth_it", why="I looked", by="op-1")
    standing = rulings.standing(tmp_path, TITLE, ttl_days=14)
    assert standing is not None and (standing["verdict"], standing["ruled_by"]) == ("worth_it", "operator:op-1")

    assert rulings.author("op-1") == "operator:op-1"
    assert rulings.author("") == "operator:console"
    assert rulings.author("agent:reviewer") == "agent:reviewer"


def test_the_condition_door_files_an_agents_verdict_under_its_own_name(tmp_path: Path) -> None:
    client, _, settings = _client(tmp_path)
    answer = client.post(
        "/v1/rulings",
        json={"title": TITLE, "verdict": "not_worth_it", "why": "q", "by": "agent:reviewer"},
        headers=AUTH,
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["ruled_by"] == "agent:reviewer" and answer.json()["standing"] is True
    (row,) = [
        json.loads(line) for line in (settings.workdir / "rulings.jsonl").read_text().splitlines() if line.strip()
    ]
    assert row["ruled_by"] == "agent:reviewer"

    person = client.post(
        "/v1/rulings", json={"title": TITLE, "verdict": "worth_it", "why": "q", "by": "op-1"}, headers=AUTH
    )
    assert person.json()["ruled_by"] == "operator:op-1"

    # The agent's bearer inside a node is the contained investigator's: it still
    # writes nothing here, whoever it would say it is.
    assert (
        client.post(
            "/v1/rulings",
            json={"title": TITLE, "verdict": "worth_it", "why": "q", "by": "agent:x"},
            headers=AGENT_BEARER,
        ).status_code
        == 401
    )


# ── a rejection says who ─────────────────────────────────────────────────────


def test_a_rejection_records_who_refused(tmp_path: Path) -> None:
    service, settings = _service(tmp_path)
    run = asyncio.run(_finished(service))
    pid = str(run.meta["remediation_proposal"])

    row = service.reject_remediation(pid, actor="agent:night-shift")

    assert row["status"] == "rejected" and row["rejected_by"] == "agent:night-shift"
    (decision,) = [r for r in automation.ledger(settings.workdir, "remediation") if r["event"] == "dismissed"]
    assert decision["actor"] == "agent:night-shift"


def test_a_rejection_without_a_name_reads_as_it_always_did(tmp_path: Path) -> None:
    service, settings = _service(tmp_path)
    run = asyncio.run(_finished(service))
    pid = str(run.meta["remediation_proposal"])

    row = service.reject_remediation(pid)

    assert "rejected_by" not in row
    (decision,) = [r for r in automation.ledger(settings.workdir, "remediation") if r["event"] == "dismissed"]
    assert "actor" not in decision


# ── the gate answers on the read side ────────────────────────────────────────


def _parked(workdir: Path, session_key: str = "probe:alerts:1") -> dict[str, Any]:
    """A proposal as the service parks one, loaded back as every door reads it."""
    return remediation.load(workdir, remediation.propose(workdir, session_key, STEPS)) or {}


def _says(workdir: Path, row: dict[str, Any], allowlist: Path | None) -> str:
    """What the read side answers for this row, given the operator's one file."""
    return remediation.refusal(
        row,
        rows=remediation.list_all(workdir),
        allowlist=allowlist,
        high_risk_allowlist=None,
        at=remediation.cursor(None),
    )


def test_the_read_side_of_the_gate_names_what_the_gate_would_refuse(tmp_path: Path) -> None:
    listed = tmp_path / "allowlist"
    listed.write_text("# only this\necho rotated\n")
    row = _parked(tmp_path)
    assert _says(tmp_path, row, listed) == "", "nothing the gates can see would refuse it"

    # The file, or the lack of it: the same first reason at the click and here.
    assert _says(tmp_path, row, None) == NO_ALLOWLIST
    assert _says(tmp_path, row, tmp_path / "nowhere") == NO_ALLOWLIST, "a file that is not there is no file"
    other = tmp_path / "other"
    other.write_text("kubectl get pods.*")
    assert _says(tmp_path, row, other) == "step 'rotate the logs': command matches no allowlist pattern"

    # A step the report itself called dangerous needs the second file too.
    risky = _parked(tmp_path, "probe:alerts:2")
    risky["steps"] = [{**STEPS[0], "risk": "high"}]
    assert "step declares high risk and no high-risk allowlist is configured" in _says(tmp_path, risky, listed)

    # The window, with the number the click gives.
    old = _parked(tmp_path, "probe:alerts:3")
    old["created_at"] = time.time() - remediation.APPROVAL_WINDOW_SECONDS - 60
    assert _says(tmp_path, old, listed) == "proposed 24h ago, past the 24h window"

    # The status.
    refused = remediation.reject(tmp_path, str(row["id"]))
    assert _says(tmp_path, refused, listed) == "proposal is rejected, not proposed"

    # And it never acts: every row above is exactly as it was written.
    assert sorted(str(r.get("status")) for r in remediation.list_all(tmp_path)) == [
        "proposed",
        "proposed",
        "rejected",
    ]


def test_the_gate_and_its_read_side_never_disagree(tmp_path: Path) -> None:
    """Every reason the read side names is a refusal `approve` gives, and where it
    names none, `approve` runs — checked through the service, so the two are
    held together by the thing that matters: what a press does."""
    files = tmp_path / "files"
    listed = files / "allowlist"
    listed.parent.mkdir(parents=True)
    listed.write_text("echo rotated\n")
    narrow = files / "narrow"
    narrow.write_text("kubectl get pods.*")

    async def scenario() -> list[tuple[str, str, str, str]]:
        out = []
        for name, allow in (("listed", listed), ("none", None), ("missing", tmp_path / "nowhere"), ("narrow", narrow)):
            service, settings = _service(tmp_path / name, remediation_allowlist=allow)
            pid = str((await _finished(service)).meta["remediation_proposal"])
            row = remediation.load(settings.workdir, pid)
            assert row is not None
            said = remediation.refusal(
                row,
                rows=remediation.list_all(settings.workdir),
                allowlist=settings.remediation_allowlist,
                high_risk_allowlist=settings.remediation_high_risk_allowlist,
                at=service.proposal_cursor(pid),
                cooldown=settings.remediation_cooldown_seconds,
            )
            try:
                approve_as_read(service, pid, actor="agent:night-shift")
                given = ""
            except (PermissionError, ValueError) as exc:
                given = str(exc)
            for _ in range(300):
                if remediation.load(settings.workdir, pid)["status"] not in ("running",):
                    break
                await asyncio.sleep(0.01)
            out.append((name, said, given, str(remediation.load(settings.workdir, pid)["status"])))
        return out

    for name, said, given, status in asyncio.run(scenario()):
        assert bool(said) == bool(given), (name, said, given)
        assert said in given, (name, said, given)
        assert status == ("executed" if not said else "proposed"), (name, status)


def test_a_condition_that_moved_is_a_reason_on_both_sides(tmp_path: Path) -> None:
    listed = tmp_path / "allowlist"
    listed.write_text(".*")

    async def scenario() -> tuple[str, str, str]:
        service, settings = _service(tmp_path, remediation_allowlist=listed)
        pid = str((await _finished(service)).meta["remediation_proposal"])
        service.record_recovery("alerts", "t")
        row = remediation.load(settings.workdir, pid)
        assert row is not None and row["status"] == "proposed", "the read side retired nothing"
        said = remediation.refusal(
            row,
            rows=remediation.list_all(settings.workdir),
            allowlist=listed,
            at=service.proposal_cursor(pid),
        )
        try:
            approve_as_read(service, pid)
            given = ""
        except remediation.Moved as exc:
            given = str(exc)
        return said, given, str(remediation.load(settings.workdir, pid)["status"])

    said, given, status = asyncio.run(scenario())
    assert said == "the condition ended after these steps were written"
    assert given.startswith(said) and status == "superseded", "the gate retires the row; the read side only speaks"


def test_the_cooldown_is_a_reason_on_both_sides(tmp_path: Path) -> None:
    listed = tmp_path / "allowlist"
    listed.write_text(".*")

    async def scenario() -> tuple[str, str, str]:
        service, settings = _service(tmp_path, remediation_allowlist=listed)
        first = str((await _finished(service)).meta["remediation_proposal"])
        approve_as_read(service, first)
        for _ in range(300):
            row = remediation.load(settings.workdir, first)
            if row and row["status"] in ("executed", "failed"):
                break
            await asyncio.sleep(0.01)
        second = _parked(settings.workdir, "probe:alerts:9")
        said = remediation.refusal(
            second,
            rows=remediation.list_all(settings.workdir),
            allowlist=listed,
            at=service.proposal_cursor(str(second["id"])),
        )
        try:
            approve_as_read(service, str(second["id"]))
            given = ""
        except remediation.Cooling as exc:
            given = str(exc)
        return said, given, str(remediation.load(settings.workdir, str(second["id"]))["status"])

    said, given, status = asyncio.run(scenario())
    assert said.startswith("node-3 was acted on 0m ago by proposal ") and said.endswith("inside the 15m cooldown")
    assert given.startswith(said) and status == "proposed", "a cooldown decides nothing; the row stays runnable"


# ── the doors ────────────────────────────────────────────────────────────────


def test_the_doors_record_who_decided(tmp_path: Path) -> None:
    client, service, _ = _client(tmp_path)
    key = asyncio.run(_finished(service)).session_key

    ruled = client.post(f"/v1/runs/{key}/ruling", json={"ruling": "useful", "by": "agent:night-shift"}, headers=AUTH)
    assert ruled.status_code == 200 and ruled.json()["ruling"] == "useful"
    (summary,) = client.get("/v1/runs", headers=AUTH).json()
    assert summary["ruled_by"] == "agent:night-shift"
    assert summary["ruled_by_agent"] is True and summary["inferred"] is False

    bulk = client.post("/v1/runs/rulings", json={"useful": [key], "by": "agent:night-shift"}, headers=AUTH).json()
    assert bulk["window"] == {
        "investigations": 1,
        "useful": 1,
        "useless": 0,
        "inferred": 0,
        "by_agents": 1,
    }
    budget = client.get("/v1/budget", headers=AUTH).json()
    assert budget["ruled_by_agents"] == 1 and budget["ruled_inferred"] == 0
    assert budget["worth"].endswith("(all by an agent, not a person's)")

    # A person's, from the board: counted as one.
    client.post(f"/v1/runs/{key}/ruling", json={"ruling": "useful"}, headers=AUTH)
    budget = client.get("/v1/budget", headers=AUTH).json()
    assert budget["ruled_by_agents"] == 0 and "agent" not in budget["worth"]

    # The investigator's own bearer inside the node is not an operator: it is
    # the contained run's, and it writes nothing, whoever it would say it is.
    assert (
        client.post(
            f"/v1/runs/{key}/ruling", json={"ruling": "useless", "by": "agent:run"}, headers=AGENT_BEARER
        ).status_code
        == 401
    )


def test_the_ruling_door_files_the_reason_and_holds_a_persons_word_itself(tmp_path: Path) -> None:
    """The operator's door answers `moot` before an agent's ruling reaches an
    investigation a person ruled. A caller that reaches this door without it is
    held to the same rule here. And the sentence the agent gave is filed beside
    its ruling, where the worth column is read."""
    client, service, _ = _client(tmp_path)
    key = asyncio.run(_finished(service)).session_key

    def rule(ruling: str, by: str | None = None, why: str = ""):
        return client.post(
            f"/v1/runs/{key}/ruling", json={"ruling": ruling, **({"by": by} if by else {}), "why": why}, headers=AUTH
        )

    assert rule("useful", "agent:night-shift", "the report named the full disk").status_code == 200
    detail = client.get(f"/v1/runs/{key}", headers=AUTH).json()
    assert (detail["ruling"], detail["ruled_by"], detail["ruled_why"]) == (
        "useful",
        "agent:night-shift",
        "the report named the full disk",
    )
    assert client.get(f"/v1/runs/{key}/audit", headers=AUTH).json()["ruling"]["why"] == "the report named the full disk"
    assert rule("useless", "agent:other", "it named nothing").status_code == 200, (
        "an agent's answer may be reconsidered"
    )

    # A person, from the board: the last word.
    assert rule("useful").status_code == 200
    covered = rule("useless", "agent:night-shift", "I disagree")
    assert covered.status_code == 409 and "a person already ruled this investigation" in covered.json()["detail"]
    assert rule("clear", "agent:night-shift").status_code == 409, "nor may an agent clear it"
    bulk = client.post("/v1/runs/rulings", json={"useless": [key], "by": "agent:night-shift"}, headers=AUTH).json()
    assert bulk["rejected"] == [
        {"sessionKey": key, "reason": "a person already ruled this investigation: an agent's ruling does not cover it"}
    ]
    detail = client.get(f"/v1/runs/{key}", headers=AUTH).json()
    assert (detail["ruling"], detail["ruled_by"], detail["ruled_why"]) == ("useful", "operator", ""), (
        "nothing of the person's moved"
    )
    # A person may still change their own mind, naming themselves.
    assert rule("useless", "dana").status_code == 200 and rule("useful", "agent:night-shift").status_code == 409

    # A patrol's inference is not a person's word: an agent's ruling stands over it.
    other = asyncio.run(_finished(service, number=2)).session_key
    service.record_ruling(other, "useless", actor="patrol:run-rulings")
    over_patrol = client.post(
        f"/v1/runs/{other}/ruling", json={"ruling": "useful", "by": "agent:night-shift"}, headers=AUTH
    )
    assert over_patrol.status_code == 200
    assert client.get(f"/v1/runs/{other}", headers=AUTH).json()["ruled_by"] == "agent:night-shift"
    assert client.get(f"/v1/runs/{other}", headers=AUTH).json()["ruled_why"] == ""


def test_a_refusal_at_the_ruling_doors_is_the_services_sentence_and_never_an_exceptions_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What a ruling door answers when it refuses is written by the service. An
    exception's text is whatever raised it chose to say — a file, a library's
    own words — and neither door hands one to a caller. The bulk door builds
    the body it answers with, which is where code scanning found this shape
    twice; so this raises something no caller should read and looks for it."""
    client, service, _ = _client(tmp_path)
    key = asyncio.run(_finished(service)).session_key

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise PermissionError("Traceback: site-packages/somelib/core.py line 7, in a library nobody named")

    monkeypatch.setattr(service, "record_ruling", refuse)
    bulk = client.post("/v1/runs/rulings", json={"useless": [key], "by": "agent:night-shift"}, headers=AUTH)
    assert bulk.json()["rejected"] == [{"sessionKey": key, "reason": PERSON_RULED}]
    one = client.post(f"/v1/runs/{key}/ruling", json={"ruling": "useless", "by": "agent:night-shift"}, headers=AUTH)
    assert one.status_code == 409 and one.json()["detail"] == PERSON_RULED
    assert "somelib" not in bulk.text + one.text and "Traceback" not in bulk.text + one.text


def test_the_remediation_doors_name_who_and_say_what_a_press_would_be_told(tmp_path: Path) -> None:
    client, service, settings = _client(tmp_path)
    pid = str(asyncio.run(_finished(service)).meta["remediation_proposal"])

    (row,) = client.get("/v1/remediations", headers=AUTH).json()["proposals"]
    assert row["id"] == pid and row["refusal"] == NO_ALLOWLIST
    assert row["expired"] is False and row["cooling"] == ""

    refused = client.post(f"/v1/remediations/{pid}/reject", json={"by": "agent:night-shift"}, headers=AUTH)
    assert refused.status_code == 200 and refused.json()["id"] == pid
    assert remediation.load(settings.workdir, pid)["rejected_by"] == "agent:night-shift"
    # A decided row has nothing left to be refused for.
    (row,) = client.get("/v1/remediations", headers=AUTH).json()["proposals"]
    assert row["refusal"] == ""


def test_a_runnable_remediation_reads_as_runnable_before_anyone_presses(tmp_path: Path) -> None:
    listed = tmp_path / "allowlist"
    listed.write_text("echo rotated\n")
    client, service, _ = _client(tmp_path, remediation_allowlist=listed)
    asyncio.run(_finished(service))

    (row,) = client.get("/v1/remediations", headers=AUTH).json()["proposals"]
    assert row["refusal"] == "", "the step is on the operator's list: nothing the gates can see would refuse it"


def test_the_library_records_who_wrote_and_who_accepted(tmp_path: Path) -> None:
    client, service, settings = _client(tmp_path)
    suggestions.append(settings.workdir, "probe:ww:1", ["db-1 /data and / are one filesystem"])
    (open_row,) = client.get("/v1/memory/suggestions", headers=AUTH).json()["open"]

    accepted = client.post(
        f"/v1/memory/suggestions/{open_row['id']}/accept", json={"by": "agent:reviewer"}, headers=AUTH
    )
    assert accepted.status_code == 200, accepted.text
    assert suggestions.load(settings.workdir)[0]["resolved_by"] == "agent:reviewer"
    (decision,) = [r for r in automation.ledger(settings.workdir, "memory") if r["event"] == "approved"]
    assert decision["actor"] == "agent:reviewer"
    assert automation.stats(settings.workdir, "memory")["by_agents"] == 1

    client.put("/v1/skills/db-latency", json={"content": "# v1\n"}, headers=AUTH)
    reviewed = client.post("/v1/skills/db-latency/review", json={"by": "agent:reviewer"}, headers=AUTH)
    assert reviewed.json() == {"reviewed": True, "name": "db-latency"}
    origin = client.get("/v1/skills/db-latency/origin", headers=AUTH).json()
    assert [r["by"] for r in origin["revisions"]] == ["operator", "agent:reviewer"]

    saved = client.put("/v1/skills/db-latency", json={"content": "# v2\n", "by": "agent:reviewer"}, headers=AUTH)
    assert saved.status_code == 200
    origin = client.get("/v1/skills/db-latency/origin", headers=AUTH).json()
    assert [r["by"] for r in origin["revisions"]] == ["operator", "agent:reviewer", "agent:reviewer"]


@pytest.mark.parametrize(
    "path", ["/v1/remediations/x/reject", "/v1/memory/suggestions/y/accept", "/v1/skills/z/review"]
)
def test_the_investigators_bearer_still_writes_nothing_at_the_new_doors(tmp_path: Path, path: str) -> None:
    client, _, _ = _client(tmp_path)
    assert client.post(path, json={"by": "agent:run"}, headers=AGENT_BEARER).status_code == 401
