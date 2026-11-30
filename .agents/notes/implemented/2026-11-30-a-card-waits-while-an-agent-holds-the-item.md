---
title: A card waits while an agent holds the item — for a short, recorded window
status: implemented
date: 2026-11-30
scope: stack
---

## Decision

Where the pipe's config says so — a `hold` block, off unless written — a card
to the channels people read waits before it is sent. It waits a first, short
window from the moment it is enqueued. Inside that window an agent granted
`hold` at the operator's door, a grant no role starts with, may take the card
for a bounded while longer, let it go now, or withhold it with its reason.

The pipe sends a held card when its window ends, whoever took it and whether
or not they came back. A hold is a delay and never a drop.

A withheld card is not sent by the worker. It stays on the board as
`withheld`, with who and why, beside a button that sends it; it is in the
door's `shift_review` by name; and it is a row in the press ledger on the
alert's own chain.

## Why

An agent working the queue and a person receiving the card raced on the same
item. The person was woken for something the agent settled a minute later.
The number this stack exists to move is interruptions, and an agent at the
door shortened the backlog without shortening that number: the card had gone
out by the time the agent read the item.

**What changed between the proposal and the build.** This file was the
proposal until the same day.

- *The hold starts before anybody takes the item.* The proposal held a card
  "while an item is taken by an agent" — and then noted that the card has
  gone out by the time an agent reads it. Both cannot be true. So the hold is
  the pipe's, decided where the event is enqueued: a first window for nobody
  in particular (`minutes`), and a second bound for whoever takes it
  (`taken_for_minutes`, counted from the card's arrival so that taking again
  cannot move it).
- *It is not tied to `take_work`.* A claim is the door's own ledger and
  touches no service; a hold is the pipe's delivery row. Tying them would
  have made a claim reach into the pipe. Three operations of their own —
  `hold_card`, `release_card`, `withhold_card` — behind a grant of their own.
- *Withholding exists, and is the point.* The proposal only delayed: the card
  always went out. A card that goes out five minutes late about something an
  agent already settled is still an interruption. So an agent may say it need
  not go — with a reason, on the board, where a person overrules it with one
  press.
- *"Never for a hand-over or a wake" is the pipe's rule, not the config's.*
  A card that names its author (`meta.actor`) is never held, whatever the
  block lists: a config can be wrong, and that card is somebody asking for a
  person.
- *The escalation sweep is the net.* Not in the proposal. The sweep asks
  whether a PERSON touched the alert; an agent holding or withholding a card
  is not that, so a deployment that escalates cold alerts still does.
- *Not built: "only where the agent can settle it at `enforce`".* The pipe
  cannot know an agent's other grants, and the door would be guessing which
  operation settles which card. The `hold` grant is the decision; it stands
  at `shadow` first like every other.

## Consequences

Easy: where an agent holds the grant, a card about something it settles in
the window arrives with the answer on it, or does not arrive.

To watch:

- **Every card the block covers is late by the first window when no agent
  acts.** That is the price, paid on every card, and why a deployment with no
  agent at the door should write no `hold`.
- **A wrong withhold is a missed alert.** What bounds it: `critical` does not
  wait unless the config names it; the escalation sweep still escalates; the
  board shows it with a way to send it; the handover brief lists it. What
  does not bound it is anything automatic — somebody has to look.
- **Stopping an agent releases its cards**, and so does taking `hold` away.
  A door that cannot reach the pipe at that moment releases nothing, and the
  clock does.
- **One window per card.** A firing and its recovery each wait their own
  window; an agent that withheld the first sees the second on the queue.

Held by `hookrelay/tests/test_holds.py` and `hookstack/tests/test_holds.py`.
