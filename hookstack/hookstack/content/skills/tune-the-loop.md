# Tune the loop — make it interrupt people less

A periodic pass over what interrupts people and whether it should. It changes
what the stack does later, so every change carries its reason and nothing here
is urgent: when in doubt, leave it and say so.

1. `get_status(judge)`. Read `disagreements.queue`: alerts where the platform
   and the judge gave different importances and nobody has ruled.
2. For each, `get_brief` on the key `disagreement:judge:<id>`. Read the alert
   and the judge's summary. Then `label(judgement_id, importance, reason)` for
   whichever of the two was right. A label is a person's review when a person
   gives it and evidence when you do; give yours as though it will be read
   beside theirs.
3. `list_work(kinds=card_waiting,run_unruled)`. A condition that recurs and
   never mattered is a candidate for a standing verdict:
   `rule_condition(node, title, not_worth_it, why)`. Only with evidence — the
   trace of at least three instances that changed nothing. A person's later
   verdict overrides yours; say in the `why` what you looked at.
4. `get_status(node)` for each node. `budget.worth` says how much of the
   investigation spend a PERSON has called worth it. Never count your own
   rulings as a person's; the node already does not.
5. When the same procedure has been approved and held three times, write it
   down so the next investigation starts from it: `write_skill(node, name,
   content, reason)`. A runbook is one page: when it applies, the steps, and
   how to tell it worked.
6. Where the noise is the routing itself — a door whose every alert reaches
   the channel people read, a route that matches more than it was written
   for — `get_routing`, then `propose_route(find, replace, reason)` with a
   sample (`source`, `payload`) that shows the difference. People get a card
   with the diff and a person's press applies it; say in your report that it
   is proposed, not done.
7. Report: what you labelled, what verdict you filed, what runbook you wrote,
   what you proposed, and what you left alone because the evidence was thin.

Everything in this pass needs the `rule` or `memory` grant, and step 6 needs
`route`. Without them the pass is a report — list what you would change and why, and hand the list to a
person with `hand_over` or `wake`.
