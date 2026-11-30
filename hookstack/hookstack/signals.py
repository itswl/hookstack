"""What an agent hands to people: a card, in the family's own dialect.

Standard library only, so the pipe's own suite can load this file by path and
push what it builds through the real pipeline
(`hookrelay/tests/test_operator_door.py`): the card an agent hands over is the
one artifact two components make together, and each suite alone proves only
that one of them agrees with itself.

THE DIALECT IS THE PROCESSED-EVENT one (hookrelay/processed.py) — what the
judge and the investigator hand back for the pipe to dress. The door speaks it
for the same reason they do: every channel type already knows how to dress it,
so which chat hears a hand-over stays the pipe's config, and no platform is
named here. Everything a person must read is in `summary`: a webhook dialect
has no thread to put `detail` in.
"""

from __future__ import annotations

import time
from typing import Any

# What the pipe's ledger names this door by (`meta.source`, on the card's footer).
DOOR = "operator-door"

HAND_OVER, WAKE, ROUTE = "hand-over", "wake", "route-proposal"


def hand_over(
    actor: str,
    *,
    title: str,
    what: str,
    why: str,
    since: float,
    key: str,
    correlation_id: str = "",
    board: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """A handed-over item: why it needs a person, and where to answer it."""
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(since)))
    summary = "\n".join(
        (
            f"{actor} handed this over.",
            "",
            f"Why: {why}",
            f"What it is: {what}.",
            f"Since {when} · key {key}",
            "",
            "Answer it where you always do: the board, or the card that asked. The agent has let go of it.",
        )
    )
    return _card(
        title=f"Handed to you · {str(title)[:96]}",
        summary=summary,
        importance="high",
        actor=actor,
        kind=HAND_OVER,
        correlation_id=correlation_id,
        identity={"by": actor, "key": key},
        board=board,
        now=now,
    )


def wake(
    actor: str,
    *,
    title: str,
    body: str,
    level: str = "high",
    correlation_id: str = "",
    board: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """A person woken: one line to decide from, and what made the agent say it."""
    return _card(
        title=str(title)[:160],
        summary=f"{body}\n\n— {actor}, through the operator's door",
        importance=level,
        actor=actor,
        kind=WAKE,
        correlation_id=correlation_id,
        identity={"by": actor},
        board=board,
        now=now,
    )


def _would(answer: dict[str, Any]) -> str:
    """One dry-run answer of the pipe's, as a phrase."""
    if answer.get("outcome") == "routed":
        return "routed to " + ", ".join(str(name) for name in answer.get("channels") or [])
    reason = str(answer.get("skip_code") or "").replace("_", " ")
    return f"{answer.get('outcome')} ({reason})" if reason else str(answer.get("outcome") or "unknown")


def route_proposal(
    actor: str,
    *,
    filed: dict[str, Any],
    why: str,
    board: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """A change to the pipe's routing, proposed: the diff, what it would do, and
    — where this pipe can apply it — the two buttons only a person presses.

    `filed` is the pipe's own answer to the proposal (`POST /config/proposals`):
    the diff is the pipe's, computed from the file, so what a person reads is
    what a press applies. The buttons are DECLARED here and signed by the pipe,
    and each names the proposal and the digest of the config with the change in
    it; the pipe drops them where it does not offer the kind.
    """
    ident, sample = filed.get("id"), filed.get("sample") or {}
    lines = [f"{actor} proposes a change to the pipe's routing. Nothing has changed.", "", f"Why: {why}", ""]
    lines += [str(filed.get("diff") or ""), ""]
    if sample:
        lines += [
            f"A sample through {sample.get('source')}: now {_would(sample.get('before') or {})}; "
            f"with this change {_would(sample.get('after') or {})}.",
            "",
        ]
    declared: list[dict[str, Any]] = []
    if filed.get("appliable"):
        lines.append(
            "Apply puts exactly this change into the config as it stood when it was proposed, and does nothing "
            "if the config was edited since. Put it back undoes it. Both are a person's: no agent can press either."
        )
        ref = {"kind": "config", "proposal": ident, "digest": str(filed.get("digest") or "")}
        declared = [
            {**ref, "text": "Apply", "style": "primary", "move": "apply"},
            {**ref, "text": "Put it back", "move": "revert"},
        ]
    else:
        lines.append(
            "This pipe does not apply a change from a card: its config is mounted read-only, or the `config` card "
            "action is not offered. A person edits the file where it is mounted from; the proposal stays on record."
        )
    return _card(
        title=f"Routing change proposed · #{ident}",
        summary="\n".join(lines),
        importance="medium",
        actor=actor,
        kind=ROUTE,
        correlation_id="",
        identity={"by": actor, "proposal": f"#{ident}"},
        board=board,
        now=now,
        actions=declared,
    )


def _card(
    *,
    title: str,
    summary: str,
    importance: str,
    actor: str,
    kind: str,
    correlation_id: str,
    identity: dict[str, str],
    board: str,
    now: float | None,
    actions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    card: dict[str, Any] = {
        "meta": {
            "alert_name": title,
            "source": DOOR,
            "importance": importance,
            # Who decided, in the stack's one spelling of it: an agent by its
            # actor string, a person by theirs.
            "actor": actor,
            "correlation_id": correlation_id or "",
            "timestamp": time.time() if now is None else now,
        },
        "analysis": {"summary": summary, "event_type": kind},
        "identity": identity,
    }
    if board:
        card["links"] = [{"text": "the board", "url": board}]
    if actions:
        card["actions"] = actions
    return card
