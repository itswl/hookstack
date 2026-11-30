---
title: An agent outside the stack as an investigator's runtime — its report is words, and nothing in it acts
status: implemented
date: 2026-11-30
scope: stack
---

## Decision

A node may run on a fifth adapter, `external`, which drives no model. Each
turn is OFFERED: it waits for an agent that works the queue through the
operator's door to take it, look with whatever it has, and report back. The
report lands where a node's own report lands — the run, the pipe's chain, the
card people read.

The agent needs the `report` grant, which no role starts with. It takes an
offered investigation with `take_investigation` and is handed the brief a
model on that node would have been handed; it answers with
`report_investigation`, or gives the turn back with a sentence.

Every result of this adapter is marked `unaudited`, and the node reads that
as one rule: **the report is words for a person, and nothing else.** It opens
by saying who wrote it and that nobody on the node recorded what they ran.

## Why

The investigator was one agent session inside a container on a network with
no route out. The door added a second kind of agent, outside the stack, that
already reads the brief of every item it rules on. For a class of questions it
is the better instrument: it has the operator's own tooling, and it is already
there. And it moves "who is investigating" from a property of a container to a
property of the queue — the move the door made for "who answered".

**What changed between the proposal and the build.** This file was the
proposal until the same day.

- *"The node's read paths and nothing else" is not what bounds it.* The
  proposal put the boundary at what the agent can touch through the door.
  That was never the question: an agent outside the stack looks with its own
  tools, on its own machine, and no door of ours sees any of it. What bounds
  it is what its REPORT can do here — which is why the rule below exists.
- *An unaudited report acts on nothing.* The proposal said such a report
  "should not close a work item on its own". Reading the code that receives a
  report found five ways a line of one acts: it queues a memory (and applies
  it, where that knob is on), files a ruling on a condition with the node's
  own credential, rules another run, parks a procedure for approval, and is
  distilled into a runbook every later run is handed. Each would have been an
  agent holding `report` doing the work of `memory`, `rule` or `approve`. So
  none of them happens, and the agent uses the operation that does the thing.
- *Two obligations of the runtime contract are stated as unmet.* A gate
  before a tool: this node runs no tool on such a turn. An audit record: two
  lines, who took the turn and who answered — that somebody looked, not what
  they ran. The adapter is in the registry to be judged on saying so.
- *The cost is `None`, and the claim is kept beside it.* What the agent says
  it spent is `meta.external.spend`, numbers only, and never reaches the
  budget breaker: the breaker counts what this node paid for.
- *A node on this runtime names no model.* Left at the defaults, every card
  from it said `claude-opus-5` at `api.anthropic.com` about a report written
  somewhere else.
- *Shadow keeps the report.* At shadow the take takes nothing and the report
  reaches nobody: it is a row in the door's own record, a second opinion for
  the person deciding whether an agent's word should be sent as one.

## Consequences

Easy: an agent already at the door investigates what it is best placed to,
and the report arrives as a card like any other, with its author on the
first line.

To watch:

- **The report is exactly as trustworthy as the agent.** Nothing here checks
  that a reading it cites was taken. That is what the first line says, and
  what `shadow` is for.
- **An offer nobody takes fails the run** after
  `HOOKPROBE_EXTERNAL_OFFER_SECONDS` (five minutes), where a person sees it.
  A node on this runtime with no agent at the door is a node that fails every
  investigation, late.
- **An offer does not survive a restart.** The run is continued on the next
  boot and offered again; whoever had taken it finds it on the queue untaken.
- **Offers hold the node's slots.** Raise `HOOKPROBE_MAX_CONCURRENT` for as
  many as should stand at once.
- **Markers in an unaudited report stay in its text.** They are words there.
  A reader that parsed them later would be the bug.

Held by `hookprobe/tests/test_engine_external.py` and
`hookstack/tests/test_investigations.py`.
