"""Who ruled: a person, or an agent that operates this stack.

A copy of `hookrelay/actors.py`, by parsed body (`scripts/assert_copies.py` holds
the two together). The judge cannot import the pipe — each service here is
self-contained on purpose — and it needs the same one answer: whether an actor
string names an agent.

It matters in this ledger more than anywhere else. `mattered` is the one field
that means a person said so, and `ruled` counts it and `mattered_pct` divides by
it. Since 2026-11-30 an agent may rule an interruption too, through the
operator's door (docs/agents.md); its ruling is written to its own columns and
counted under `agent_ruled`, so those three numbers still answer "how many times
did a person tell us".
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
