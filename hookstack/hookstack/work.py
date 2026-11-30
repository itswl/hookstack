"""The queue: everything that is waiting, derived on every call.

Nothing here is stored. Each item is assembled from what its service already
knows — the node's work board, the judge's review queue, the pipe's two feeds —
for the reason the node's own board gives: a second copy is a second thing to
keep true. The price is the same too: an item carries only what the loop
already wrote down, and the moment it is settled the item is gone because its
source says so.

What this adds over reading four boards is the join. One list, one shape, every
item saying WHAT it is, since WHEN, and — for the caller — WHICH operations
would settle it and at what rung. That last part is the agent-first half: an
agent that must work out from a node's JSON which door to knock on gets it
wrong, and an agent told `can: {approve: shadow, hand_over: enforce}` does not.

People keep their place in it. A card that asked a person is an item like any
other, and an agent may answer it or hand it back with the reason; what an
agent may NOT do is make the item disappear without one or the other.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable
from typing import Any

from hookstack import needs
from hookstack.principal import Principal
from hookstack.settings import Settings
from hookstack.stack import Far, Stack

KINDS = (
    "proposal_waiting",
    "run_failed",
    "suggestion_open",
    "run_unruled",
    "disagreement",
    "card_waiting",
    "work_blocked",
    "delivery_dead",
    "card_held",
    "investigation_offered",
)

KIND_WHY: dict[str, str] = {
    "proposal_waiting": "a procedure is parked, waiting to be approved or refused",
    "run_failed": "an investigation failed and nobody has taken it again",
    "suggestion_open": "a memory line is queued, waiting to be adopted or dropped",
    "run_unruled": "a finished investigation nobody has ruled on",
    "disagreement": "the platform and the judge gave different importances, and nobody has ruled",
    "card_waiting": "a card asked a person, and nobody has pressed",
    "work_blocked": "the work run changed nothing and named what it is missing",
    "delivery_dead": "the pipe could not land this delivery; it is in the dead letters",
    "card_held": "a card is waiting a short while before it goes to people, so an agent may settle its item first",
    "investigation_offered": "a node is offering this investigation to an investigator outside it",
}

# Which operations settle which kind of item, and the grant each needs.
SETTLES: dict[str, tuple[tuple[str, str], ...]] = {
    "proposal_waiting": (("approve", "approve"), ("reject", "approve")),
    "run_failed": (("retry_run", "investigate"), ("follow_up", "investigate")),
    "suggestion_open": (("remember", "memory"), ("forget", "memory")),
    "run_unruled": (("rule_run", "rule"),),
    "disagreement": (("label", "rule"), ("rule_judgement", "rule")),
    "card_waiting": (),
    "work_blocked": (),
    "delivery_dead": (("retry_delivery", "deliver"),),
    "card_held": (("hold_card", "hold"), ("release_card", "hold"), ("withhold_card", "hold")),
    "investigation_offered": (("take_investigation", "report"), ("report_investigation", "report")),
}
# Every item can be given to people, and read about, whatever else it takes.
_ALWAYS = (("hand_over", "escalate"),)
_DEAD_SHOWN = 20


def key_of(kind: str, where: str, ident: str) -> str:
    return f"{kind}:{where}:{ident}"


def parse_key(key: str) -> tuple[str, str, str]:
    """`kind:where:ident` — the ident may itself carry colons (a session key)."""
    parts = key.split(":", 2)
    if len(parts) != 3 or parts[0] not in KINDS or not parts[1] or not parts[2]:
        raise ValueError("not an item key: expected kind:where:ident, as list_work gives them")
    return parts[0], parts[1], parts[2]


async def read_or_problem(
    what: Awaitable[Any],
    service: str,
    problems: list[dict[str, Any]],
    *,
    quiet: tuple[int, ...] = (),
) -> Any:
    """One read. A service that cannot be read is a PROBLEM in the answer, never
    a silent absence: a queue that leaves out a node nobody can reach looks
    exactly like a node with nothing waiting."""
    try:
        return await what
    except Far as far:
        if far.status not in quiet:
            problems.append({"service": far.service, "status": far.status, "detail": far.detail})
        return None


def _item(
    kind: str,
    where: str,
    ident: str,
    *,
    title: str,
    since: float,
    refs: dict[str, Any],
    asked: list[str] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "key": key_of(kind, where, ident),
        "kind": kind,
        "why": KIND_WHY[kind],
        "where": where,
        "title": str(title or "")[:160],
        "asked": asked or [],
        "since": round(since, 3),
        "refs": refs,
        **extra,
    }


def _node_items(
    node: str, board: dict[str, Any], proposals: dict[str, Any] | None, now: float, unruled_cap: int
) -> tuple[list[dict[str, Any]], int]:
    items: list[dict[str, Any]] = []
    unruled: list[dict[str, Any]] = []
    by_id = {str(row.get("id") or ""): row for row in (proposals or {}).get("proposals") or []}
    for work in board.get("items") or []:
        title = str(work.get("title") or "")
        sessions = [str(s) for s in work.get("sessions") or []]
        session = ask_session = sessions[-1] if sessions else ""
        for ask in work.get("open") or []:
            kind, ref, ask_session = (
                str(ask.get("kind") or ""),
                str(ask.get("ref") or ""),
                str(ask.get("session") or ""),
            )
            text = [str(ask.get("text") or "")[:160]] if ask.get("text") else []
            if kind == "approve" and ref:
                row = by_id.get(ref) or {}
                # Only a row that is still parked: the board can be a moment behind.
                if row and row.get("status") != "proposed":
                    continue
                items.append(
                    _item(
                        "proposal_waiting",
                        node,
                        ref,
                        title=title,
                        since=float(row.get("created_at") or work.get("updated_at") or now),
                        refs={
                            "proposal": ref,
                            "session": str(row.get("session_key") or ask_session),
                            "trace": ask_session,
                        },
                        asked=text,
                        refusal=str(row.get("refusal") or ""),
                    )
                )
            elif kind == "memory" and ref:
                items.append(
                    _item(
                        "suggestion_open",
                        node,
                        ref,
                        title=title,
                        since=float(work.get("first_result_at") or work.get("updated_at") or now),
                        refs={"suggestion": ref, "session": ask_session, "trace": ask_session},
                        asked=text,
                    )
                )
            elif kind == "ruling" and ref:
                unruled.append(
                    _item(
                        "run_unruled",
                        node,
                        ref,
                        title=title,
                        since=float(work.get("first_result_at") or work.get("updated_at") or now),
                        refs={"session": ref, "trace": ref},
                        asked=text,
                        # What the report cost, because that is the question.
                        cost_usd=round(float(work.get("cost_usd") or 0), 6),
                        turns=int(work.get("turns") or 0),
                    )
                )
        if work.get("state") == "needs_human" and session:
            items.append(
                _item(
                    "run_failed",
                    node,
                    session,
                    title=title,
                    since=float(work.get("updated_at") or now),
                    refs={"session": session, "trace": session},
                )
            )
    # The freshest first: a report from this morning is the one a ruling on is
    # worth most, and the cap exists because hundreds are unruled on an
    # unattended deployment and none of them blocks anything.
    unruled.sort(key=lambda item: item["since"], reverse=True)
    return items + unruled[:unruled_cap], max(0, len(unruled) - unruled_cap)


def _pipe_items(figures: dict[str, Any], status: dict[str, Any] | None, now: float) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in figures.get("waiting") or []:
        chain = str(row.get("chain") or "")
        if not chain:
            continue
        blocked = bool(row.get("blocked"))
        items.append(
            _item(
                "work_blocked" if blocked else "card_waiting",
                "relay",
                chain,
                title=str(row.get("title") or ""),
                since=float(row.get("since") or now),
                refs={"trace": f"hr-{chain}"},
                asked=[str(a) for a in row.get("asked") or []],
                on=[str(c) for c in row.get("on") or []],
            )
        )
    for event in (status or {}).get("recent") or []:
        # A card waiting on the pipe's hold (`Config.hold` there). One item for
        # the event, whichever channels it waits on, with the moment the pipe
        # sends it whatever anybody does.
        held = [d for d in event.get("deliveries") or [] if d.get("status") == "queued" and held_until(d) > now]
        if held:
            items.append(
                _item(
                    "card_held",
                    "relay",
                    str(event.get("id")),
                    title=str(event.get("title") or ""),
                    since=float(event.get("received_at") or now),
                    refs={"trace": str(event.get("id"))},
                    asked=[str(d.get("channel")) for d in held],
                    until=round(min(held_until(d) for d in held), 3),
                    held_by=next((str(d["held_by"]) for d in held if d.get("held_by")), ""),
                )
            )
    shown = 0
    for event in (status or {}).get("recent") or []:
        for delivery in event.get("deliveries") or []:
            if delivery.get("status") != "dead" or shown >= _DEAD_SHOWN:
                continue
            shown += 1
            ident = str(delivery.get("id") or "")
            items.append(
                _item(
                    "delivery_dead",
                    "relay",
                    ident,
                    title=str(event.get("title") or ""),
                    since=float(delivery.get("sent_at") or event.get("received_at") or now),
                    refs={
                        "delivery": int(delivery["id"]) if str(delivery["id"]).isdigit() else ident,
                        "trace": str(event.get("id")),
                    },
                    asked=[f"{delivery.get('channel')}: {str(delivery.get('last_error') or '')[:160]}"],
                )
            )
    return items


def held_until(delivery: dict[str, Any]) -> float:
    """When the pipe sends a delivery that is waiting on a hold; 0 when it is not waiting on one."""
    try:
        return float(delivery.get("held_until") or 0)
    except (TypeError, ValueError):
        return 0.0


async def gather(stack: Stack) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Read every service at once. What could not be read is in `problems`."""
    problems: list[dict[str, Any]] = []
    # Where there is no judge there is no review queue: an empty answer, and
    # never a read that fails into `problems` on every call.
    review: Awaitable[Any] = (
        read_or_problem(stack.get("judge", "/disagreements", {"limit": 50}), "judge", problems)
        if stack.knows("judge")
        else asyncio.sleep(0, result=None)
    )
    relay, judge, *boards = await asyncio.gather(
        asyncio.gather(
            read_or_problem(stack.get("relay", "/timeline", {"limit": 100}), "relay", problems),
            read_or_problem(stack.get("relay", "/status", {"limit": 400}), "relay", problems),
        ),
        review,
        *(
            asyncio.gather(
                read_or_problem(stack.get(node, "/v1/work", {"limit": 200}), node, problems),
                read_or_problem(stack.get(node, "/v1/remediations"), node, problems),
                # What the node offers to an investigator outside it. A node
                # built before that door existed has none, and says 404.
                read_or_problem(stack.get(node, "/v1/offers"), node, problems, quiet=(404,)),
            )
            for node in stack.nodes()
        ),
    )
    out: dict[str, Any] = {
        "relay": {"timeline": relay[0], "status": relay[1]},
        "judge": {"queue": judge.get("queue") or [] if isinstance(judge, dict) else []},
    }
    for node, (board, proposals, offered) in zip(stack.nodes(), boards, strict=True):
        out[node] = {"board": board, "proposals": proposals, "offers": (offered or {}).get("offers") or []}
    # A node read twice says its trouble once.
    return out, list({(p["service"], p["status"], p["detail"]): p for p in problems}.values())


async def derive(
    stack: Stack,
    settings: Settings,
    *,
    now: float | None = None,
    hours: float = 24.0,
) -> dict[str, Any]:
    """The queue, whole: items, a count per kind, and what could not be read."""
    now = time.time() if now is None else now
    data, problems = await gather(stack)
    items: list[dict[str, Any]] = []
    unruled_more = 0
    figures: dict[str, Any] = {}
    for node in stack.nodes():
        got = data.get(node)
        if not isinstance(got, dict):
            continue
        found, more = _node_items(node, got["board"] or {}, got["proposals"], now, settings.unruled_cap)
        items += found
        unruled_more += more
        for offer in got["offers"]:
            session = str(offer.get("session") or "")
            waits: dict[str, Any] = {"until": float(offer["until"])} if offer.get("until") else {}
            items.append(
                _item(
                    "investigation_offered",
                    node,
                    session,
                    title=str(offer.get("title") or session),
                    since=float(offer.get("since") or now),
                    refs={"session": session, "trace": session},
                    taken_by=str(offer.get("taken_by") or ""),
                    # While nobody has taken it the offer has a clock, and it
                    # is read first, beside a card that is waiting.
                    **waits,
                )
            )
    for row in data["judge"]["queue"] or []:
        ident = str(row.get("id") or "")
        if ident:
            items.append(
                _item(
                    "disagreement",
                    "judge",
                    ident,
                    title=str(row.get("title") or ""),
                    since=float(row.get("received_at") or now),
                    refs={"judgement": int(ident), "trace": str(row.get("correlation_id") or "")},
                    asked=[f"platform said {row.get('level')}, the judge said {row.get('importance')}"],
                )
            )
    relay = data["relay"]
    if relay["timeline"] is not None:
        figures = needs.analyse(relay["timeline"], relay["status"] or {}, now=now, hours=hours)
        items += _pipe_items(figures, relay["status"], now)
    counts = {kind: 0 for kind in KINDS}
    for item in items:
        counts[item["kind"]] += 1
    counts["run_unruled"] += unruled_more
    # By how long each has waited, which is a priority — after what has a clock
    # on it: a held card goes out on its own in minutes, so the one closest to
    # going is the first thing to read.
    items.sort(key=lambda item: (0, item["until"]) if "until" in item else (1, item["since"]))
    return {
        "items": items,
        "counts": counts,
        "figures": figures,
        "problems": problems,
        "now": now,
    }


def decorate(
    items: list[dict[str, Any]], claims: dict[str, dict[str, Any]], handed: dict[str, list[dict[str, Any]]]
) -> None:
    """Say on each item who has it and who gave it back. Done in place, from the
    door's own ledger — the one part of an item this door is the source of."""
    for item in items:
        claim = claims.get(item["key"])
        if claim:
            item["taken"] = {"by": claim["actor"], "until": round(float(claim["until"]), 3)}
        earlier = handed.get(item["key"]) or []
        if earlier:
            given = earlier[-1]
            item["handed_over"] = {
                "by": given["actor"],
                "at": round(float(given["at"]), 3),
                "reason": given["reason"],
            }


def abilities(item: dict[str, Any], who: Principal) -> dict[str, str]:
    """Which operations THIS caller could settle the item with, at what rung."""
    can: dict[str, str] = {}
    for op, grant in SETTLES.get(item["kind"], ()) + _ALWAYS:
        mode = who.mode(grant)
        if mode != "off":
            can[op] = mode
    return can
