"""The catalogue is the contract: one name per operation on every door.

These hold the shape everything else rests on — that an operation cannot exist
without its handler, that a write always carries its grant and a place for a
reason, that `read` is a closed list — and one thing that rots silently: that
the guide and the procedures name operations, arguments and grants that exist.
"""

from __future__ import annotations

import re

import pytest

from hookstack import content
from hookstack.catalogue import (
    BY_NAME,
    GRANTS,
    MODES,
    NODE_PATHS,
    OPS,
    READ,
    RELAY_PATHS,
    ROLES,
    WRITE,
    path_allowed,
    schema,
    validate,
)
from hookstack.door import Door
from hookstack.work import KINDS

IDENTIFIER = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)?")
# What the prose may put in backticks that is not an operation, an argument, a
# grant, a role or a rung: field names of the answers, and the two transports.
FIELDS = {
    "until",
    "off",
    "can",
    "key",
    "why",
    "who",
    "kind",
    "told",
    "since",
    "mode",
    "actor",
    "acted",
    "items",
    "title",
    "hours",
    "where",
    "would",
    "apply",
    "bodies",
    "arguments",
    "dry_run",
    "mattered",
    "outcome",
    "problems",
    "refusal",
    "grant",
    "rung",
    "rungs",
    "step",
    "applied",
    "session",
    "verdict",
    "waiting",
    "by",
    "node",
    "run.text",
    "proposal.steps",
    "run.recovered_at",
    "handed_over",
    "actions",
    "by_outcome",
    "would_have",
    "people",
    "figures",
    "disagreements.queue",
    "budget.worth",
    "label",
    "reason",
    "hand_over",
    "get_status",
    "wake",
    "hookstack",
    "k",
    "v",
    # Fields of `shift_review` and of an item.
    "agents",
    "hand_overs",
    "taken",
    # The outcomes an answer carries, and the three services by name.
    "moot",
    "refused",
    "relay",
    "judge",
}
SERVICES = {"relay", "judge", "probe"}


def test_every_operation_has_its_handler_and_nothing_else_has_a_name() -> None:
    names = [op.name for op in OPS]
    assert len(names) == len(set(names)), "an operation's name is its identity on every door"
    for op in OPS:
        if op.kind == READ:
            assert callable(getattr(Door, f"read_{op.name}", None)), op.name
            assert not getattr(Door, f"look_{op.name}", None) and not getattr(Door, f"do_{op.name}", None)
        elif op.kind == WRITE:
            assert op.grant in GRANTS, op.name
            assert callable(getattr(Door, f"look_{op.name}", None)), op.name
            assert callable(getattr(Door, f"do_{op.name}", None)), op.name
        else:
            assert not op.grant and callable(getattr(Door, f"claim_{op.name}", None)), op.name
    assert BY_NAME.keys() == set(names)


def test_a_read_needs_no_grant_but_the_one_that_says_so_and_a_write_always_has_somewhere_to_say_why() -> None:
    # Looking is free — except at where every alert goes, which the pipe itself
    # opens to its admin key only. One read, named here: a second one behind a
    # grant is a decision, and this is where it is made.
    assert {op.name: op.grant for op in OPS if op.kind == READ and op.grant} == {"get_routing": "route"}
    for op in OPS:
        if op.kind == READ:
            continue
        if op.kind == WRITE:
            assert op.grant in GRANTS
            # `wake` is the one write whose content IS the message; its `body`
            # is required and is what the record shows.
            needed = ("title", "body") if op.name == "wake" else ("reason", "why")
            assert any(arg.name in needed and arg.required for arg in op.args), op.name
            assert op.shadow, f"{op.name} does not say what its shadow answer is worth"


def test_the_roles_are_grants_at_rungs_and_the_operator_approves_but_never_edits_the_library() -> None:
    assert set(ROLES) == {"operator", "responder", "reviewer", "observer"}
    assert "approve" in ROLES["operator"] and "memory" not in ROLES["operator"]
    assert "approve" not in ROLES["responder"] and "investigate" in ROLES["responder"]
    assert set(ROLES["reviewer"]) == {"rule", "memory"}
    assert ROLES["observer"] == ("escalate",), "the least an agent can be: look, and hand over"
    for grants in ROLES.values():
        assert set(grants) <= set(GRANTS)
    assert MODES == ("off", "shadow", "enforce")


def test_the_schema_is_what_a_client_is_promised() -> None:
    got = schema(BY_NAME["approve"])
    assert got["required"] == ["node", "proposal", "reason"]
    assert got["properties"]["proposal"] == {
        "type": "string",
        "description": "the proposal's id, from list_work's proposal_waiting item",
    }
    assert got["additionalProperties"] is False
    listed = schema(BY_NAME["label"])
    assert listed["properties"]["importance"]["enum"] == ["critical", "high", "medium", "low"]
    assert listed["properties"]["judgement_id"]["type"] == "integer"
    waited = schema(BY_NAME["list_work"])
    assert waited["required"] == [] and waited["properties"]["wait"]["minimum"] == 0


def test_arguments_are_checked_filled_and_never_guessed() -> None:
    op = BY_NAME["silence"]
    assert validate(op, {"source": "inbound", "reason": "flapping"}) == {
        "source": "inbound",
        "reason": "flapping",
        "minutes": 60,
    }
    assert (
        validate(op, {"source": "inbound", "reason": "x", "minutes": "90", "condition": "  disk 94% "})["minutes"] == 90
    )
    with pytest.raises(ValueError, match="needs source"):
        validate(op, {"reason": "x"})
    with pytest.raises(ValueError, match="takes no argument source2"):
        validate(op, {"source": "a", "reason": "x", "source2": "b"})
    with pytest.raises(ValueError, match="at most 10080"):
        validate(op, {"source": "a", "reason": "x", "minutes": 10081})
    with pytest.raises(ValueError, match="whole number"):
        validate(op, {"source": "a", "reason": "x", "minutes": "soon"})
    with pytest.raises(ValueError, match="one of critical"):
        validate(BY_NAME["label"], {"judgement_id": 1, "importance": "huge", "reason": "x"})
    with pytest.raises(ValueError, match="must be a number"):
        validate(BY_NAME["list_work"], {"wait": "a while"})
    # The edges of a number: a bound is a bound, and `nan` and `inf` parse but
    # are not amounts of anything — `nan` cannot even be written back as JSON.
    for called, name, value, said in (
        ("list_work", "wait", -1, "at least 0"),
        ("shift_review", "hours", 0, "at least 1"),
        ("shift_review", "hours", 169, "at most 168"),
        ("list_actions", "limit", 0, "at least 1"),
        ("list_actions", "limit", 1001, "at most 1000"),
        ("take_work", "minutes", 721, "at most 720"),
        ("list_work", "wait", "nan", "must be a number"),
        ("list_work", "wait", "inf", "must be a number"),
        ("list_actions", "since", "-inf", "must be a number"),
        ("list_actions", "limit", 2.5, "whole number"),
    ):
        with pytest.raises(ValueError, match=said):
            validate(BY_NAME[called], {name: value, **({"key": "k"} if called == "take_work" else {})})
    assert validate(BY_NAME["list_work"], {"wait": "0.5", "after": 1790000000.25}) == {
        "wait": 0.5,
        "after": 1790000000.25,
    }
    assert validate(BY_NAME["list_actions"], {"limit": "1000"})["limit"] == 1000
    # A list or an object is not a value, whoever sent it.
    with pytest.raises(ValueError, match="takes one value"):
        validate(op, {"source": ["inbound"], "reason": "x"})
    with pytest.raises(ValueError, match="takes one value"):
        validate(BY_NAME["list_work"], {"wait": True})
    # Strings are capped, in the caller's favour: a runbook has room, a reason has a line.
    assert (
        len(
            validate(BY_NAME["write_skill"], {"node": "n", "name": "x", "content": "c" * 99_999, "reason": "r"})[
                "content"
            ]
        )
        == 20000
    )
    assert len(validate(op, {"source": "inbound", "reason": "r" * 99_999})["reason"]) == 2000
    for one in OPS:
        for arg in one.args:
            assert arg.type in ("string", "integer", "number"), (one.name, arg.name)
            # A model reads the schema and nothing else: an argument with no
            # description is one it guesses at.
            assert arg.help.strip(), (one.name, arg.name)


def test_a_grant_cannot_be_named_in_the_arguments() -> None:
    """The rung comes from the CALLER. There is no argument that carries one, so
    no argument can raise it."""
    for op in OPS:
        for arg in op.args:
            assert arg.name not in ("mode", "rung", "grant", "grants", "actor", "by"), op.name


@pytest.mark.parametrize(
    ("listed", "path", "allowed"),
    [
        (NODE_PATHS, "/v1/runs/probe:inbound:12", True),
        (NODE_PATHS, "v1/skills/db-latency/origin", True),
        (NODE_PATHS, "/v1/skills/db-latency/history/1700000000", False),
        (NODE_PATHS, "/v1/runs", True),
        (NODE_PATHS, "/v1/runs/a/b", False),
        (NODE_PATHS, "/v1/runs/../config", False),
        (NODE_PATHS, "/v1/runs/x?limit=9", False),
        (NODE_PATHS, "/v1/remediations/abc/approve", False),
        (NODE_PATHS, "/hooks/action", False),
        (NODE_PATHS, "/v1/system-prompt", False),
        (RELAY_PATHS, "/status", True),
        (RELAY_PATHS, "/trace/hr-12", True),
        (RELAY_PATHS, "/config", False),
        (RELAY_PATHS, "/actions", False),
    ],
)
def test_read_reaches_a_closed_list_and_a_placeholder_cannot_be_walked_out_of(
    listed: tuple[str, ...], path: str, allowed: bool
) -> None:
    assert path_allowed(listed, path) is allowed
    assert "/hooks/" not in " ".join(NODE_PATHS) and "/v1/remediations/" not in " ".join(NODE_PATHS)


def test_the_guide_and_the_procedures_name_things_that_exist() -> None:
    """A procedure that says `approve` takes four arguments is a bug, and it is
    the kind nothing compiles. Every identifier the prose puts in backticks is
    an operation, one of its arguments, a grant, a role, a rung or a field of an
    answer — or this fails and the prose is fixed."""
    operations = {op.name for op in OPS}
    arguments = {arg.name for op in OPS for arg in op.args}
    known = operations | arguments | set(GRANTS) | set(ROLES) | set(MODES) | FIELDS | SERVICES | set(KINDS)
    texts = [content.guide(), *(content.skill(name) or "" for name in content.skill_names())]
    unknown = sorted(
        {
            token
            for text in texts
            for token in re.findall(r"`([^`]+)`", text)
            for token in [token.strip()]
            if IDENTIFIER.fullmatch(token) and token not in known
        }
    )
    assert unknown == [], f"the prose names what does not exist: {unknown}"
    # And every procedure is a run of operations: it names at least two.
    for name in content.skill_names():
        called = content.skill(name) or ""
        used = {token for token in re.findall(r"`([a-z_]+)[(`,\s]", called)} & operations
        assert len(used) >= 2, (name, used)


def test_the_skills_are_listed_as_resources_and_as_prompts_with_the_same_names() -> None:
    names = content.skill_names()
    assert names == ("investigate-an-alert", "shift-review", "tune-the-loop", "work-the-queue")
    assert [row["uri"] for row in content.resources()] == [content.GUIDE_URI, *(content.SKILL_URI + n for n in names)]
    assert [row["name"] for row in content.prompts()] == list(names)
    assert content.read_resource("hookstack://nowhere") is None
    assert content.read_resource(content.GUIDE_URI) == ("text/markdown", content.guide())
    started = content.prompt("shift-review", {"hours": "6"})
    assert started is not None and started["messages"][0]["content"]["text"].endswith("hours: 6")
    assert content.prompt("no-such-skill") is None


# A name as a caller might spell it to walk out of `content/skills`: up a level,
# to the guide beside it, to the package, to the machine. `guide` and `app` are
# real files one and two levels up, so a name that became a path would find them.
HOSTILE = (
    "../guide",
    "../../app",
    "../../app.py",
    "work-the-queue/../../guide",
    "/etc/passwd",
    "work-the-queue.md",
    "./work-the-queue",
    "work-the-queue\x00",
    "WORK-THE-QUEUE",
    "",
    ".",
    "..",
)


def test_a_name_from_a_caller_is_a_key_and_never_a_piece_of_a_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """An MCP client names a resource and a prompt, and the name is the caller's
    to spell. It selects one of the files found on disk or nothing: no spelling
    of it is joined into a path, so nothing outside `content/skills` is readable
    through one. Held on what is READ, not on what comes back — a join that
    happened to miss would return None all the same."""
    opened: list[str] = []
    real = content._read

    def watched(path: object) -> str:
        opened.append(str(path))
        return real(path)  # type: ignore[arg-type]

    monkeypatch.setattr(content, "_read", watched)
    for name in HOSTILE:
        assert content.skill(name) is None, name
        assert content.prompt(name) is None, name
        assert content.read_resource(content.SKILL_URI + name) is None, name
    assert opened == [], f"a caller's spelling reached the filesystem: {opened}"

    # And a real name opens exactly the one file found for it, inside the directory.
    assert (content.skill("shift-review") or "").startswith("# ")
    skills = (content.HERE / "skills").resolve()
    assert opened == [str(skills / "shift-review.md")]
