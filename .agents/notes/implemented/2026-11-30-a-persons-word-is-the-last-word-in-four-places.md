---
title: A person's word is the last word, held in four places — and an unnamed one is a person's
status: implemented
date: 2026-11-30
scope: stack
---

## Decision

Once an agent can rule, label and approve, a person's word is final for it, and
the rule is held by each service that records a word — not only by the door the
agent knocks on:

- **the operator's door** answers `moot` — "a person already ruled / approved /
  labelled this" — after asking the read doors and before any write is sent;
- **the judge** keeps a person's ruling and an agent's in two columns
  (`mattered`, `agent_mattered`), never merged; `ruled` never counts an agent's,
  and its label door answers 409 to an agent over a person's label;
- **the investigator** answers 409 to an agent's ruling over a person's, and
  counts rulings, labels, approvals and what they were worth apart from people's;
- **the pipe** keeps people's presses and agents' beside one another
  (`human_actions`, `agent_actions`; `/attention`'s `presses` and
  `agent_presses`), never inside one number.

The other way round is not true: an agent's answer may be reconsidered, by an
agent or by a person. A patrol's inference is not a person's word either.

**A word with no name is a person's.** A press on the investigator's own
console, or on the judge's queue, records no actor. That emptiness is what
every ruling was before an agent could give one, and it is final for an agent
exactly as a named person's is.

## Why

Each service already told an agent from a person by the `agent:` prefix — for
the patrol's inferences and for the count of "who answered". What no service
had was a rule about the order, because no agent could write. Holding the rule
at the door alone would have made it a property of one caller's good behaviour:
any other caller holding a service's token could write an agent's word over a
person's, and every ledger would have recorded it as having happened.

The fourth place was a defect, found by reading before the second run of the
stack smoke. The door's test for "a person's word" required a name, so a
person's unnamed ruling — which is what a console press leaves — read as
"nobody's", and the door was ready to offer it to an agent. The investigator
would have refused it (409), so the act could not have happened; but the door
would have answered `refused` where it owed `moot`, and a person reading the
record would have seen an agent try to overrule them. The judge's own guard
was written with the empty name counted as a person's, and the door's was
brought into line with it. Both are tested with an unnamed word.

## Consequences

Easy to explain to whoever holds the leash: an agent cannot overrule you, on
any door, even the ones it was never meant to find.

The cost is four copies of one rule, one per service, each with its own test
(`hookstack/tests/test_writes.py`,
`hookjudge/tests/test_app.py::test_an_agents_label_never_covers_a_persons_even_at_the_services_own_door`,
`hookprobe/tests/test_agent_actors.py`, `hookrelay/tests/test_operator_press.py`)
and the stack smoke, which presses the rule end to end: the door says `moot`
and the investigator's own door says 409 to the same agent in the same run.

To watch: a new write door in any service must take an actor and must apply
the same order. A service that records a decision without one has decided that
nobody's word is final there.
