---
title: A card waits while an agent holds the item — for a short, recorded window
status: proposed
date: 2026-11-30
scope: stack
---

## Decision

*Not built. Written down so that it can be built or dropped on purpose.*

While an item is taken by an agent (`take_work`) whose grants cover it, the
pipe holds that item's card for a bounded window — no longer than the claim
itself, 30 minutes by default — and sends it the moment the agent answers,
hands it over, releases it, or lets the claim expire. A card that is itself an
agent's (`hand_over`, `wake`) is never held. A held card is on the board as
"an agent has it", with the agent's name, and its release is a row in the
ledger.

## Why

Today an agent working the queue and a person receiving the card race on the
same item. The person is woken for something the agent settles a minute later,
or presses while the agent is pressing — which is harmless (the second press
is `moot`) and noisy. The number this stack exists to move is interruptions,
and an agent at the door currently shortens the backlog without shortening
that number: the card has already gone out by the time the agent reads it.

The door was shipped without this on purpose. Holding a card is holding an
alarm, and the first version of the door had enough new surface without it.

## Consequences

What makes it safe, and what to build first:

- **The window is short and it is the pipe's.** A held card is released by a
  timer the pipe already has, with a ledger row on both ends. An agent that
  dies mid-item costs the person the window and no more.
- **Visible the whole time.** A person looking at the board sees what is held
  and by whom, and can end the hold from the card's place on the board.
- **Never for a hand-over or a wake.** Those are the agent saying it needs a
  person; holding them would be the failure this repository already has a
  page about.
- **Only where the agent can actually settle it.** The hold is offered for an
  item whose settling operations the agent holds at `enforce`; at `shadow`
  the agent records what it would do and the card goes out as it does today.

Until it is built: cards arrive as before, and an agent settles items behind
them.
