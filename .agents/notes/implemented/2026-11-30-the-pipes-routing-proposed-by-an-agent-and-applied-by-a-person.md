---
title: The pipe's routing, proposed by an agent and applied only by a person's press
status: implemented
date: 2026-11-30
scope: stack
---

## Decision

An agent holding one grant, `route`, does two things about the pipe's
configuration and no third.

It **reads** it. `get_routing` answers the config as it is on disk with
secrets masked, the graph with the hazards its shape implies, the changes
proposed to it, and — given a sample payload — what that payload does now.

It **proposes** one replacement. `propose_route(find, replace, reason)` is
validated by the pipe exactly as `PUT /config` validates, kept there with who
proposed it and why, and answered with the diff; the door then hands people a
card that carries that diff.

The pipe applies a proposal only through a person's press on that card. Its
two buttons, *Apply* and *Put it back*, are the pipe's own signed single-use
tokens, and each names the proposal and the digest of the config with the
change in it. A press applies onto the config exactly as it stood when the
change was proposed, or does nothing and says so.

No operation applies a routing change. Not at `enforce`, not for any role,
and not for a person through the door.

It is off unless meant, in three places: no role starts with `route`; no
config here offers the `config` card action; and every compose mounts the
config read-only, where the card carries no button and tells a person to edit
the file.

## Why

What an operator agent most often finds while working the queue is a routing
fault: a door no route matches, a dead letter caused by a channel that moved,
a card that reached nobody. It could retry the dead letter and hand the rest
to a person in a sentence. The fix is usually three lines of config, and the
person had to be found, shown, and typed at.

`PUT /config` is the one door the operator's door deliberately does not
offer: it can rewrite where every alert goes. That is still true. The agent
never holds it, and the press that changes the file is bound to exactly what
was read — the property the stack already built for procedures.

**Why the weight is in the pipe.** The door is the component an agent talks
to, and nothing in it writes the config: its suite asserts the absence, by
name of every door of the pipe that could. The component that writes listens
only to a button it signed for a card a person read. And the diff is computed
by the component that applies it, so what is read and what is applied are one
computation rather than two that agree.

**What changed between the proposal and the build.** This file was the
proposal until the same day; these are the places it was wrong or silent.

- *One replacement, not a diff.* `find` names exactly one place in the file
  and `replace` is what goes there. A diff is a format an agent gets subtly
  wrong and a pipe would have to parse; a replacement matches one place or is
  refused, and the pipe writes the diff a person reads.
- *Both buttons on one card, and a press that cannot act spends nothing.*
  The proposal said "one more press puts it back" without saying where that
  button lives. A second card for the undo is skipped by the pipe's own dedup
  window, and a single-use token burnt by a *Put it back* pressed too early
  would leave no way back. So one card carries both, and the pipe asks
  whether a `config` press can act before it spends the token.
- *A read behind a grant.* The proposal read the config "through the door's
  `read`". `read` is open to anyone who can reach the door, and the pipe opens
  `/config` and `/topology` to its admin key only — `/topology` had been on
  the door's open list since it shipped, and answered 502. `get_routing` is
  the door's one read behind a grant, and `/topology` left the open list.
- *Shadow asks the pipe.* At shadow the pipe's own dry run validates the
  change and keeps nothing, so the record holds the real diff and the real
  before and after: what a person would have been sent, before they decide
  an agent may send it.
- *A secret is out of reach.* Not in the proposal at all. `GET /config` masks
  a secret written into the file, so a diff over one would read as no change
  while the press rewrote a credential. A proposal that writes a secret out,
  or reaches into one, is refused.
- *Put back is final for an agent.* The exact change a person applied and put
  back answers `moot` when proposed again. A change made by hand needs no
  rule of its own: a proposal made before it no longer matches the file's
  digest, and is left unapplied.
- *No kept copy of the previous config.* Putting back is the same replacement
  in reverse, checked against the digest the apply left: one mechanism, and
  nothing to keep in step with the file.

## Consequences

Easy: an agent that finds a routing fault says exactly what would fix it, with
a sample showing the difference, and a person's part is reading a diff and
pressing once. The proposal stays on record whether or not anyone presses.

To watch:

- **Offering `card_actions.config` is a decision** that whoever can press a
  card in that chat can change where alerts go. It is absent from every
  config here, and the example config says why beside the commented line.
- **The diff is the pipe's and honest; the reason and the choice of sample
  are the agent's.** A person can be persuaded. That is what the `route`
  grant standing at `shadow` first is for.
- **Any edit retires a waiting proposal**, an unrelated one included: the
  card showed a diff against that file. The press says so and the agent
  proposes again.
- **A change is capped at what a card shows whole** — 30 changed lines. More
  than that needs a person at the file.
- **A proposal lasts as long as the ledger keeps anything.** It holds two
  pieces of the config file, so the retention sweep reaches it like every
  other record — and "a person put this back" is remembered for that long.
- **One file bound into a container** opens for writing and cannot be renamed
  over. The pipe draws no button for a config that is itself a mount; anything
  stranger is found at the press, which answers "not done" with the proposal
  still waiting.

Held by `hookrelay/tests/test_config_proposals.py` — the door's own card
pushed through the real pipeline, and the press that delivery carried —
`hookstack/tests/test_routing.py`, and a statement in the whole-stack smoke.
