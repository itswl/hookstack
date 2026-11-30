# Shift review — the handover

Write the brief whoever comes next will read first. One call gathers it:
`shift_review(hours)`, 24 by default.

Read, in this order:

1. **`problems`** — a service that could not be read. Say it first: everything
   below is partial when a service is missing.
2. **`waiting`** — what is waiting now. Lead with anything handed over
   (`handed_over` on the item): a person is being asked to decide.
3. **`hand_overs`** — what agents gave back, and each reason.
4. **`agents` and `actions`** — what agents did through the pipe's cards and
   through the door; `by_outcome` says how much of it was `acted` against
   `would_have`, `refused` and `moot`. A pass with many refusals is a pass that
   needs a person to look at why.
5. **`people`** — how many cards reached people and how many a person pressed.
   These two numbers are people's alone: nothing an agent did moves them.
6. **`figures`** — what the pipe counts as in flight, ended well and quiet, and
   how many dead letters are waiting.

Write the brief in that order, in five short sections, newest facts first, and
name each item by its title and key. Numbers come from the call; do not estimate
one that is not there, and say "not read" beside any service in `problems`.

If something is urgent and nobody has been told — a dead letter on the route to
people, a hand-over that is hours old — call `wake(title, body)` with the one
thing a person must do now. Once per review at most.
