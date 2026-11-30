"""The operations themselves: one entry for every door this component has.

HTTP, MCP and the CLI all arrive at `Door.call` with an operation name and a
dictionary. Everything that makes an operation what it is happens here, once:

  * the arguments are checked against the catalogue;
  * a write finds its rung from the CALLER — an agent's grant, a person's key —
    and never from the arguments. A caller may lower its own rung to shadow
    (a dry run) and nothing can raise one here;
  * before anything is written, the read doors are asked what they see. A
    proposal that is no longer parked, a verdict a person already ruled on, a
    delivery that is not dead: each is answered without a write door being
    touched, and the answer says which;
  * at `shadow` that is the whole of it: the answer is what WOULD have been
    sent and, where the read side knows, what the service would have said;
  * at `enforce` the write door is called with the caller's actor on it, and
    what it answered is the outcome;
  * a press a card could also have made is written down at the pipe, so the
    board and the audit record say who answered — an agent, by name;
  * every write, at every rung, with every outcome, is one line in the record.

What is deliberately absent: a retry, a queue of the door's own, and any path
by which the door does a thing a service's door does not already do.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import parse_qsl

from hookstack import signals, work
from hookstack.catalogue import (
    BY_NAME,
    CLAIM,
    JUDGE_PATHS,
    NODE_PATHS,
    OPS,
    READ,
    RELAY_PATHS,
    WRITE,
    path_allowed,
    validate,
)
from hookstack.principal import AGENT, PERSON, Principal, person_named
from hookstack.settings import Settings
from hookstack.stack import Far, Stack
from hookstack.store import Store

logger = logging.getLogger("hookstack.door")

ACTED, WOULD_HAVE, REFUSED, MOOT = "acted", "would_have", "refused", "moot"
SHADOW_TOLD = "checked, not done: nothing is sent to a write door"
# The presses the pipe's ledger can write down (`hookrelay.actions.OPERATOR_KINDS`).
# A name the pipe does not know comes back as a 400 from its door, and the
# answer then says the press was not written down — never a silent drop.
PRESS_KINDS = (
    "silence",
    "followup",
    "approve",
    "useful",
    "useless",
    "remember",
    "handoff",
    "reject",
    "retry",
    "rule_condition",
    "label",
)
# An agent's name: what fits inside an actor string and cannot contain one.
NAME = re.compile(r"[a-z0-9][a-z0-9-]{1,40}")
SKILL_NAME = re.compile(r"[a-z0-9][a-z0-9_/-]{0,79}")
HINT_HAND_OVER = "hand_over gives the item to people with the reason: it is how work you cannot settle still moves"
_TARGET_KEYS = (
    "node",
    "key",
    "judgement_id",
    "proposal",
    "session",
    "suggestion",
    "name",
    "source",
    "silence_id",
    "delivery_id",
    "title",
)


@dataclass
class Look:
    """What the read doors said before anything was written."""

    seen: dict[str, Any] = field(default_factory=dict)
    # "" = go on. "moot" = there is nothing here to do; "refused" = the service's
    # own gates would turn the press back, and the read side already knows why.
    stop: str = ""
    told: str = ""
    # The chain a press belongs to, for the pipe's ledger.
    ref: str = ""
    # What would have been sent to the write door.
    would: dict[str, Any] = field(default_factory=dict)


def _go(ref: str = "", would: dict[str, Any] | None = None, **seen: Any) -> Look:
    return Look(seen=seen, ref=ref, would=would or {})


def _stop(stop: str, told: str, **seen: Any) -> Look:
    return Look(seen=seen, stop=stop, told=told)


class Door:
    """Every operation, for every caller, through every transport."""

    def __init__(self, settings: Settings, store: Store, stack: Stack) -> None:
        self.settings = settings
        self.store = store
        self.stack = stack

    def _switched_off(self, service: str) -> str:
        """Why a service's own write door would turn this one back, when the
        reason is this door's configuration and the read side need not be asked.

        The pipe has no admin key, or the judge no token: each then switches
        its write doors off BY DESIGN — a deployment with no admin surface. A
        shadow answer that said "would have silenced it" would be a promise the
        enforce rung cannot keep, so it is refused here, with the knob named."""
        if service == "relay" and not self.settings.relay_admin_token:
            return (
                "the pipe's write doors are switched off: this door holds no HOOKSTACK_RELAY_ADMIN_TOKEN "
                "(the pipe's own HOOKRELAY_ADMIN_TOKEN)"
            )
        if service == "judge" and not self.stack.knows("judge"):
            return "this deployment has no judge: this door is told of none (HOOKSTACK_JUDGE_URL is empty)"
        if service == "judge" and not self.settings.judge_read_token:
            return (
                "the judge's label and ruling doors are switched off: they open when HOOKJUDGE_READ_TOKEN is set "
                "on the judge and HOOKSTACK_JUDGE_READ_TOKEN on this door, to the same value"
            )
        return ""

    # ── the one entry ────────────────────────────────────────────────────

    async def call(
        self,
        name: str,
        raw: dict[str, Any] | None,
        who: Principal,
        *,
        dry_run: bool = False,
        actor: str = "",
    ) -> dict[str, Any]:
        """Run one operation. ValueError is a caller's mistake (HTTP 400); every
        other answer — including every refusal — is a dictionary."""
        op = BY_NAME.get(name)
        if op is None:
            raise ValueError(f"no operation {name!r}; whoami lists them")
        args = validate(op, raw)
        if op.kind == READ:
            if op.grant and who.mode(op.grant) == "off":
                # The one read that needs a grant (see the catalogue). Answered,
                # not recorded: nothing was looked at.
                return {
                    "op": name,
                    "grant": op.grant,
                    "outcome": REFUSED,
                    "applied": False,
                    "mode": "off",
                    "told": f"not granted: this caller has no {op.grant} grant",
                }
            return _answer(READ, name, await getattr(self, f"read_{name}")(args, who))
        if op.kind == CLAIM:
            return _answer(ACTED, name, await getattr(self, f"claim_{name}")(args, who), applied=True)

        mode = who.mode(op.grant)
        if who.kind == PERSON:
            # A person acts under their own name, and never under an agent's.
            who = replace(who, name=person_named(who, actor))
        reason = str(args.get("reason") or args.get("why") or "")
        answer: dict[str, Any] = {"op": name, "grant": op.grant, "reason": reason}
        if mode == "off":
            told = f"not granted: this caller has no {op.grant} grant"
            refused = {
                **answer,
                "outcome": REFUSED,
                "applied": False,
                "mode": "off",
                "told": told,
                "hint": HINT_HAND_OVER,
            }
            if who.kind == PERSON:
                # A person without the leash key: answered, and nothing is
                # written down — there is nobody to write it against.
                return refused
            await self._record(who, op, args, "off", REFUSED, told, None)
            return refused
        if dry_run:
            mode = "shadow"  # a dry run. Never the other way.
        if who.kind == AGENT:
            spent = await self.store.counted(who.actor, time.time() - 60)
            if spent >= self.settings.action_rate_per_minute:
                told = f"{self.settings.action_rate_per_minute} writes a minute is the ceiling for one agent"
                if spent == self.settings.action_rate_per_minute:
                    # One row says the ceiling held. Not one per call: a loop
                    # is not handed a way to fill the record it was stopped by.
                    await self._record(who, op, args, mode, REFUSED, told, {"rate": True})
                return {**answer, "outcome": REFUSED, "applied": False, "mode": mode, "told": told}

        try:
            look = await getattr(self, f"look_{name}")(args, who, mode)
        except Far as far:
            await self._record(who, op, args, mode, REFUSED, far.detail, {"status": far.status})
            return {
                **answer,
                "outcome": REFUSED,
                "applied": False,
                "mode": mode,
                "told": far.detail,
                "service": far.service,
                "unreachable": far.status == 0,
            }
        if look.stop:
            recorded = await self._record(who, op, args, mode, look.stop, look.told, {"seen": look.seen})
            return {
                **answer,
                "outcome": look.stop,
                "applied": False,
                "mode": mode,
                "recorded": recorded,
                "told": look.told,
                **look.seen,
            }
        if mode == "shadow":
            recorded = await self._record(
                who, op, args, mode, WOULD_HAVE, SHADOW_TOLD, {"seen": look.seen, "would": look.would}
            )
            return {
                **answer,
                "outcome": WOULD_HAVE,
                "applied": False,
                "mode": "shadow",
                "recorded": recorded,
                "told": SHADOW_TOLD,
                "would": look.would,
                "checked": op.shadow,
                **look.seen,
            }
        try:
            told, result = await getattr(self, f"do_{name}")(args, who, look)
        except Far as far:
            await self._record(who, op, args, mode, REFUSED, far.detail, {"status": far.status, "would": look.would})
            return {
                **answer,
                "outcome": REFUSED,
                "applied": False,
                "mode": mode,
                "told": far.detail,
                "service": far.service,
                "unreachable": far.status == 0,
            }
        written = await self._write_down(op, args, who, look, told, reason)
        recorded = await self._record(who, op, args, mode, ACTED, told, {"result": result, "written_down": written})
        return {
            **answer,
            "outcome": ACTED,
            "applied": True,
            "mode": mode,
            "recorded": recorded,
            "told": told,
            "result": result,
            "written_down": written,
            **look.seen,
        }

    async def _record(
        self,
        who: Principal,
        op: Any,
        args: dict[str, Any],
        mode: str,
        outcome: str,
        told: str,
        detail: dict[str, Any] | None,
    ) -> int:
        target = " ".join(str(args.get(key)) for key in _TARGET_KEYS if args.get(key) is not None)
        row_id = await self.store.record(
            actor=who.actor,
            kind=who.kind,
            grant=op.grant,
            operation=op.name,
            target=target.strip()[:300],
            mode=mode,
            outcome=outcome,
            reason=str(args.get("reason") or args.get("why") or told),
            detail={"told": told[:400], **(detail or {})},
        )
        logger.info("%s %s by %s: %s", op.name, outcome, who.actor, told[:120])
        return row_id

    async def _write_down(
        self, op: Any, args: dict[str, Any], who: Principal, look: Look, told: str, reason: str
    ) -> bool:
        """Tell the pipe a press was made, so its board and audit say who answered.

        Best-effort on purpose: the act has happened, and a pipe that cannot be
        told must not turn a done thing into a failed one.
        """
        kind = str(args.get(op.press)) if op.press in args else op.press
        if kind not in PRESS_KINDS:
            return True  # no card performs this act, so there is no press to write
        try:
            await self.stack.post(
                "relay",
                "/actions",
                {
                    "kind": kind,
                    "actor": who.actor,
                    "outcome": told[:200],
                    "ref": look.ref,
                    "params": {
                        key: args[key]
                        for key in ("ruling", "importance", "verdict", "minutes", "source", "condition")
                        if key in args
                    },
                    "reason": reason,
                },
                admin=True,
            )
        except Far as far:
            logger.warning("press %s by %s could not be written down at the pipe: %s", kind, who.actor, far.detail)
            return False
        return True

    # ── small readers the checks share ───────────────────────────────────

    def _node(self, name: str) -> str:
        if name not in self.settings.nodes:
            raise Far(str(name), 0, f"this door is not told about a node called {name!r}")
        return name

    async def _run(self, node: str, session: str) -> dict[str, Any] | None:
        """A run whole, or None when the node has no such session."""
        try:
            answer = await self.stack.get(node, f"/v1/runs/{session}")
        except Far as far:
            if far.status == 404:
                return None
            raise
        return answer if isinstance(answer, dict) else None

    async def _proposal(self, node: str, ident: str) -> dict[str, Any] | None:
        listing = await self.stack.get(node, "/v1/remediations")
        return next((row for row in listing.get("proposals") or [] if str(row.get("id")) == ident), None)

    async def _suggestion(self, node: str, ident: str) -> dict[str, Any] | None:
        queue = await self.stack.get(node, "/v1/memory/suggestions")
        return next((row for row in queue.get("open") or [] if str(row.get("id")) == ident), None)

    async def _skill(self, node: str, name: str) -> bool:
        """Whether the node has that runbook. False only on its own 404."""
        try:
            await self.stack.get(node, f"/v1/skills/{name}")
        except Far as far:
            if far.status == 404:
                return False
            raise
        return True

    async def _origin_of(self, ref: str) -> str:
        """`hr-<id>` of the alert a handle belongs to, or "" when the pipe knows none."""
        try:
            trace = await self.stack.get("relay", f"/trace/{ref}")
        except Far:
            return ""
        origin = (trace.get("origin") or {}).get("id")
        return f"hr-{origin}" if origin is not None else ""

    # ── reads ─────────────────────────────────────────────────────────────

    async def read_whoami(self, args: dict[str, Any], who: Principal) -> dict[str, Any]:
        ladder = who.ladder()
        return {
            **who.as_dict(),
            "operations": {
                op.name: ladder[op.grant] for op in OPS if op.kind == WRITE and ladder.get(op.grant, "off") != "off"
            },
            "reads": [op.name for op in OPS if op.kind == READ and ladder.get(op.grant, "") != "off"],
            "claims": [op.name for op in OPS if op.kind == CLAIM],
            "services": {
                "relay": self.settings.relay_url,
                "judge": self.settings.judge_url,
                "nodes": dict(self.settings.nodes),
            },
            "read_paths": {"relay": list(RELAY_PATHS), "judge": list(JUDGE_PATHS), "node": list(NODE_PATHS)},
            "ceiling_per_minute": self.settings.action_rate_per_minute if who.kind == AGENT else None,
            "can_signal": bool(self.settings.signal_url),
        }

    async def read_list_work(self, args: dict[str, Any], who: Principal) -> dict[str, Any]:
        wanted = {part.strip() for part in str(args.get("kinds") or "").split(",") if part.strip()}
        after = args.get("after")
        budget = min(float(args.get("wait") or 0.0), float(self.settings.max_wait_seconds))
        deadline = time.monotonic() + budget
        held = False
        while True:
            queue = await work.derive(self.stack, self.settings)
            if wanted:
                queue["items"] = [item for item in queue["items"] if item["kind"] in wanted]
            if after is not None:
                queue["items"] = [item for item in queue["items"] if float(item["since"]) > float(after)]
            if queue["items"] or budget <= 0 or time.monotonic() >= deadline:
                break
            held = True
            await asyncio.sleep(self.settings.poll_seconds)
        now = float(queue["now"])
        work.decorate(queue["items"], await self.store.claims(now), await self.store.hand_overs(now - 7 * 86400))
        for item in queue["items"]:
            item["can"] = work.abilities(item, who)
            item["age_s"] = int(now - float(item["since"]))
        return {
            **queue,
            "figures": {key: value for key, value in (queue.get("figures") or {}).items() if key != "waiting"},
            "timed_out": held and not queue["items"],
        }

    async def read_get_brief(self, args: dict[str, Any], who: Principal) -> dict[str, Any]:
        return await self._brief(str(args["key"]), who)

    async def _brief(self, key: str, who: Principal) -> dict[str, Any]:
        """One item, whole: what its service knows, the chain it belongs to, and
        what this caller could do about it. Assembled from the same reads the
        board the item came from makes, plus the ones a board does not join."""
        kind, where, ident = work.parse_key(key)
        problems: list[dict[str, Any]] = []

        async def read(what: Any, service: str) -> Any:
            return await work.read_or_problem(what, service, problems, quiet=(404,))

        out: dict[str, Any] = {"key": key, "kind": kind, "why": work.KIND_WHY[kind], "where": where}
        session = ""
        if where in self.settings.nodes:
            if kind == "proposal_waiting":
                # Settled meanwhile — approved, refused, adopted — is the same
                # answer as gone: the item is no longer what its key says.
                row = await read(self._proposal(where, ident), where)
                if row is None or row.get("status") != "proposed":
                    raise ValueError(f"no parked proposal {ident!r} at node {where!r} any more")
                out["proposal"], session = row, str(row.get("session_key") or "")
            elif kind == "suggestion_open":
                row = await read(self._suggestion(where, ident), where)
                if row is None:
                    raise ValueError(f"no open suggestion {ident!r} at node {where!r} any more")
                out["suggestion"], session = row, str(row.get("session") or "")
            else:
                session = ident
            if session:
                out["run"] = await read(self._run(where, session), where)
            out["budget"] = await read(self.stack.get(where, "/v1/budget"), where)
        elif where == "judge":
            out["judgement"] = await read(self.stack.get("judge", f"/judgements/{int(ident)}"), "judge")
            if out["judgement"] is None:
                raise ValueError(f"the judge has no judgement {ident!r}")
        elif kind == "delivery_dead":
            # A dead letter is named by its delivery id; the pipe has no door
            # from an id to its event, so the ledger's newest rows are walked.
            status = await read(self.stack.get("relay", "/status", {"limit": 500}), "relay")
            found = next(
                (
                    (event, delivery)
                    for event in (status or {}).get("recent") or []
                    for delivery in event.get("deliveries") or []
                    if str(delivery.get("id")) == ident
                ),
                None,
            )
            if found is None:
                raise ValueError(f"the pipe's newest events hold no delivery {ident!r}")
            out["delivery"] = found[1]
            out["trace"] = await read(self.stack.get("relay", f"/trace/{found[0]['id']}"), "relay")
        else:
            out["trace"] = await read(self.stack.get("relay", f"/trace/{ident}"), "relay")
            if out["trace"] is None:
                raise ValueError(f"the pipe knows no chain {ident!r}")
            # What the chain names: the verdict about the alert, and on which
            # node its investigation lives. Both by identifier, both optional.
            origin = (out["trace"].get("origin") or {}).get("id")
            if self.stack.knows("judge"):
                out["judgement"] = await read(self.stack.get("judge", f"/correlations/hr-{origin}/judgement"), "judge")
            out["runs"] = {}
            for node in self.settings.nodes:
                for named in _sessions_in(out["trace"]):
                    run = await read(self._run(node, named), node)
                    if run is not None:
                        out["runs"][node] = run
                        break
        # The chain the item belongs to, wherever the item came from.
        handle = session or str((out.get("judgement") or {}).get("correlation_id") or "")
        if "trace" not in out and handle:
            out["trace"] = await read(self.stack.get("relay", f"/trace/{handle}"), "relay")
        # And the procedure a found investigation proposed, if it proposed one.
        run = out.get("run") or next(iter((out.get("runs") or {}).values()), None)
        node = where if where in self.settings.nodes else next(iter(out.get("runs") or {}), "")
        proposal = str(((run or {}).get("meta") or {}).get("remediation_proposal") or "")
        if proposal and node:
            out.setdefault("proposal", await read(self._proposal(node, proposal), node))
        out["can"] = _can_settle(out, kind, who)
        out["problems"] = problems
        return out

    async def read_get_trace(self, args: dict[str, Any], who: Principal) -> dict[str, Any]:
        return {"trace": await self.stack.get("relay", f"/trace/{args['ref']}")}

    async def read_shift_review(self, args: dict[str, Any], who: Principal) -> dict[str, Any]:
        hours = float(args["hours"])
        since = time.time() - hours * 3600
        problems: list[dict[str, Any]] = []
        # The brief COUNTS the whole team. One agent's rows are its own to read —
        # what it did, on what, and why — and a person holding the leash reads all.
        mine = None if who.admin else who.actor
        attention, queue, every, own, given = await asyncio.gather(
            work.read_or_problem(self.stack.get("relay", "/attention", {"hours": min(720, hours)}), "relay", problems),
            work.derive(self.stack, self.settings, hours=hours),
            self.store.actions(since=since, limit=500),
            self.store.actions(mine, since=since, limit=500),
            self.store.hand_overs(since),
        )
        agents = [row for row in every if row["kind"] == AGENT]
        return {
            "hours": hours,
            "since": since,
            "people": {
                "cards": len((attention or {}).get("cards") or []),
                "presses": len((attention or {}).get("presses") or []),
                "by_kind": _tally(row["kind"] for row in (attention or {}).get("presses") or []),
            }
            if attention is not None
            else {},
            "agents": {
                "presses": len((attention or {}).get("agent_presses") or []),
                "by_kind": _tally(row["kind"] for row in (attention or {}).get("agent_presses") or []),
                "by_agent": _tally(row["agent"] for row in (attention or {}).get("agent_presses") or []),
                "through_the_door": _tally(row["actor"] for row in agents),
                "by_outcome": _tally(row["outcome"] for row in agents),
            }
            if attention is not None
            else {"through_the_door": _tally(row["actor"] for row in agents)},
            "actions": [row for row in own if row["kind"] == AGENT][:100],
            "hand_overs": _flat(given)[:100],
            # What agents kept from people, by name: the one thing in this brief
            # a person could not have seen for themselves.
            "withheld": [
                {key: row[key] for key in ("at", "actor", "target", "reason")}
                for row in every
                if row["operation"] == "withhold_card" and row["outcome"] == ACTED
            ][:100],
            "waiting": [
                {key: item[key] for key in ("key", "kind", "where", "title", "since", "handed_over") if key in item}
                for item in queue["items"]
            ],
            "counts": queue["counts"],
            "figures": {key: value for key, value in (queue.get("figures") or {}).items() if key != "waiting"},
            "problems": [*problems, *queue["problems"]],
        }

    async def read_get_status(self, args: dict[str, Any], who: Principal) -> dict[str, Any]:
        service, hours = str(args["service"]), float(args["hours"])
        if not self.stack.knows(service):
            raise ValueError(f"unknown service {service!r}: relay, judge, or a node's name")
        problems: list[dict[str, Any]] = []
        if service == "relay":
            status, attention, queue = await asyncio.gather(
                work.read_or_problem(self.stack.get("relay", "/status", {"limit": 400}), service, problems),
                work.read_or_problem(
                    self.stack.get("relay", "/attention", {"hours": min(720, hours)}), service, problems
                ),
                work.derive(self.stack, self.settings, hours=hours),
            )
            return {
                "service": service,
                "status": status,
                "attention": attention,
                "figures": {key: value for key, value in (queue.get("figures") or {}).items() if key != "waiting"},
                "queue": queue["counts"],
                "problems": [*problems, *queue["problems"]],
            }
        if service == "judge":
            status, disagreements = await asyncio.gather(
                work.read_or_problem(
                    self.stack.get("judge", "/status", {"limit": 200, "window_hours": hours}), service, problems
                ),
                work.read_or_problem(self.stack.get("judge", "/disagreements", {"limit": 50}), service, problems),
            )
            return {"service": service, "status": status, "disagreements": disagreements, "problems": problems}
        board, budget, automation = await asyncio.gather(
            work.read_or_problem(self.stack.get(service, "/v1/work", {"limit": 200}), service, problems),
            work.read_or_problem(self.stack.get(service, "/v1/budget"), service, problems),
            work.read_or_problem(self.stack.get(service, "/v1/automation"), service, problems),
        )
        return {"service": service, "work": board, "budget": budget, "automation": automation, "problems": problems}

    async def read_list_actions(self, args: dict[str, Any], who: Principal) -> dict[str, Any]:
        if args.get("agent") and not who.admin:
            raise ValueError("one agent's own record is read with the leash key; yours is what you get without a name")
        actor = f"agent:{args['agent']}" if args.get("agent") else None if who.admin else who.actor
        rows = await self.store.actions(actor, limit=int(args["limit"]), since=args.get("since"))
        return {"rows": rows, "tally": _tally(f"{row['operation']} {row['outcome']}" for row in rows)}

    async def read_read(self, args: dict[str, Any], who: Principal) -> dict[str, Any]:
        service = str(args["service"])
        # With or without the leading slash, as a person types it — but always
        # one path: `status` beside a base of `http://relay` is another host.
        path = "/" + str(args["path"]).strip().strip("/")
        if not self.stack.knows(service):
            raise ValueError(f"unknown service {service!r}: relay, judge, or a node's name")
        if not path_allowed({"relay": RELAY_PATHS, "judge": JUDGE_PATHS}.get(service, NODE_PATHS), path):
            raise ValueError(f"{path!r} is not one of {service}'s read paths; whoami lists them")
        return {
            "service": service,
            "path": path,
            "data": await self.stack.get(service, path, dict(parse_qsl(str(args.get("query") or "")))),
        }

    async def read_get_routing(self, args: dict[str, Any], who: Principal) -> dict[str, Any]:
        """The pipe's routing, whole, through its admin key — which is why this
        read is granted and the others are not."""
        problems: list[dict[str, Any]] = []
        config, topology, proposed = await asyncio.gather(
            work.read_or_problem(self.stack.get_admin("relay", "/config"), "relay", problems),
            work.read_or_problem(self.stack.get_admin("relay", "/topology"), "relay", problems),
            work.read_or_problem(self.stack.get_admin("relay", "/config/proposals"), "relay", problems),
        )
        out: dict[str, Any] = {
            "config": (config or {}).get("yaml"),
            "path": (config or {}).get("path"),
            "topology": topology,
            "proposals": [
                {key: row[key] for key in ("id", "status", "proposed_by", "reason", "created_at", "decided_by")}
                for row in (proposed or {}).get("proposals") or []
            ],
            "problems": problems,
        }
        if args.get("source"):
            # What one payload would do through the routing as it runs: the
            # pipe's own dry run, which records and delivers nothing.
            out["sample"] = await self.stack.post("relay", f"/explain/{args['source']}", _payload_of(args), admin=True)
        return out

    # ── claims: the door's own ledger, no service touched ────────────────

    async def claim_take_work(self, args: dict[str, Any], who: Principal) -> dict[str, Any]:
        key = str(args["key"])
        work.parse_key(key)
        now = time.time()
        until = now + int(args.get("minutes") or self.settings.taken_for_minutes) * 60
        held = await self.store.take(key, who.actor, at=now, until=until)
        if held is not None:
            return {"key": key, "taken": False, "held_by": held["by"], "until": round(held["until"], 3)}
        return {"key": key, "taken": True, "until": round(until, 3)}

    async def claim_release_work(self, args: dict[str, Any], who: Principal) -> dict[str, Any]:
        key = str(args["key"])
        work.parse_key(key)
        return {"key": key, "released": await self.store.release(key, who.actor), "note": str(args.get("note") or "")}

    # ── writes: the look, then the act ───────────────────────────────────

    async def look_silence(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        if off := self._switched_off("relay"):
            return _stop(REFUSED, off)
        topology = await self.stack.get_admin("relay", "/topology")
        known = sorted(str(door.get("name")) for door in (topology or {}).get("doors") or [])
        if known and args["source"] != "*" and args["source"] not in known:
            return _stop(MOOT, f"the pipe has no source called {args['source']!r}", sources=known)
        return _go(
            would={"source": args["source"], "minutes": args["minutes"], "condition": args.get("condition", "")},
            sources=known,
        )

    async def do_silence(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.post(
            "relay",
            "/silences",
            {
                "source": args["source"],
                "minutes": args["minutes"],
                "condition": args.get("condition", ""),
                "note": f"by {who.actor} — {args['reason']}",
            },
            admin=True,
        )
        what = f"silenced {answer.get('source')}{' · ' + answer['condition'] if answer.get('condition') else ''}"
        return f"{what} for {args['minutes']}m", answer

    async def look_unsilence(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        if off := self._switched_off("relay"):
            return _stop(REFUSED, off)
        status = await self.stack.get("relay", "/status", {"limit": 1})
        for row in status.get("silences") or []:
            if int(row.get("id") or 0) == int(args["silence_id"]):
                return _go(would={"ended": row["id"]}, silence=row)
        return _stop(MOOT, f"no live silence has the id {args['silence_id']}")

    async def do_unsilence(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        row = look.seen["silence"]
        await self.stack.delete("relay", f"/silences/{int(args['silence_id'])}")
        return f"ended silence {row['id']} on {row.get('source')}", {"ended": row["id"]}

    async def look_retry_delivery(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        if off := self._switched_off("relay"):
            return _stop(REFUSED, off)
        wanted = int(args["delivery_id"])
        status = await self.stack.get("relay", "/status", {"limit": 500})
        for event in status.get("recent") or []:
            for delivery in event.get("deliveries") or []:
                if int(delivery.get("id") or 0) != wanted:
                    continue
                if delivery.get("status") != "dead":
                    return _stop(MOOT, f"delivery {wanted} is {delivery.get('status')}, not dead: nothing to retry")
                return _go(str(event.get("id") or ""), would={"requeued": wanted}, delivery=delivery)
        return _go("", delivery=None)  # older than the ledger's newest 500 events: unchecked

    async def do_retry_delivery(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.post("relay", f"/deliveries/{int(args['delivery_id'])}/retry", admin=True)
        return f"delivery {answer.get('requeued')} is back in the pipe's queue", answer

    async def look_label(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        if off := self._switched_off("judge"):
            return _stop(REFUSED, off)
        row = await self.stack.get("judge", f"/judgements/{int(args['judgement_id'])}")
        labelled = str(row.get("label_importance") or "")
        if labelled == args["importance"]:
            return _stop(MOOT, f"already labelled {labelled}", judgement=row)
        if labelled and _person(row.get("label_actor")):
            return _stop(MOOT, f"a person already labelled this {labelled}", judgement=row)
        return _go(
            str(row.get("correlation_id") or ""),
            would={"importance": args["importance"], "by": who.actor},
            judgement=row,
        )

    async def do_label(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.post(
            "judge",
            f"/judgements/{int(args['judgement_id'])}/label",
            {"importance": args["importance"], "source": "operator", "by": who.actor},
        )
        return f"labelled {args['importance']}", answer

    async def look_rule_judgement(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        if off := self._switched_off("judge"):
            return _stop(REFUSED, off)
        row = await self.stack.get("judge", f"/judgements/{int(args['judgement_id'])}")
        wanted = "yes" if args["ruling"] == "useful" else "no"
        if str(row.get("agent_mattered") or "") == wanted or (
            str(row.get("mattered") or "") == wanted and _person(row.get("mattered_actor"))
        ):
            return _stop(MOOT, f"already ruled {args['ruling']}", judgement=row)
        if str(row.get("mattered") or ""):
            return _stop(MOOT, f"a person already answered this {row['mattered']}", judgement=row)
        return _go(
            str(row.get("correlation_id") or ""),
            would={"ruling": args["ruling"], "by": who.actor},
            judgement=row,
        )

    async def do_rule_judgement(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.post(
            "judge",
            f"/judgements/{int(args['judgement_id'])}/ruling",
            {"ruling": args["ruling"], "by": who.actor},
        )
        return (
            f"ruled {args['ruling']}: mattered {answer.get('mattered')}, on the {answer.get('ledger')} ledger",
            answer,
        )

    async def look_rule_condition(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        self._node(args["node"])
        return _go(would={"title": args["title"], "verdict": args["verdict"], "by": who.actor})

    async def do_rule_condition(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.post(
            args["node"],
            "/v1/rulings",
            {"title": args["title"], "verdict": args["verdict"], "why": args["why"], "by": who.actor},
        )
        return f"a standing {args['verdict']} on {args['title'][:80]}", answer

    async def look_rule_run(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        self._node(args["node"])
        run = await self._run(args["node"], args["session"])
        if run is None:
            return _stop(MOOT, f"node {args['node']!r} has no investigation {args['session']!r}")
        seen = _summary_of(run)
        ruled = str(run.get("ruling") or "")
        if ruled == args["ruling"]:
            return _stop(MOOT, f"already ruled {ruled}, by {run.get('ruled_by') or 'somebody'}", run=seen)
        if ruled and _person(run.get("ruled_by")):
            return _stop(MOOT, f"a person already ruled this {ruled}", run=seen)
        return _go(args["session"], would={"ruling": args["ruling"], "why": args["why"], "by": who.actor}, run=seen)

    async def do_rule_run(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.post(
            args["node"],
            f"/v1/runs/{args['session']}/ruling",
            {"ruling": args["ruling"], "by": who.actor, "why": args["why"]},
        )
        consequence = str(answer.get("consequence") or "")
        return (f"ruled {args['ruling']}: {consequence}" if consequence else f"ruled {args['ruling']}"), answer

    async def _look_parked(self, args: dict[str, Any]) -> dict[str, Any] | Look:
        node = self._node(args["node"])
        row = await self._proposal(node, str(args["proposal"]))
        if row is None:
            return _stop(MOOT, f"node {node!r} has no proposal {args['proposal']!r}")
        if row.get("status") != "proposed":
            return _stop(MOOT, f"the proposal is {row.get('status')}, not parked", proposal=row)
        return row

    async def look_approve(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        row = await self._look_parked(args)
        if isinstance(row, Look):
            return row
        # At shadow the read side IS the gate's answer; at enforce the node's
        # own gate decides, and this door does not second-guess it.
        if mode == "shadow" and str(row.get("refusal") or ""):
            return _stop(REFUSED, f"the node's gate would refuse it: {row['refusal']}", proposal=row)
        return _go(
            str(row.get("session_key") or ""),
            proposal=row,
            would={"hash": str(row.get("hash") or ""), "note": args["reason"][:300], "by": who.actor},
        )

    async def do_approve(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        row = look.seen["proposal"]
        answer = await self.stack.post(
            args["node"],
            f"/v1/remediations/{args['proposal']}/approve",
            {"hash": str(row.get("hash") or ""), "note": args["reason"][:300], "by": who.actor},
        )
        return f"approved as read: {len(row.get('steps') or [])} step(s) are the node's to run", answer

    async def look_reject(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        row = await self._look_parked(args)
        if isinstance(row, Look):
            return row
        return _go(str(row.get("session_key") or ""), would={"by": who.actor}, proposal=row)

    async def do_reject(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.post(args["node"], f"/v1/remediations/{args['proposal']}/reject", {"by": who.actor})
        return f"refused: {args['reason'][:160]}", answer

    async def _look_suggestion(self, args: dict[str, Any], who: Principal) -> Look:
        node = self._node(args["node"])
        row = await self._suggestion(node, str(args["suggestion"]))
        if row is None:
            return _stop(MOOT, f"node {node!r} has no open suggestion {args['suggestion']!r}")
        return _go(str(row.get("session") or ""), suggestion=row, would={"by": who.actor})

    async def look_remember(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        return await self._look_suggestion(args, who)

    async def do_remember(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.post(
            args["node"], f"/v1/memory/suggestions/{args['suggestion']}/accept", {"by": who.actor}
        )
        return f"adopted into memory: {str(answer.get('line') or '')[:120]}", answer

    async def look_forget(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        return await self._look_suggestion(args, who)

    async def do_forget(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.post(
            args["node"], f"/v1/memory/suggestions/{args['suggestion']}/dismiss", {"by": who.actor}
        )
        return f"dropped the memory line: {args['reason'][:160]}", answer

    async def look_write_skill(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        node = self._node(args["node"])
        if not SKILL_NAME.fullmatch(args["name"]):
            return _stop(REFUSED, "a runbook's name is lowercase letters, digits, dash, underscore or slash")
        library = await self.stack.get(node, "/v1/skills")
        exists = any(str(row.get("name")) == args["name"] for row in library or [])
        return _go(
            would={"name": args["name"], "bytes": len(args["content"].encode("utf-8"))},
            exists=exists,
        )

    async def do_write_skill(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.put(
            args["node"], f"/v1/skills/{args['name']}", {"content": args["content"], "by": who.actor}
        )
        return f"{'rewrote' if look.seen.get('exists') else 'wrote'} the runbook {args['name']}", answer

    async def look_forget_skill(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        node = self._node(args["node"])
        if not await self._skill(node, args["name"]):
            return _stop(MOOT, f"node {node!r} has no runbook {args['name']!r}")
        return _go(would={"name": args["name"]})

    async def do_forget_skill(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.delete(args["node"], f"/v1/skills/{args['name']}")
        return f"deleted the runbook {args['name']}", answer

    async def look_review_skill(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        node = self._node(args["node"])
        if not await self._skill(node, args["name"]):
            return _stop(MOOT, f"node {node!r} has no runbook {args['name']!r}")
        if args["verdict"] != "reviewed" and not await self._skill(node, f"{args['name']}/proposal"):
            return _stop(MOOT, f"the runbook {args['name']!r} has no consolidation proposal to {args['verdict']}")
        return _go(would={"name": args["name"], "verdict": args["verdict"]})

    async def do_review_skill(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        suffix = "review" if args["verdict"] == "reviewed" else f"proposal/{args['verdict']}"
        answer = await self.stack.post(args["node"], f"/v1/skills/{args['name']}/{suffix}", {"by": who.actor})
        return f"marked {args['name']} {args['verdict']}", answer

    async def look_follow_up(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        self._node(args["node"])
        run = await self._run(args["node"], args["session"])
        if run is None:
            return _stop(MOOT, f"node {args['node']!r} has no investigation {args['session']!r}")
        if not run.get("finished_at"):
            return _stop(MOOT, "that investigation is still going: there is nothing to continue", run=_summary_of(run))
        return _go(args["session"], run=_summary_of(run), would={"message": args["message"]})

    async def do_follow_up(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.post(
            args["node"], f"/sessions/{args['session']}/continue", {"message": args["message"]}
        )
        return "asked: the turn is running; read the report from the node when it answers", answer

    async def _look_run_in(self, args: dict[str, Any], who: Principal, wanted: str, doing: str) -> Look:
        self._node(args["node"])
        run = await self._run(args["node"], args["session"])
        if run is None:
            return _stop(MOOT, f"node {args['node']!r} has no investigation {args['session']!r}")
        if str(run.get("status")) != wanted:
            return _stop(
                MOOT, f"that investigation is {run.get('status')}, so there is nothing to {doing}", run=_summary_of(run)
            )
        return _go(args["session"], would={doing: args["session"], "by": who.actor}, run=_summary_of(run))

    async def look_retry_run(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        return await self._look_run_in(args, who, "failed", "retry")

    async def do_retry_run(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.post(args["node"], f"/v1/runs/{args['session']}/retry", {"by": who.actor})
        return f"retrying (attempt {answer.get('attempt')})", answer

    async def look_stop_run(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        return await self._look_run_in(args, who, "running", "stop")

    async def do_stop_run(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.post(args["node"], f"/sessions/{args['session']}/stop")
        return "stopping", answer

    async def look_handoff(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        self._node(args["node"])
        run = await self._run(args["node"], args["session"])
        if run is None:
            return _stop(MOOT, f"node {args['node']!r} has no run {args['session']!r}")
        meta = run.get("meta") or {}
        if not run.get("finished_at"):
            return _stop(MOOT, "that run is still going", run=_summary_of(run))
        if meta.get("handed_off_at"):
            return _stop(MOOT, "that plan was already handed off", run=_summary_of(run))
        return _go(args["session"], would={"handoff": args["session"], "by": who.actor}, run=_summary_of(run))

    async def do_handoff(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.post(args["node"], f"/v1/runs/{args['session']}/handoff", {"by": who.actor})
        return "handed off", answer

    def _route_body(self, args: dict[str, Any], who: Principal, *, dry_run: bool) -> dict[str, Any]:
        body: dict[str, Any] = {
            "find": args["find"],
            "replace": args.get("replace", ""),
            "by": who.actor,
            "reason": args["reason"],
            "dry_run": dry_run,
        }
        if args.get("source"):
            body["sample"] = {"source": args["source"], "payload": _payload_of(args)}
        return body

    async def look_propose_route(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        if off := self._switched_off("relay"):
            return _stop(REFUSED, off)
        if not self.settings.signal_url:
            return _stop(
                REFUSED, "this door has no signal door (HOOKSTACK_SIGNAL_URL): a proposal could not reach a person"
            )
        try:
            # The pipe validates, and keeps nothing: what would be on the card.
            seen = await self.stack.post(
                "relay", "/config/proposals", self._route_body(args, who, dry_run=True), admin=True
            )
        except Far as far:
            if far.status == 409:  # a person put this exact change back
                return _stop(MOOT, far.detail)
            raise  # refused, in the pipe's own words: `Door.call` records it
        would = {key: seen.get(key) for key in ("diff", "changes", "digest", "appliable", "sample") if key in seen}
        return _go(would=would, applies="a person's press on the card, and no operation")

    async def do_propose_route(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        filed = await self.stack.post(
            "relay", "/config/proposals", self._route_body(args, who, dry_run=False), admin=True
        )
        sent = await self.stack.signal(
            signals.route_proposal(who.actor, filed=filed, why=str(args["reason"]), board=self.settings.board_url)
        )
        how = (
            "the card carries Apply and Put it back, and a person presses them"
            if filed.get("appliable")
            else "this pipe applies none from a card, so the card tells a person to edit the file"
        )
        return (
            f"proposed as #{filed.get('id')} and sent to people as event {sent.get('event_id')}: {how}",
            {"proposal": filed.get("id"), "digest": filed.get("digest"), "event_id": sent.get("event_id")},
        )

    async def _offer(self, args: dict[str, Any]) -> dict[str, Any] | None:
        """One investigation as the node is offering it NOW, or None when it is not on offer."""
        node = self._node(args["node"])
        listing = await self.stack.get(node, "/v1/offers")
        return next((row for row in listing.get("offers") or [] if row.get("session") == args["session"]), None)

    async def look_take_investigation(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        offer = await self._offer(args)
        if offer is None:
            return _stop(MOOT, f"node {args['node']!r} is offering no investigation {args['session']!r}")
        if offer.get("taken_by") not in ("", None, who.actor):
            return _stop(MOOT, f"{offer['taken_by']} has taken that investigation", offer=offer)
        return _go(args["session"], would={"by": who.actor}, offer=offer)

    async def do_take_investigation(
        self, args: dict[str, Any], who: Principal, look: Look
    ) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.post(args["node"], f"/v1/runs/{args['session']}/take", {"by": who.actor})
        return (
            "taken: the brief is in `result`. Look with what you have, then report_investigation — "
            "the node's own clock ends the run if you do not",
            answer,
        )

    async def look_report_investigation(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        content, failure = str(args.get("content") or ""), str(args.get("failure") or "")
        if bool(content) == bool(failure):
            return _stop(REFUSED, "give the report as `content`, or `failure` with why there is none: one of the two")
        offer = await self._offer(args)
        if offer is None:
            return _stop(MOOT, f"node {args['node']!r} is offering no investigation {args['session']!r}")
        if offer.get("taken_by") != who.actor:
            holder = offer.get("taken_by") or "nobody"
            return _stop(MOOT, f"{holder} has taken that investigation: take_investigation first", offer=offer)
        spend = {key: args[key] for key in ("cost_usd", "tokens", "seconds") if args.get(key) is not None}
        would: dict[str, Any] = {"by": who.actor, "spend": spend}
        # At shadow this row is the only place the report lands: a second
        # opinion for whoever reads the record, capped to what a row should hold.
        would.update({"failure": failure} if failure else {"text": content[:4000], "chars": len(content)})
        return _go(args["session"], would=would, offer=offer)

    async def do_report_investigation(
        self, args: dict[str, Any], who: Principal, look: Look
    ) -> tuple[str, dict[str, Any]]:
        body: dict[str, Any] = {"by": who.actor, "spend": look.would["spend"]}
        body.update({"failure": args["failure"]} if args.get("failure") else {"text": args["content"]})
        answer = await self.stack.post(args["node"], f"/v1/runs/{args['session']}/report", body)
        if args.get("failure"):
            return "given back: the run fails with your sentence, where a person will see it", answer
        return (
            "reported: filed as unaudited — your word, opening with your name. No line of it acts on the node; "
            "what you want done, do with the operation that does it",
            answer,
        )

    async def _look_held(self, args: dict[str, Any], who: Principal, move: str) -> Look:
        """One held card as the pipe has it NOW, and whether this caller may move it."""
        if off := self._switched_off("relay"):
            return _stop(REFUSED, off)
        kind, _where, ident = work.parse_key(str(args["key"]))
        if kind != "card_held" or not ident.isdigit():
            return _stop(MOOT, f"{args['key']!r} is not a card waiting on a hold; list_work shows which are")
        try:
            chain = await self.stack.get("relay", f"/trace/{ident}")
        except Far as far:
            if far.status != 404:
                raise
            chain = {}
        hops = [chain.get("origin") or {}, *(chain.get("returns") or [])]
        card: dict[str, Any] = next((hop for hop in hops if str(hop.get("id")) == ident), {})
        now = time.time()
        held = [d for d in card.get("deliveries") or [] if d.get("status") == "queued" and work.held_until(d) > now]
        if not held:
            return _stop(MOOT, "that card is not waiting any more: it went out, or somebody sent or withheld it")
        other = next((str(d["held_by"]) for d in held if d.get("held_by") not in ("", None, who.actor)), "")
        if other and who.kind == AGENT:
            return _stop(MOOT, f"{other} has that card: it is theirs to release or withhold")
        would: dict[str, Any] = {"event_id": int(ident), "move": move, "by": who.actor, "reason": args["reason"]}
        if move == "take" and args.get("minutes"):
            would["minutes"] = int(args["minutes"])
        return _go(
            would=would,
            card={"title": card.get("title"), "channels": [str(d.get("channel")) for d in held]},
            until=round(min(work.held_until(d) for d in held), 3),
        )

    async def _move_held(self, look: Look) -> dict[str, Any]:
        """The pipe's own hold door; what it answers is how many cards moved, and until when."""
        return dict(await self.stack.post("relay", "/holds", look.would, admin=True))

    async def look_hold_card(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        return await self._look_held(args, who, "take")

    async def do_hold_card(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self._move_held(look)
        left = max(1, round((float(answer.get("until") or 0) - time.time()) / 60))
        return (
            f"held: the pipe sends it in about {left} min whatever you do — settle the item, then release_card, "
            "or withhold_card with the reason",
            answer,
        )

    async def look_release_card(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        return await self._look_held(args, who, "release")

    async def do_release_card(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        return "released: the card goes to people now", await self._move_held(look)

    async def look_withhold_card(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        return await self._look_held(args, who, "withhold")

    async def do_withhold_card(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self._move_held(look)
        return (
            f"withheld from {answer.get('deliveries')} channel(s): it is on the board with your reason, "
            "and a person who disagrees sends it",
            answer,
        )

    async def look_hand_over(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        key = str(args["key"])
        work.parse_key(key)
        queue = await work.derive(self.stack, self.settings)
        item = next((row for row in queue["items"] if row["key"] == key), None)
        if item is None:
            return _stop(MOOT, f"{key!r} is not in the queue now — settled, or gone", problems=queue["problems"])
        return _go(
            await self._origin_of(str(item["refs"].get("trace") or "")),
            item=item,
            would={"to": "people, through the pipe", "reason": args["reason"]},
        )

    async def do_hand_over(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        item = look.seen["item"]
        answer = await self.stack.signal(
            signals.hand_over(
                who.actor,
                title=str(item.get("title") or item["key"]),
                what=str(item["why"]).rstrip("."),
                why=str(args["reason"]),
                since=float(item["since"]),
                key=str(item["key"]),
                correlation_id=str(look.ref or ""),
                board=self.settings.board_url,
            )
        )
        await self.store.hand_over(
            actor=who.actor,
            key=str(item["key"]),
            reason=args["reason"],
            event_id=answer.get("event_id"),
            outcome="sent",
            at=time.time(),
        )
        if item["kind"] == "card_held":
            # Handing a held card to people is letting it go: they get the card
            # itself now, beside the reason. The clock sends it anyway if the
            # pipe does not hear this.
            hold = {
                "event_id": int(item["refs"]["trace"]),
                "by": who.actor,
                "move": "release",
                "reason": args["reason"],
            }
            with contextlib.suppress(Far, ValueError):
                await self.stack.post("relay", "/holds", hold, admin=True)
        return f"handed to people as event {answer.get('event_id')}: the pipe carries it from here", answer

    async def look_wake(self, args: dict[str, Any], who: Principal, mode: str) -> Look:
        return _go(
            await self._origin_of(str(args.get("ref") or "")) if args.get("ref") else "",
            would={"title": args["title"], "body": args["body"], "level": args.get("level", "high")},
        )

    async def do_wake(self, args: dict[str, Any], who: Principal, look: Look) -> tuple[str, dict[str, Any]]:
        answer = await self.stack.signal(
            signals.wake(
                who.actor,
                title=str(args["title"]),
                body=str(args["body"]),
                level=str(args.get("level", "high")),
                correlation_id=str(look.ref or ""),
                board=self.settings.board_url,
            )
        )
        return f"sent to people as event {answer.get('event_id')}", answer


def _payload_of(args: dict[str, Any]) -> Any:
    """The sample payload an argument carried as JSON; an empty object when none was given."""
    try:
        return json.loads(str(args.get("payload") or "{}"))
    except ValueError:
        raise ValueError("payload must be JSON: the sample as its sender would post it") from None


def _answer(outcome: str, name: str, result: Any, *, applied: bool = False) -> dict[str, Any]:
    """A read's or a claim's envelope. A write's is built in `Door.call`, with
    its rung and its record row beside it."""
    return {"op": name, "outcome": outcome, "applied": applied, "result": result}


def _person(actor: Any) -> bool:
    """Whether this word was a person's: named or not, and neither an agent's nor a patrol's.

    Asked only of a ruling, a label or an approval that EXISTS. The empty name
    is a person's — it is what every ruling was before a name was recorded with
    one, and still is for a press on the investigator's own console — so the
    first version of this test, which read "" as "nobody", offered an agent a
    person's unnamed word to overrule. The node would have refused (409); the
    answer here would have said `refused` where it owed `moot`.
    """
    text = str(actor or "")
    return not text.startswith("agent:") and not text.startswith("patrol:")


def _summary_of(run: dict[str, Any]) -> dict[str, Any]:
    """A run without its transcript: what a reader of an answer needs beside the verdict."""
    keys = (
        "session_key",
        "status",
        "created_at",
        "finished_at",
        "cost_usd",
        "model",
        "ruling",
        "ruled_by",
        "ruled_at",
        "inferred",
        "ruled_by_agent",
        "return_status",
        "synthetic",
    )
    out: dict[str, Any] = {key: run.get(key) for key in keys if key in run}
    meta = run.get("meta") or {}
    out["title"] = meta.get("title") or run.get("title") or ""
    for key in ("source", "recovered_at", "handed_off_at", "remediation_proposal"):
        if meta.get(key) is not None:
            out[key] = meta[key]
    out["turns"] = len(run.get("turns") or [])
    return out


def _sessions_in(trace: dict[str, Any]) -> list[str]:
    """Every investigation a chain names, from identifiers alone: the fields and
    the processed-event meta its own hops carry."""
    found: list[str] = []
    hops: list[dict[str, Any]] = [trace.get("origin") or {}, *(trace.get("returns") or [])]
    for event in hops:
        raw_fields = event.get("fields")
        fields: dict[str, Any] = raw_fields if isinstance(raw_fields, dict) else {}
        raw_payload = event.get("payload")
        payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
        raw_meta = payload.get("meta")
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        for candidate in (fields.get("session"), fields.get("session_key"), meta.get("session_key")):
            text = str(candidate or "")
            if text and text not in found:
                found.append(text)
    return found


def _can_settle(out: dict[str, Any], kind: str, who: Principal) -> dict[str, str]:
    """Which operations would settle what the brief found, at this caller's rungs."""
    can = work.abilities({"kind": kind}, who)
    if kind in ("card_waiting", "work_blocked"):
        proposal = out.get("proposal") or {}
        for name, grant, found in (
            ("rule_judgement", "rule", out.get("judgement") is not None),
            ("label", "rule", out.get("judgement") is not None),
            ("rule_run", "rule", bool(out.get("runs"))),
            ("approve", "approve", proposal.get("status") == "proposed"),
            ("reject", "approve", proposal.get("status") == "proposed"),
            ("follow_up", "investigate", bool(out.get("runs"))),
        ):
            if found and who.mode(grant) != "off":
                can[name] = who.mode(grant)
    return can


def _tally(values: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for value in values:
        out[str(value)] = out.get(str(value), 0) + 1
    return dict(sorted(out.items()))


def _flat(by_key: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    rows = [row for group in by_key.values() for row in group]
    return sorted(rows, key=lambda row: float(row.get("at") or 0), reverse=True)
