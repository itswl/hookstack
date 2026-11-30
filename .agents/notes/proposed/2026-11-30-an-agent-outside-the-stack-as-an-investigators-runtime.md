---
title: An agent outside the stack as an investigator's runtime — on the door's read paths and nothing else
status: proposed
date: 2026-11-30
scope: hookprobe
---

## Decision

*Not built. Written down so that it can be built or dropped on purpose.*

Let the agent that works the queue through the operator's door also take an
investigation. `take_work` on an item already says it is one agent's; a new
claim, `take_investigation`, would hand that agent the brief — the alert, its
trace, what the node already knows — and the node's read paths through the
same door. The agent's report would come back through a new operation,
`report_investigation`, and land where a node's report lands: the node's own
record as a run with `runtime: external`, the pipe's chain, and the same card.

What such an agent can touch is the node's read paths and nothing else. It
holds an `hka_` token, which writes only through the operations its grants
name — so the boundary is the door itself, not a credential mounted into a
container.

## Why

The investigator is one agent session inside a container on a network with no
route out. The operator's door added a second kind of agent, outside the stack,
and it already reads the brief of every item it rules on. For a class of
questions it is the better instrument: it has the operator's own tooling, and
it is already there.

It also moves "who is investigating" from a property of a container to a
property of the queue — the same move the door made for "who answered".

## Consequences

What it needs before a line is written:

- **A grant for it.** `investigate` today means "ask, retry or stop a node's
  run"; taking one is a wider act and probably a ninth grant, starting at
  `shadow` like the rest.
- **A cost the stack cannot see.** A node prices its own model calls. An
  external agent's bill is outside the budget breaker, so a run it performs
  either carries no cost or one it reports about itself. The worth figures
  must say which.
- **No flight recorder.** Inside a node, every tool call is recorded and the
  posture is measured at startup; outside, there is neither. A report that
  claims a reading nobody took is the failure the investigator's own memory
  is written against, and here only the agent's word says it looked. An
  external run should file its transcript beside its report or be marked as
  unaudited — and an unaudited report should not close a work item on its
  own.

Until it is built, the door's `follow_up`, `retry_run` and `stop_run` are the
whole of what an agent outside the stack can do about an investigation, and
`hand_over` is how a deeper look is asked for.
