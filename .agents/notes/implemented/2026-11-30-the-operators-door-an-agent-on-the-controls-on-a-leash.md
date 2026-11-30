---
title: The operator's door — an agent on the controls, on a leash a person holds
status: implemented
date: 2026-11-30
scope: hookstack
---

## Decision

A fourth service, `hookstack/`, is the one door through which an agent outside
the stack operates it. It offers its operations over HTTP, MCP and a command
line, and every one is a call to a door the pipe, the judge or an investigator
already had, behind that service's own gate. The door adds no ability; it adds
who may knock.

What an agent may do is decided by a person, per agent: **grants, each at
one rung** (`off`, `shadow`, `enforce`). The rung is read from the bearer in
one place (`Door.call`) and from no argument. At `shadow` the read doors are
asked, the row is written, and no write door is called.

An agent acts as `agent:<name>`. The name comes from a token made for it —
shown once, kept as a digest, looked up on every request — and is never
reused, live or revoked. The leash (make, reissue, grant, revoke) takes the
admin key, and nothing an agent can reach accepts that key: there is no
operation, tool or path for it.

A person keeps every path they had and gains the same door — each operation at
`enforce` as `operator:<name>`, a dry run before a press. The queue is not
stored: `list_work` derives it, per call, from what each service already says
is waiting, and each item says which operations THIS caller could settle it
with.

## Why

Every loop in this stack ended at a person. That was the design, and the
repository's own notes kept finding what it cost: the loop that needs a person
who never comes, the three tokens and four HTTP surfaces it took to answer a
card away from the chat, and patrols filing answers "marked as inferred"
because nobody had ruled. The investigator was the only agent, and it was the
only thing that could approve a procedure — from inside its own container, on
a token that was all-or-nothing.

**A service, not a feature of each service.** Per-agent credentials could have
been added to the pipe, the judge and the investigator separately. That is
three token stores, three grant models and three revocation paths to keep
meaning the same thing, in three codebases with line ceilings. One door holds
one store and one model, and each service learns only one sentence: an actor
that starts with `agent:` is an agent. `scripts/assert_copies.py` holds the
four copies of that one function together.

**Grants at rungs, not a permission tree.** A service's token is
all-or-nothing, which is why no agent could hold one. The grants name the
kinds of act a person would want to allow separately — quieting,
retrying, ruling, approving, handing a plan to the work node, investigating,
writing runbooks, waking people — and three rungs say how far. `shadow` is
the rung that makes the first hour safe: an agent tries everything its role
has, each write is checked against the real read doors and written down with
its reason, and nothing is done. A person reads that record and raises one
grant at a time.

**The rung comes from the bearer.** An argument that carried a rung would be
an argument that could raise one. `validate` refuses any argument an
operation does not declare, so a request cannot even arrive at `Door.call`
with a `mode` in it; a caller may lower its own to `shadow` with a dry run,
never the other way.

**Answers, not errors.** A refused write is HTTP 200 with `outcome: refused`
and the service's words in `told`. An agent that has to parse a 409 body to
learn that a proposal was already decided gets it wrong, and then retries.
The read doors are asked first, so "already ruled", "already approved", "no
longer parked" cost no write and leave no refused row in the service's own
ledger.

**The queue is derived.** A second copy of "what is waiting" is a second
thing to be wrong, and it would be wrong in the way that matters — an item
settled by a person on a card, still offered to an agent. Each item carries
`can`, because an agent told `can: {approve: shadow, hand_over: enforce}`
does not have to work out from a node's JSON which door to knock on.

**A hand-over is a card.** The door names no chat platform. `hand_over` posts
one event, in the family's processed-event dialect, to the pipe's `operator`
source, and it travels as any card does — the pipe's routes, retries, dead
letters and ledger row — joined to the chain of the alert it is about. The
pipe's own suite pushes that shape through its real pipeline.

**MCP by hand.** The wire is a few JSON-RPC methods over stateless Streamable
HTTP; the official SDK as a server would have been a fifth runtime dependency
and a second auth story. The official CLIENT SDK (2.3.0) and the agent CLI the
investigator runs (2.1.331) both connect to it unchanged, over HTTP and over
the stdio proxy (`hookstack mcp`). One thing that cost a fix: a client of a
newer revision probes `server/discover` with a `MCP-Protocol-Version` header
the door does not speak; the door must answer "no such method" to that and
let the client fall back to `initialize`, not refuse the header.

**One home for "what needs a person".** The morning card's rules moved from
`scripts/needs_you.py` into the package (`hookstack/needs.py`); the script
stays the clock and the printer. The card and the queue can no longer
disagree about what is waiting.

## Consequences

Easy: an agent on a real queue in an evening — made in shadow, read for a
shift, one grant raised. A person's attention goes to the record rather than
to catching an agent in the act.

Held in four places, because a caller can go around any one of them: a
person's word is the last word at the door, at the judge's own door, at the
investigator's own door and in the pipe's counts
([the note](2026-11-30-a-persons-word-is-the-last-word-in-four-places.md)).

What none of it stops: an agent with `approve` at `enforce` approving a
procedure that is allowlisted and wrong for this alert, or handing people a
card whose text is whatever it likes. The allowlist bounds the blast radius,
not the judgement. The card carries the agent's name. Both are in
[docs/containment.md](../../../docs/containment.md), in the second list.

Deliberately not here: a retry (the services are neighbours; a retry hides
what is broken), a queue of the door's own, a pass-through (the `read`
operation reaches a closed list of paths), applying a change to the pipe's
routing — an agent granted `route` reads it and proposes one, and a person's
press applies it
([the note](2026-11-30-the-pipes-routing-proposed-by-an-agent-and-applied-by-a-person.md))
— and an investigator's `regret`, a person's sampling review.

The ceiling that day was 4,750 source lines. It was first set at 4,700 with
the door at 4,453; the page learned to hold the leash the same day, and the
figure was restated once, in the open, in `scripts/assert_weight.py` — which
is where every later move of it is written.

Three things stood here as not done, each with a note under `proposed/`: an
agent outside the stack as an investigator's runtime, a card waiting while an
agent holds the item, and the pipe's own configuration through the door. All
three were built the same day, each with what the building changed written
into its note. The published
quickstart gains the door at the next release, and no agent has yet worked a
live queue through it — the evidence is the stack smoke, end to end, on the
rehearsal.
