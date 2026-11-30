"""Who decided: a person, or an agent that operates this stack.

A copy of `hookrelay/actors.py`, by parsed body (`scripts/assert_copies.py` holds
the copies together). A node cannot import the pipe — each deployable here is
self-contained on purpose — and it needs the same one answer: whether an actor
string names an agent.

It matters in a node in four places, and each is a number or a state that meant
"a person": the worth figures (`rulings_since`), what verifies a work item
(`work.py`), whose decision argues for a higher automation tier
(`automation.stats`), and whose standing verdict outranks a patrol's inference
(`rulings.standing`). Since 2026-11-30 an agent with a token of its own rules,
approves and tends the library through the operator's door (docs/agents.md),
with `agent:<name>` for its actor; every one of those readers leaves the prefix
where a person is meant, so each still says only what it said before.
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
