---
title: The pipe's routing, proposed by an agent and applied only by a person's press
status: proposed
date: 2026-11-30
scope: hookrelay
---

## Decision

*Not built. Written down so that it can be built or dropped on purpose.*

Let an agent with one new grant, `route`, do three things about the pipe's
configuration and no fourth: read it (`GET /config` and `/topology`, through
the door's `read`), dry-run a change against it (`POST /explain`, which
records and delivers nothing), and **propose** a change as a diff. The pipe
applies a proposal only through a person's press on a card that carries the
diff's digest — the way an approve carries the procedure's hash — within the
same 24-hour window, validated-or-nothing, with the previous config kept so
that one more press puts it back.

No operation applies a routing change. Not at `enforce`, not for any role.

## Why

What an operator agent most often finds while working the queue is a routing
fault: a door no route matches, a dead letter caused by a channel that moved, a
card that reached nobody. Today it can retry the dead letter and hand the rest
to a person in a sentence. The fix is usually three lines of config, and the
person has to be found, shown, and typed at.

`PUT /config` is the one door the operator's door deliberately does not offer:
it can rewrite where every alert goes. That stays true under this proposal —
the agent never holds it — and the press that does is bound to exactly what
was read, which is the property the stack already built for procedures.

## Consequences

What it needs, in the order that matters:

- **A new card action kind, rendered everywhere or dropped.** A `config` press
  carries a digest, not the diff; the card has to show the diff itself. Every
  channel type must render it, or the button is withheld for that platform —
  the pipe's existing fail-closed rule for a kind a deployment does not accept.
- **The dry run is the argument.** A proposal without what `POST /explain`
  says it would do is a sentence; with it, the card shows the before and after
  for one sample payload.
- **The grant starts at `shadow` and probably stays there.** In shadow the
  proposal is written to the record and no card is sent, which is what a
  person reads before deciding an agent should be able to wake them about
  routing at all.
- **It is a person's press, so it is final** in the order the stack already
  keeps: an agent cannot propose over a change a person made by hand, and the
  door answers `moot` if it tries.

Until it is built, the door's README names the pipe's configuration under
"what is deliberately not here", and `hand_over` carries the finding.
