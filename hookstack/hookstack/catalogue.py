"""The catalogue: every operation this door performs, named once.

An operation is the unit an agent is told about, is granted, and is recorded
against. It has one name on every door — the HTTP route, the MCP tool and the
CLI subcommand all take the same name and the same arguments — so "what may
this agent do" and "what did it do" are asked and answered in one vocabulary.

READS carry no grant. An agent that can reach the door can look: looking spends
no money, changes nothing, and an operator that cannot see the queue cannot
work it. One read is the exception and says so: the pipe's routing, which names
where every alert goes and can carry an address that is itself a credential.
WRITES each belong to one GRANT, and a grant stands at one of three RUNGS:

    off      the operation is not offered at all
    shadow   it is checked and recorded and NOT done — the answer says what
             would have happened and why, from the service's own read doors
    enforce  it is done

`shadow` is the rung a new agent starts on when its maker says so, and the
rung the answer falls back to whenever the caller asks for a dry run. An agent
cannot raise its own rung: the leash is a person's.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

# What a write may spend. Each is one kind of consequence, so a person can hand
# an agent exactly the ones they mean and no other.
GRANTS = (
    "silence",
    "deliver",
    "rule",
    "approve",
    "handoff",
    "investigate",
    "memory",
    "escalate",
    "route",
    "hold",
    "report",
)
MODES = ("off", "shadow", "enforce")

# What each role is handed before any exception is written. A role is a starting
# point, not a boundary: `hookstack agent grant` puts any one grant at any rung.
# No role is handed `route`: reading where every alert goes, and waking people
# with a change to it, is given to one agent by name or not at all. Nor `hold`:
# keeping a card from people, even for minutes, is a thing a person decides an
# agent may do. Nor `report`: an investigation done outside a node is one
# nobody recorded, and whose word a person will read is theirs to choose.
ROLES: dict[str, tuple[str, ...]] = {
    "operator": ("silence", "deliver", "rule", "approve", "handoff", "investigate", "escalate"),
    "responder": ("silence", "deliver", "rule", "investigate", "escalate"),
    "reviewer": ("rule", "memory"),
    # The least an agent can be: it may look, and it may give work to people.
    "observer": ("escalate",),
}
ROLE_HELP: dict[str, str] = {
    "operator": "works the queue end to end: quiets, retries, rules, approves, investigates, hands over",
    "responder": "answers what is loud and looks deeper, but approves nothing and runs no procedure",
    "reviewer": "rules on worth and tends the library; changes nothing that runs",
    "observer": "looks, and hands things to people; changes nothing else",
}
GRANT_HELP: dict[str, str] = {
    "silence": "quiet a source or one condition for a window, and end a silence",
    "deliver": "put a dead delivery back in the pipe's queue",
    "rule": "rule on worth: labels, interruptions, conditions, investigations",
    "approve": "approve and refuse parked procedures",
    "handoff": "hand a plan to the node that carries it out",
    "investigate": "ask an investigation another turn, retry a failed one, stop one",
    "memory": "write, review and delete runbooks; adopt queued memory lines",
    "escalate": "give an item to people, and wake them",
    "route": "read the pipe's routing, and propose a change to it — a person's press applies one, never an agent",
    "hold": "keep a card that is waiting on a hold back while you work its item, or withhold it with the reason",
    "report": "take an investigation a node offers to an investigator outside it, and hand in the report as your word",
}

READ = "read"
WRITE = "write"
CLAIM = "claim"  # coordination in the door's own ledger: no service is touched


@dataclass(frozen=True, slots=True)
class Arg:
    """One argument: its name, JSON-schema type, and whether it must be given."""

    name: str
    type: str = "string"
    required: bool = False
    help: str = ""
    enum: tuple[str, ...] = ()
    default: Any = None
    minimum: float | None = None
    maximum: float | None = None
    # Taken as written, leading and trailing whitespace included: a piece of a
    # config file is its indentation and its line ends.
    raw: bool = False


@dataclass(frozen=True, slots=True)
class Op:
    """One operation of the catalogue."""

    name: str
    kind: str  # READ | WRITE | CLAIM
    summary: str
    args: tuple[Arg, ...] = field(default_factory=tuple)
    grant: str = ""
    # The card kind this act is written down as at the pipe, when a card button
    # performs the same act ("ruling" means: whatever the `ruling` argument said).
    press: str = ""
    # What a shadow answer is worth here, in a sentence the answer carries.
    shadow: str = ""


def _a(name: str, type: str = "string", **kw: Any) -> Arg:
    return Arg(name=name, type=type, **kw)


_SINCE = _a("since", "number", help="only after this unix time")
_LIMIT = _a("limit", "integer", help="how many rows, newest first", default=100, minimum=1, maximum=1000)
_REASON = _a("reason", required=True, help="why, in a sentence a person would accept")
_NODE = _a("node", required=True, help="the investigator node's name, as whoami lists it")
_SESSION = _a("session", required=True, help="the investigation's session key")
_WHY = _a("why", required=True, help="the reason, in a sentence: it is filed beside the verdict")
# Ids and choices every operation of a kind shares, described once.
_KEY = _a("key", required=True, help="the item's key, from list_work")
_HELD = "Checked against the pipe: the card must still be waiting, and nobody else may have it."
_IMPORTANCE = _a(
    "importance",
    required=True,
    help="which was right: the platform's importance or the judge's",
    enum=("critical", "high", "medium", "low"),
)
_JUDGEMENT = _a("judgement_id", "integer", required=True, help="the verdict's id, from list_work's disagreement item")
_RULING = _a("ruling", required=True, help="useful: it was worth it; useless: it was not", enum=("useful", "useless"))
_PROPOSAL = _a("proposal", required=True, help="the proposal's id, from list_work's proposal_waiting item")
_SUGGESTION = _a("suggestion", required=True, help="the memory line's id, from list_work's suggestion_open item")
_SKILL = _a("name", required=True, help="the runbook's name: lowercase letters, digits and dash")
_READ = "The checks are reads; nothing is sent to a write door."

OPS: tuple[Op, ...] = (
    # ── reads: no grant ──────────────────────────────────────────────────
    Op(
        "whoami",
        READ,
        "Who the door takes you for: your actor, each grant and the rung it stands at, "
        "the services it can see and the read paths it may use.",
        shadow=_READ,
    ),
    Op(
        "list_work",
        READ,
        "What is waiting, across every investigator node, the judge and the pipe — each item saying "
        "what it is, since when, and which operations YOU could settle it with.",
        (
            _a("wait", "number", help="seconds to hold on an empty answer", default=0, minimum=0),
            _a("after", "number", help="only items that arose after this unix time; with `wait`, hold until one does"),
            _a(
                "kinds",
                help="comma-separated kinds to keep (proposal_waiting, run_failed, suggestion_open, "
                "run_unruled, disagreement, card_waiting, work_blocked, delivery_dead)",
            ),
        ),
        shadow=_READ,
    ),
    Op(
        "get_brief",
        READ,
        "Everything about one item of work in one call: the work row, the report, the proposal and "
        "what an approval would be told, the trace through the pipe.",
        (_KEY,),
        shadow=_READ,
    ),
    Op(
        "get_trace",
        READ,
        "One alert's whole journey through the pipe, from any handle it left: an event id, hr-id, "
        "session key or work id. What was pressed, and by whom.",
        (_a("ref", required=True, help="any handle the journey left"),),
        shadow=_READ,
    ),
    Op(
        "shift_review",
        READ,
        "The last few hours as a handover brief: what reached people and who answered, what agents did "
        "and handed over, what is waiting now, and what is broken around the pipe.",
        (_a("hours", "number", help="how far back", default=24, minimum=1, maximum=168),),
        shadow=_READ,
    ),
    Op(
        "get_status",
        READ,
        "One service's board data, whole.",
        (
            _a("service", required=True, help="relay, judge, or a node's name"),
            _a("hours", "number", help="the window a board asks about", default=24, minimum=1, maximum=720),
        ),
        shadow=_READ,
    ),
    Op(
        "list_actions",
        READ,
        "The record of what was done through this door: yours; for a person with the leash key, everyone's.",
        (_a("agent", help="(the leash key) one agent's record, by name"), _LIMIT, _SINCE),
        shadow=_READ,
    ),
    Op(
        "read",
        READ,
        "A read door of one service, by path. The paths are a closed list; whoami lists them.",
        (
            _a("service", required=True, help="relay, judge, or a node's name"),
            _a("path", required=True, help="the path, from whoami's `read_paths`"),
            _a("query", help="query string parameters, `limit=400&hours=24`"),
        ),
        shadow=_READ,
    ),
    Op(
        "get_routing",
        READ,
        "Where every alert goes: the pipe's config as it is on disk (secrets masked), its graph with the hazards "
        "the shape implies, and the changes proposed to it. With a sample, what that payload would do now.",
        (
            _a("source", help="a door's name: with `payload`, what that payload would do through it now"),
            _a("payload", help="the sample payload, as JSON"),
        ),
        grant="route",
        shadow=_READ,
    ),
    # ── coordination: the door's own ledger, no service touched ─────────
    Op(
        "take_work",
        CLAIM,
        "Say an item is yours, so another agent leaves it. It expires; nothing is lost if you forget it.",
        (
            _KEY,
            _a("minutes", "integer", help="how long it stays yours", default=30, minimum=1, maximum=720),
        ),
    ),
    Op(
        "release_work",
        CLAIM,
        "Let an item go, with a note for whoever takes it next.",
        (_KEY, _a("note", help="what the next one should know")),
    ),
    # ── writes: one grant each ──────────────────────────────────────────
    Op(
        "silence",
        WRITE,
        "Quiet one source, or one exact condition of it, for a window. The events still land in the ledger.",
        (
            _a("source", required=True, help="the pipe's name for the door the alert came through"),
            _a("minutes", "integer", help="how long", default=60, minimum=1, maximum=10080),
            _a("condition", help="the alert's title: quiet THIS, not the whole source"),
            _REASON,
        ),
        grant="silence",
        press="silence",
        shadow="Checked against the pipe's routing: the source must be one it has a door for.",
    ),
    Op(
        "unsilence",
        WRITE,
        "End a silence early.",
        (_a("silence_id", "integer", required=True, help="a live silence's id, from get_status(relay)"), _REASON),
        grant="silence",
        shadow="Checked against the pipe's list of live silences.",
    ),
    Op(
        "retry_delivery",
        WRITE,
        "Put one dead delivery back in the pipe's queue with a fresh attempt budget.",
        (
            _a(
                "delivery_id",
                "integer",
                required=True,
                help="a dead delivery's id, from list_work's delivery_dead item",
            ),
            _REASON,
        ),
        grant="deliver",
        shadow="Checked against the pipe's ledger: only a dead delivery is worth retrying.",
    ),
    Op(
        "label",
        WRITE,
        "Rule on a verdict the platform and the judge disagreed about: which importance was right.",
        (
            _JUDGEMENT,
            _IMPORTANCE,
            _REASON,
        ),
        grant="rule",
        press="label",
        shadow="Checked against the judge's ledger: the verdict must exist and be unlabelled.",
    ),
    Op(
        "rule_judgement",
        WRITE,
        "Was this interruption worth it — ruled by the verdict's id.",
        (
            _JUDGEMENT,
            _RULING,
            _REASON,
        ),
        grant="rule",
        press="ruling",
        shadow="Checked against the judge's ledger: the verdict must exist, and a person's word is not overwritten.",
    ),
    Op(
        "rule_condition",
        WRITE,
        "A standing verdict on a condition: not worth investigating again, or worth it. It outranks the "
        "patrol's inference and yields to a person's.",
        (
            _NODE,
            _a("title", required=True, help="the condition's title, exactly"),
            _a(
                "verdict",
                required=True,
                help="not_worth_it: do not investigate this condition again; worth_it: do",
                enum=("worth_it", "not_worth_it"),
            ),
            _WHY,
        ),
        grant="rule",
        press="rule_condition",
        shadow=_READ,
    ),
    Op(
        "rule_run",
        WRITE,
        "Was this investigation worth its bill. A `useless` ruling withdraws the runbooks it taught.",
        (_NODE, _SESSION, _RULING, _WHY),
        grant="rule",
        press="ruling",
        shadow="Checked against the node: the investigation must exist and not be already ruled by a person.",
    ),
    Op(
        "approve",
        WRITE,
        "Approve a parked procedure. The approval names the version read, and the node's own gates — "
        "allowlist, window, cooldown — decide whether it runs.",
        (_NODE, _PROPOSAL, _REASON),
        grant="approve",
        press="approve",
        shadow="Checked through the node's read side: what its gate would refuse is the answer.",
    ),
    Op(
        "reject",
        WRITE,
        "Refuse a parked procedure. It keeps its file, marked refused, with who refused it.",
        (_NODE, _PROPOSAL, _REASON),
        grant="approve",
        press="reject",
        shadow="Checked through the node's read side: only a parked proposal can be refused.",
    ),
    Op(
        "remember",
        WRITE,
        "Adopt a queued memory line into the node's environment memory.",
        (_NODE, _SUGGESTION, _REASON),
        grant="memory",
        press="remember",
        shadow="Checked against the node's queue: the line must still be open.",
    ),
    Op(
        "forget",
        WRITE,
        "Drop a queued memory line. Nothing is written to memory.",
        (_NODE, _SUGGESTION, _REASON),
        grant="memory",
        shadow="Checked against the node's queue: the line must still be open.",
    ),
    Op(
        "write_skill",
        WRITE,
        "Write a runbook. It lands in the node's project layer and is offered to every later investigation.",
        (
            _NODE,
            _SKILL,
            _a("content", required=True, help="the runbook, Markdown, as the node will read it"),
            _REASON,
        ),
        grant="memory",
        shadow="Validated only: the name and the size. What the node makes of the text is not a read.",
    ),
    Op(
        "forget_skill",
        WRITE,
        "Delete a runbook from the node's project layer.",
        (_NODE, _SKILL, _REASON),
        grant="memory",
        shadow="Checked against the node's library: the runbook must exist and be writable.",
    ),
    Op(
        "review_skill",
        WRITE,
        "Mark a runbook reviewed, or decide a consolidation it proposed: accept or reject.",
        (
            _NODE,
            _SKILL,
            _a(
                "verdict",
                required=True,
                help="reviewed: mark it read; accept or reject: decide a consolidation it proposed",
                enum=("reviewed", "accept", "reject"),
            ),
            _REASON,
        ),
        grant="memory",
        shadow="Checked against the node's library: `accept` and `reject` need a proposal to decide.",
    ),
    Op(
        "follow_up",
        WRITE,
        "Ask a finished investigation another turn. It spends a model call.",
        (_NODE, _SESSION, _a("message", required=True, help="what to ask, or look at"), _REASON),
        grant="investigate",
        press="followup",
        shadow="Checked against the node: the investigation must exist and have finished.",
    ),
    Op(
        "retry_run",
        WRITE,
        "Try a failed investigation again, from what the first attempt gathered.",
        (_NODE, _SESSION, _REASON),
        grant="investigate",
        press="retry",
        shadow="Checked against the node: the investigation must exist and have failed.",
    ),
    Op(
        "stop_run",
        WRITE,
        "Cancel an investigation's in-flight turn.",
        (_NODE, _SESSION, _REASON),
        grant="investigate",
        shadow="Checked against the node: a turn must be running.",
    ),
    Op(
        "handoff",
        WRITE,
        "Hand a run's plan to the node wired to carry it out. The next node holds credentials that change things.",
        (_NODE, _SESSION, _REASON),
        grant="handoff",
        press="handoff",
        shadow="Checked against the node: the plan must exist, be finished, and not be handed off already.",
    ),
    Op(
        "propose_route",
        WRITE,
        "Propose ONE replacement in the pipe's config. People get a card with the diff and what it would do; "
        "a person's press applies it, and no operation does — at any rung, for anyone.",
        (
            _a("find", required=True, raw=True, help="the exact text to replace, as get_routing shows it: one place"),
            _a("replace", raw=True, help="what goes there, exactly; nothing removes the text"),
            _REASON,
            _a("source", help="a door's name: with `payload`, the card says what that payload does before and after"),
            _a("payload", help="the sample payload, as JSON"),
        ),
        grant="route",
        shadow="Validated by the pipe, which keeps nothing: the diff, and what the sample would do before and after.",
    ),
    Op(
        "take_investigation",
        WRITE,
        "Take an investigation a node is offering to an investigator outside it. The answer carries the brief; "
        "the node's clock runs from here.",
        (_NODE, _SESSION, _REASON),
        grant="report",
        shadow="Checked against the node: the investigation must be on offer, and nobody else may have taken it.",
    ),
    Op(
        "report_investigation",
        WRITE,
        "Hand in the report of an investigation you took — or `failure`, a sentence, when there is none. It is "
        "filed as UNAUDITED: your word, opening with your name, and no line of it acts on the node.",
        (
            _NODE,
            _SESSION,
            _a("content", help="the report, whole, as a person should read it"),
            _a("failure", help="instead of a report: why there is none"),
            _a("cost_usd", "number", help="what you say it cost; kept as your word, never the node's bill", minimum=0),
            _a("tokens", "number", help="what you say it took", minimum=0),
            _a("seconds", "number", help="how long you say it ran", minimum=0),
            _REASON,
        ),
        grant="report",
        shadow="Checked against the node: the investigation must be the one you took. Your report is kept in "
        "this door's record and goes nowhere.",
    ),
    Op(
        "hold_card",
        WRITE,
        "Keep a card that is waiting on a hold back while you work its item. The pipe bounds how long, and sends "
        "the card when the time is up whatever you do.",
        (
            _KEY,
            _a("minutes", "integer", help="how much longer; the pipe caps it at what its config allows", minimum=1),
            _REASON,
        ),
        grant="hold",
        shadow=_HELD,
    ),
    Op(
        "release_card",
        WRITE,
        "Let a card that is waiting on a hold go to people now — you have done what you could, or it is theirs.",
        (_KEY, _REASON),
        grant="hold",
        shadow=_HELD,
    ),
    Op(
        "withhold_card",
        WRITE,
        "Say a card that is waiting on a hold need not go to people, with the reason. It stays on the board, "
        "and a person who disagrees sends it.",
        (_KEY, _REASON),
        grant="hold",
        shadow=_HELD,
    ),
    Op(
        "hand_over",
        WRITE,
        "Give one item of work to people, with the reason. It reaches them the way cards do — through the pipe.",
        (_KEY, _REASON),
        grant="escalate",
        shadow="Checked against the queue: the item must be in it.",
    ),
    Op(
        "wake",
        WRITE,
        "Tell people something now, through the pipe, with the pipe's retries and ledger.",
        (
            _a("title", required=True, help="one line a person decides from"),
            _a("body", required=True, help="what to say, in plain text"),
            _a("level", help="how urgent it is", enum=("info", "medium", "high", "critical"), default="high"),
            _a("ref", help="a handle to join it to: an event id, hr-id, session key or work id"),
        ),
        grant="escalate",
        shadow=_READ,
    ),
)
BY_NAME: dict[str, Op] = {op.name: op for op in OPS}

# What a node's read doors are allowed to be asked for through `read`. A closed
# list, for the reason the node's own built-in tools are one: a pass-through to
# "any GET" would hand an agent whatever door is added next, before anyone has
# decided whether an agent should read it.
NODE_PATHS: tuple[str, ...] = (
    "/v1/work",
    "/v1/runs",
    "/v1/runs/{session}",
    "/v1/remediations",
    "/v1/budget",
    "/v1/declines",
    "/v1/memory",
    "/v1/memory/suggestions",
    "/v1/skills",
    "/v1/skills/export",
    "/v1/skills/{name}",
    "/v1/skills/{name}/origin",
    "/v1/skills/{name}/history",
    "/v1/skills/{name}/proposal",
    "/v1/agents",
    "/v1/automation",
    "/v1/agent",
    "/v1/agent/description",
    "/v1/posture",
    "/v1/selftest",
    "/v1/config",
    "/v1/mcp",
)
# The pipe's graph is not among them. `/topology` answers its admin key only —
# it reveals routing — and `get_routing` is how a caller granted `route` reads it.
RELAY_PATHS: tuple[str, ...] = (
    "/status",
    "/attention",
    "/timeline",
    "/unseen",
    "/trace/{ref}",
    "/audit/{event_id}",
)
JUDGE_PATHS: tuple[str, ...] = (
    "/status",
    "/judgements/{judgement_id}",
    "/labels/export",
    "/disagreements",
)
READ_PATHS: dict[str, tuple[str, ...]] = {
    "relay": RELAY_PATHS,
    "judge": JUDGE_PATHS,
    "node": NODE_PATHS,
}


def read_paths(service: str) -> tuple[str, ...]:
    """The closed list of read paths for one service (`node` for any investigator)."""
    return READ_PATHS[service]


# What one path segment may be made of: a session key, a proposal id, a
# runbook name and an hr-handle all fit, and nothing with a slash or a question
# mark does — so a placeholder cannot be walked out of. Nor may it be dots
# alone: `..` fits every character above, and is one step up.
_SEGMENT = re.compile(r"(?!\.+$)[A-Za-z0-9_.:@-]+")


def path_allowed(listed: tuple[str, ...], path: str) -> bool:
    """Whether `path` is one of `listed`, each `{placeholder}` matching one segment."""
    given = path.strip().strip("/").split("/")
    for pattern in listed:
        expected = pattern.strip("/").split("/")
        if len(expected) != len(given):
            continue
        if all(part.startswith("{") or part == have for part, have in zip(expected, given, strict=True)) and all(
            _SEGMENT.fullmatch(have) for have in given
        ):
            return True
    return False


def schema(op: Op) -> dict[str, Any]:
    """The arguments as a JSON Schema — what an MCP client is handed."""
    properties: dict[str, Any] = {}
    required: list[str] = []
    for arg in op.args:
        prop: dict[str, Any] = {"type": arg.type, "description": arg.help or arg.name}
        if arg.enum:
            prop = {"type": "string", "enum": list(arg.enum), "description": arg.help or arg.name}
        if arg.minimum is not None:
            prop["minimum"] = arg.minimum
        if arg.maximum is not None:
            prop["maximum"] = arg.maximum
        if arg.default is not None:
            prop["default"] = arg.default
        properties[arg.name] = prop
        if arg.required:
            required.append(arg.name)
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


def validate(op: Op, given: dict[str, Any] | None) -> dict[str, Any]:
    """The arguments, checked and filled. ValueError names the first bad one."""
    raw: dict[str, Any] = dict(given or {})
    known = {arg.name for arg in op.args}
    extra = sorted(set(raw) - known)
    if extra:
        raise ValueError(f"{op.name} takes no argument {', '.join(extra)}")
    out: dict[str, Any] = {}
    for arg in op.args:
        value = raw.get(arg.name)
        if value is None or (isinstance(value, str) and not (value if arg.raw else value.strip())):
            if arg.required:
                raise ValueError(f"{op.name} needs {arg.name}")
            if arg.default is not None:
                out[arg.name] = arg.default
            continue
        if isinstance(value, bool | list | dict):
            # `str(["a"])` is a string too, and would travel to a service as
            # "['a']" — refused there, in its words, for what was never a value.
            raise ValueError(f"{op.name}: {arg.name} takes one value")
        if arg.enum:
            text = str(value).strip()
            if text not in arg.enum:
                raise ValueError(f"{op.name}: {arg.name} must be one of {', '.join(arg.enum)}")
            out[arg.name] = text
        elif arg.type in ("integer", "number"):
            whole = arg.type == "integer"
            try:
                number = int(str(value).strip()) if whole else float(str(value).strip())
            except ValueError:
                raise ValueError(f"{op.name}: {arg.name} must be a {'whole number' if whole else 'number'}") from None
            if not math.isfinite(number):
                # `nan` and `inf` parse; neither is an amount of anything, and
                # the first cannot even be written back as JSON.
                raise ValueError(f"{op.name}: {arg.name} must be a number")
            if arg.minimum is not None and number < arg.minimum:
                raise ValueError(f"{op.name}: {arg.name} must be at least {arg.minimum:g}")
            if arg.maximum is not None and number > arg.maximum:
                raise ValueError(f"{op.name}: {arg.name} must be at most {arg.maximum:g}")
            out[arg.name] = number
        else:
            text = str(value) if arg.raw else str(value).strip()
            limit = 20_000 if arg.name == "content" else 2_000
            out[arg.name] = text[:limit]
    return out
