"""Who decided: a person, or an agent that operates this stack.

A copy of `hookrelay/actors.py`, by parsed body (`scripts/assert_copies.py` holds
the copies together). Each deployable here is self-contained on purpose, and
this one needs the same one answer the pipe, the judge and the node each need:
whether an actor string names an agent.

It is the whole of the separation on this door. A token of its own makes an
agent `agent:<name>` wherever it acts, and no person is ever let that prefix —
which is what lets every service keep meaning "a person" where it says so.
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
