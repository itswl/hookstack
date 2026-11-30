"""Who acted on an alert: a person, or an agent that operates this stack.

An agent with a token of its own may press what a card offered, through the
operator's door (docs/agents.md), since 2026-11-30. Every press is still one row
in the press ledger and one hop in the alert's chain, and `actor` says who. An
agent is written `agent:<name>` — a prefix the operator's door refuses to let a
person give themselves — and a person is everything else: an opaque IM user id,
a name typed at a console, or nothing.

One home for the prefix in each service, because each service reads a press in
places that mean "a person": the cold-alert sweep and `/attention` here, the
worth figures in the investigator, `mattered` in the judge. Every one of them
keeps meaning a person by leaving the prefix out, which is the whole of what
"people keep their place" costs: a number that said a person was there still
says only that.

The three copies are held together by `scripts/assert_copies.py`, by parsed
body. A fourth reader that needs the answer imports it; it does not re-spell it.
"""

from __future__ import annotations

AGENT_PREFIX = "agent:"


def is_agent(actor: str | None) -> bool:
    """Whether this actor is an agent, by the prefix alone."""
    return str(actor or "").startswith(AGENT_PREFIX)


def agent_name(actor: str | None) -> str:
    """The name inside an agent's actor, or '' for a person or for nobody."""
    text = str(actor or "")
    return text[len(AGENT_PREFIX) :] if text.startswith(AGENT_PREFIX) else ""
