---
title: The pipe writes down a press made somewhere other than a card, under the name of whoever made it
status: implemented
date: 2026-11-30
scope: hookrelay
---

## Decision

`POST /actions` (admin token) writes down a press that has already happened
elsewhere — at an investigator's console, or by an agent through the operator's
door — as the two rows a landed card press leaves: the press ledger row, and
the hop in the alert's chain. It forwards nothing and delivers nothing; the
caller did the act and says how it went.

`actor` is taken as written, `agent:<name>` included. Whether a caller may wear
that prefix is the operator's door's to refuse, not the pipe's.

A press by an agent is kept apart from a person's everywhere the pipe reports
one: `/trace` and `/audit` answer `human_actions` and `agent_actions`;
`/attention` answers `presses` (people) and `agent_presses` (agents), and
`agents` beside `people`; the board's fifth stage is named **Answered**, and
its line says who.

A fourth source kind, used by the operator's door: `operator`. What an agent
hands to people enters there as a processed event, signed with a secret the
agent never sees, and takes a route with a higher `priority` and `stop: true`
to the channels people read.

## Why

Until this, the pipe heard of a press in exactly one way: a signed token from a
card button. A person at a console had none, and neither did an agent at the
door — so the board's person stage stayed dark on an approval that had run a
procedure, and the investigator's console was the only place that said who
gave it. The board showing "waiting on a person" for an alert a person had
already answered is the failure shape this repository keeps finding: a value
computed correctly and dropped before it reached where it acts.

The pipe is TOLD a fact by the component that performed it, with the answer the
service gave, rather than asked to perform it. That is what makes the record
honest: the pipe does not decide whether a press was allowed, and it does not
become a second way to approve anything.

**Counted apart, not folded in.** `/attention` holds two numbers the operator
asked for by name — cards that reached a person, presses a person made. An
agent working the queue presses a dozen cards an hour; inside `presses` that
number would move for a reason that is not a person, and the one question the
weekly page exists to answer would be gone.

**A terminal route for hand-overs.** The door has already decided that a
hand-over needs a person. A wildcard route to the judge would judge it — an
alert about an alert — and an escalation route would pay an investigator to
look at a card asking for a credential.

## Consequences

Easy: the audit record of an alert now holds every answer to it, whoever gave
it, and the board's timeline says who. `scripts/audit_export.py` keeps them
apart for the same reason — a reader asking "which person approved this" gets
the agent's presses under their own heading, never in that answer.

The kind set is closed (`actions.OPERATOR_KINDS`): the card kinds plus the
acts a node performs which no card ever carried — `reject`, `retry`,
`rule_condition`, `label`. A kind the pipe does not know is a 400, and the
door's answer then says the press was not written down (`written_down: false`),
never a silent drop.

To watch: a reader that sums presses across both lists has just rebuilt the
number this change took apart. The board draws an agent's press on the chain —
it moved the alert as much as a person's — and never under a person's count.
