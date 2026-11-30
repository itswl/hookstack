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

HAND_OVER, WAKE = "hand-over", "wake"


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
    return card
