---
title: The pipe's board answers four questions, and an agent is drawn as one on every board
status: implemented
date: 2026-12-07
scope: stack
---

## Decision

The pipe's board was six pages named after the pipe's parts — alerts,
ledger, deliveries, silences, routing, help. It is now four pages named after
what its reader asks, then help:

- **now** — does anything need me. The one sentence and the day's activity are
  one card. Under it only what a person can act on or should know: what waits
  on a person (a card that asked and nobody pressed, follow-up work that is
  blocked), what broke, what is moving without anyone (handed to a node, a fix
  approved and waiting on its condition, a card an agent is holding), what is
  worth knowing (a card an agent withheld, the pipe's own banners), and the
  latest few. Every list is the alerts page's own rows, drawn by the same
  `analyse()`, so the two pages cannot disagree.
- **alerts** — every alert and everything it led to, as before, without the
  tiles: the filter carries the same counts.
- **agents** — what agents did through this pipe, read from what the pipe
  already holds and nothing new: their presses (`GET /attention`), the cards
  they hold or withheld (the deliveries in `/status`), and the routing changes
  they proposed (`GET /config/proposals`, behind the admin token because a
  change shows the config). What an agent may do is set on the operator's door,
  and the page says so, with a link where `HOOKRELAY_UI_LINKS` names the door
  as `operator=`.
- **system** — deliveries, silences, routing and the ledger, as one group: a
  cell on a phone with the four as a segmented control, a labelled group on a
  desk. A group's label now carries a count on a phone, so the dead letters do
  not disappear into the cell.

Beside it, for every list on the board: one line where the reader left off —
the moment they last left the board, kept in that browser — and the story of
an alert gains the seven stages in words under its title and, at the bottom
where a thumb is, the one move it offers (send what an agent holds or withheld,
or retry what gave up).

Across the family:

- **Marks are not text.** New tokens `--mark-ok/-warn/-bad/-info` fill bars,
  dots and swatches on all three boards (the charts, the stage dots, the
  judge's route split, the investigator's waterfall); `--ok/--warn/--bad` stay
  for text. The light amber and red were ΔE 2.7 apart for a deuteranope.
- **An agent is drawn as one.** `--agent` and the kit's `agentMark()`: an
  `agent:<name>` behind its glyph in its own colour wherever one acted — a
  press, a hold, a proposal, an investigation an agent reported from outside a
  node (the investigator's summary now says `reported_by`).
- **The operator's door page follows the system into dark**, on the same
  values as the boards; its light colours are the ones it had, so its pictures
  stand. Its names are not drawn in the agent colour: every name in its agent
  columns is an agent's, so the colour would tell a reader nothing there.
- The audit tab of an alert's story lists what agents pressed beside what
  people pressed; it listed only people's.

## Why

The operator asked for the boards to be redesigned freely, as the apps they
are on a phone, and approved this design as a prototype first. The six pages
were the pipe's organs, so the first screen of a phone was spent on four
number tiles and a chart before the first alert, and what the agents did was
spread across a delivery status, a press in a chain and an audit line — while
an agent was by then doing real work on the pipe (holding cards, proposing
routing changes). A board a person supervises agents from has to show the
agents' work in one place, as theirs.

Every colour decision was run through the dataviz palette validator rather
than judged by eye; that is how the amber/red defect and a first choice of
agent colour that a full-colour reader could not tell from the "ok" green
(ΔE 10.4, teal) were found and replaced before they shipped.

## Consequences

- **Not done, on purpose: a sidebar on a wide desk, and help moved into the
  settings.** Both were in the prototype. Either changes the tab strip on
  every desktop picture, and five of the investigator's pictures are real
  model runs that cannot be retaken without a model's spend, which is the
  operator's to approve. The tab strip stays the same on all three boards;
  help stays its last tab.
- **The routing change is still applied on its card in the chat.** The board
  shows it, with its diff and reason, and says so. A second apply on the board
  would leave the card's alert chain showing "needs you" forever, because the
  press that settles it is the card's.
- Nothing new is asked of any service: no new route, no new knob. The
  investigator's run summary gained one field (`reported_by`), read from what
  the run already recorded.
- The pictures of the pipe's board, the judge's board and the phones were
  retaken for the new pages; the five real-run investigator pictures were not
  and differ from the new look in the shade of their amber tool bars.
- A deployment whose pipe has no admin token shows the agents page without the
  proposals and says what it needs to show them.
