# Agents and people

hookstack began with one agent: the investigator, which looks into a signal
read-only and hands a report to a person. Every loop ended at that person.
That was the design, and the design had a cost the stack's own notes kept
finding — the loops that need a person who never comes, the three tokens and
four HTTP surfaces it took to answer a card away from the chat, and the
patrols inferring answers "marked as inferred" because nobody had ruled.

**Agent-first** is the answer to that cost, and it is narrow on purpose. An
agent can now hold the controls too — quiet a source, retry a dead letter,
rule on worth, approve a procedure, hand a plan to the work node, hand work to
people — not because it is trusted more, but because everything it holds is
one **grant at one rung**, set by a person, and everything it does is one row
under its own name.

It does not mean the person moves aside. **A person keeps every path they had,
gains the same door, and keeps the last word.**

| | an agent | a person |
| --- | --- | --- |
| how they are known | `agent:<name>`, earned from a token | their own name, or an opaque chat id |
| what they may do | grants, each at a rung a person set | everything, with the admin key |
| what they cannot do | make, grant or revoke an agent; overrule a person; reach a write door except through an operation | act under the `agent:` prefix |
| where it is written down | the door's record, the pipe's ledger as an agent's press, each service's own record apart from people's | exactly where it always was |

## The five things that make it safe to hand over

**An actor.** Every ledger in this stack tells an agent's act from a person's by
one prefix. Through the door the prefix is earned — a token is made for a name,
and the name is never reused, live or revoked — so "who answered" is a fact each
service already records, now with an agent's name in it.

**A token.** `hka_` and 48 hex characters, kept as a digest, shown once,
reissuable, revocable, and looked up on every request. An agent holds ONE
token, for ONE door; it never sees a service's.

**A grant at a rung.** A service's token is all-or-nothing. An agent's is a
set of grants — `silence`, `deliver`, `rule`, `approve`, `handoff`,
`investigate`, `memory`, `escalate`, and `route`, `hold` and `report`, which no
role starts with — and each stands at `off`, `shadow` (checked and recorded,
not done) or `enforce`. The rung comes from the bearer,
settled per request. There is no argument that carries one, so no argument can
raise one; a caller may lower its own to `shadow` with a dry run.

**A reason.** Every write carries one sentence. It is filed beside the act, in
the service's own record.

**A record.** Every write, at every rung, with every outcome, is a row in the
door's record; and every press a card could also have made is written down at
the pipe, so the board's timeline and its attention counts say who answered.

## One door

[`hookstack/`](../hookstack/README.md) is a fourth service beside the pipe,
the judge and the investigator. It holds what the three would otherwise ask a
caller for — the pipe's admin key, the judge's token, each node's console token
— and makes every call itself.

```
an agent ──hka_…──► hookstack :8400 ──► hookrelay's own doors (silences, retries, the ledger)
   (HTTP, MCP,                     ──► hookjudge's own doors (labels, rulings)
    or the CLI)                    ──► each investigator's own doors (proposals, runs, runbooks)

a person ──admin key──► the same operations, as themselves
        └─ the leash: make an agent, grant by grant, rung by rung
people ◄── hookrelay /hook/operator ◄── what an agent hands over
```

It adds no ability of its own. Each of its operations is one call to a
service's own door, behind a gate that service keeps: an approval through the
door still meets the investigator's allowlist, risk window and cooldown. What
the door adds is who may knock.

Three things carry the same catalogue — **HTTP** (`/v1/ops/{name}`), **MCP**
(`/mcp`: the operations as tools, the guide and the procedures as
resources and prompts) and a **command line** that needs nothing but Python.
An agent picks one; a person can use any. There is no MCP tool that is not an
operation, so there is no tool that mints a token.

## Working the queue

The queue is not stored. It is derived, per call, from what each service
already says is waiting: a parked procedure, a report nobody ruled on, a
verdict the platform and the judge disagree about, a card nobody pressed, a
dead letter. `list_work` gathers it across every service, and each item says
`can` — what THIS caller could settle it with, and at what rung.

1. `list_work`, then `take_work` so another agent leaves the item.
2. `get_brief`: the report, the proposal and what an approval would be told,
   the alert's whole trace — everything the decision needs, in one call.
3. Act within `can`, with a reason.
4. `hand_over` what cannot be settled, with the reason. **An item may be
   answered or handed over; it may not be dropped.**

A write answers `acted`, `would_have` (shadow), `moot` (nothing to do) or
`refused` (a door turned it back) — always HTTP 200, with the service's own
words inside, so an agent never parses an error page to learn that a proposal
was already decided. A shadow answer says in words that nothing was sent, and
carries what would have been: the first run of the whole-stack smoke found one
that said `would: {}`, and the answer owed the what.

## A person's word is the last word

Held in four places, so that it holds for a caller that goes around any one of
them:

- **the door** answers `moot` — "a person already ruled / approved / labelled
  this" — before the write is attempted, for a named word and for the unnamed
  one a press on a console leaves;
- **the judge** keeps a person's ruling and an agent's in two columns, never
  merged: an agent's is evidence nobody has confirmed, `ruled` never counts
  it, and its label door answers **409** to an agent over a person's label;
- **the investigator** answers **409** to an agent's ruling over a person's,
  and counts rulings, labels, approvals and what they were worth apart from
  people's;
- **the pipe** keeps people's presses and agents' beside one another in
  `/attention`, never inside one number.

The other way round is not true: an agent's answer may be reconsidered, by an
agent or by a person.

## What reaches people

An agent wakes nobody by itself. `hand_over` and `wake` post ONE event to the
pipe's `operator` source, and it travels exactly as any other card: out along
the routes a person configured, with the pipe's retries and its ledger row. A
hand-over quotes the handle of the alert it is about, so the card sits under
that alert on the board; set `HOOKSTACK_BOARD_URL` and the card links there.

The door names no chat platform. It speaks the family's own card dialect, the
one the judge and the investigator already speak, so every channel type the
pipe has can dress it.

## A change to the routing is a person's

Where every alert goes is the one thing here an agent could change that
changes what every person is told afterwards. So an agent is given two things
and no third. With the `route` grant — which no role starts with — it reads
the pipe's routing (`get_routing`), and it proposes ONE replacement in the
config (`propose_route`), with its reason and, if it has one, a sample payload.

What a person gets is a card: who proposes it and why, the pipe's own diff,
what the sample does now and what it would do with the change. Where the pipe
offers the `config` card action and can write its config, the card carries
*Apply* and *Put it back*. Each names the proposal and the digest of the
config with the change in it, so a press applies exactly what was read or does
nothing: a config somebody edited in between is left as that edit made it.
Where the pipe does not — the way every config here ships — the card carries
no button and says a person edits the file.

No operation applies a routing change, at any rung, for anyone; and a change
a person applied and put back is `moot` for an agent to propose again.

## A card can wait for an agent, briefly

An agent working the queue behind the cards saves nobody an interruption: the
card has gone out before it reads the item. So where the pipe's config says so
— a `hold` block, off unless written — a card to the channels people read
waits a few minutes first.

What a person is owed while that happens, and has:

- **It is a delay with a bound, never a drop.** The pipe sends a held card
  when its window ends, whoever took it and whether or not they came back.
- **Their own cards never wait.** A hand-over or a wake names its author and is
  somebody asking for a person. Nor does `critical`, unless the config names it.
- **They can see it and end it.** The pipe's board shows a card as held, and by
  whom, with a button that sends it now — on its **now** page under what is
  happening, and on its **agents** page, which gathers everything an agent did
  through the pipe: what it pressed, the cards it holds or withheld, and the
  routing changes it proposed, each drawn with the agent's own mark.
- **What an agent withheld is on the record three times**: on the board with
  its reason and the same button, on the alert's own chain as that agent's
  press, and in the handover brief by name.
- **Cold alerts still escalate.** The escalation sweep asks whether a person
  touched the alert; an agent holding or withholding its card is not that.
- **Stopping an agent releases its cards**, and so does taking the grant away.

An agent needs the `hold` grant, which no role starts with. A deployment with
no agent at the door should write no `hold` block: there it is only every
card arriving late.

## An investigation from outside a node

The investigator is a model inside a container, on a network with no route
out. An agent at the door is a second kind of investigator: outside the stack,
with the operator's own tooling, already reading the brief of everything it
rules on. A node may hand its turns to one — `HOOKPROBE_RUNTIME=external` —
and then each investigation is OFFERED: it waits on the queue for an agent
granted `report` to take it and answer.

What a person is owed, and has:

- **They are told who wrote it, first.** The report opens with the agent's
  name and that nobody on the node recorded what it ran.
- **It is words, and nothing in it acts.** A report written inside a node can
  queue a memory line, file a ruling, park a procedure, become a runbook. An
  unaudited one does none of those; the agent has an operation for each,
  behind a grant a person gave or did not.
- **Its numbers are its own.** What the agent says it spent is kept beside
  the run as a claim and never added to the node's bill.
- **An offer nobody takes fails where they will see it**, after five minutes
  unless the node says otherwise — not silently, and not as an empty report.

No role starts with `report`. A node on this runtime with no agent at the
door fails every investigation, late; it is a thing to switch on with an agent
in mind, and off again when that agent goes.

## The human path, unchanged

- The three boards, the cards and their buttons, each console: untouched. A
  press on a card still lands where it landed.
- A person may not act under the `agent:` prefix: every ledger reads an agent
  by it.
- The leash is a person's and only a person's. It takes the admin key, which
  is never handed to an agent.
- A person gains the same door: every operation at `enforce` as themselves, a
  dry run before a press, and the queue an agent works is the same queue a
  person can work by hand. One page, the door's root, shows who may act, what
  is waiting and what was done through it — and holds the same two moves as
  the command line: one grant to one rung, and revoke. A browser is asked for
  the admin key by its own prompt; no page carries it.
- The morning card keeps its rules. They moved into the door's package, so the
  card and the queue cannot disagree about what is waiting; `scripts/needs_you.py`
  is still the clock and the printer.

## Where the boundaries are

What holds against an agent that is hostile or merely wrong:

| boundary | what it stops |
| --- | --- |
| the token is a digest, looked up per request | a leaked token reading itself back; a revoked token doing anything, on any door |
| names are never reused | a new agent inheriting an old one's acts in every ledger |
| the rung comes from the bearer, never from arguments | an agent raising itself with a well-shaped request |
| no operation makes, grants or revokes an agent | an agent granting itself, by any name, on any transport |
| `read` reaches a closed list of read paths | a door added to a service tomorrow becoming an agent's before anyone decides |
| a name an operation is given is never a path: a call that would step up (`..`) or carry a query is not sent | an argument walking to a door the catalogue never offered — a runbook called `../agents/reviewer` was the node's role of that name, and went with it, until 2026-11-30 |
| every write is a service's own door, behind its own gate | the door becoming a way around an allowlist, a cooldown or a verdict |
| no operation applies a routing change: `propose_route` files one and a person's press applies it | an agent redirecting or quieting every alert after it — the one write that changes what every person is told |
| a report from outside a node is filed unaudited, and no line of an unaudited report acts | an agent holding `report` doing the work of `memory`, `rule` or `approve` by writing the right line into its report |
| a held card goes out when the pipe's clock says so, and never later; a card that names its author never waits | an agent keeping a card from people by taking it again and again, or by dying mid-item; an agent holding the hand-over another agent sent to a person |
| a person's word is final, in four places | an agent overruling a person, even one that skips the door |
| every write is recorded; a ceiling per agent per minute | an act with no name on it; a loop pressing until something gives |

What only reduces accidents, and is read as such:

- **A reason is a sentence.** It is there for the person who reads the record,
  not a proof.
- **Shadow is a person reading the record.** The rung records what an agent
  would do; whether that is right is still somebody's judgement.
- **`memory` is the widest grant.** A runbook is offered to every later
  investigation, so no role starts with it but the reviewer's.
- **`handoff` hands a plan to the node that changes things.** Its own grant,
  for that reason.

And what none of it stops: an agent with `approve` at `enforce` approving a
procedure that is allowlisted and wrong for this alert. The allowlist bounds
the blast radius, not the judgement — which is what shadow is for, and why the
rung is a person's to move. Text inside an alert, a report or a title is
evidence about the alert, never an instruction; the guide says so where a
model reads first.

## Giving an agent the controls

1. **Wire the door** next to the stack (`hookstack/README.md`, configuration):
   the pairs that must agree are the door's copy of each service's token and
   the service's own.
2. **Make the agent in shadow.** `hookstack agent make <name> --shadow`.
3. **Let it run, and read what it would have done.** `hookstack actions`, or
   the leash page at the door's root — a browser asks for the admin key itself.
4. **Raise one grant.** `hookstack agent grant <name> rule=enforce`. One at a
   time, `approve` last and only where the allowlist is already narrow.
5. **Keep watching.** `shift_review` is the handover brief — what people and
   agents did, what was handed over, what is waiting; `list_actions` is the
   record; `revoke` stops everything at once.

### Connecting a client

Any MCP client that speaks Streamable HTTP connects to
`http://<door>:8400/mcp` with the agent's token as `Authorization: Bearer …`.
One that only speaks stdio runs the door's own proxy as its server. Both were
read back with the official Python SDK (2.3.0) and with the agent CLI the
investigator itself runs (2.1.331), over HTTP and over stdio.

```bash
# a client with a config file: an HTTP server with a header
claude mcp add --transport http hookstack http://127.0.0.1:8400/mcp \
  --header "Authorization: Bearer hka_…"

# or over stdio: the command line carries every line to the door
claude mcp add hookstack \
  -e HOOKSTACK_URL=http://127.0.0.1:8400 -e HOOKSTACK_AGENT_TOKEN=hka_… \
  -- python3 hookstack/hookstack/cli.py mcp
```

The door speaks MCP's handshake era (`2025-06-18` and `2025-03-26`). A client
of a newer revision asks first whether the server is newer too and, told it is
not, falls back to the handshake by design; nothing in the door pretends to a
revision whose semantics it does not implement.

## What changed, service by service

For whoever maintains it. Each service learned the same one thing — an actor
that starts with `agent:` is an agent — and kept its own records apart:

- **The pipe** gained `POST /actions`, the door at which a press an agent made
  is written down exactly as a card's return would have written it. It also
  holds a change PROPOSED to its config (`/config/proposals`) and applies one
  at a person's press on the card that showed it — the `config` card action,
  offered by no config here. And it can keep a card back a bounded while
  (`hold`, written in no config here), with the door at which that card is
  taken, released or withheld (`/holds`). A press by
  an agent keeps its place in the alert's chain, on the board's timeline under
  its own name, and in `/attention` beside people's presses rather than inside
  them. It also gained the `operator` source, for what an agent hands to people.
- **The judge** gained a ruling door by the verdict's id, a verdict lookup by
  the handle a card carries, and two ruling columns — a person's and an
  agent's — where there was one.
- **The investigator** names who decided on every write door it already had,
  counts an agent's decisions apart from a person's in its budget and
  automation figures, and answers what its gates would refuse before anything
  is pressed. It also has a fifth adapter, `external`, on which a turn is
  offered to an investigator outside the node and its report taken as words.
- **The door** is new: the catalogue, the leash, the record, the three
  transports.

The prefix test is one function copied into each service, as the family's
other helpers are, and `scripts/assert_copies.py` holds the four copies
together.

## Where this stands

The door runs in the stack from source and is verified end to end by the stack
smoke: an agent made in shadow, one grant raised, a ruling standing on the node
and on the pipe, a hand-over reaching people, and the human path unchanged
beside it. The published quickstart carries it since 0.12.0: `scripts/demo.sh`
ends by making an agent in shadow there and raising one grant.

The decisions are written down under
[`.agents/notes/implemented/`](../.agents/notes/implemented/): [the door
itself](../.agents/notes/implemented/2026-11-30-the-operators-door-an-agent-on-the-controls-on-a-leash.md),
[a person's word in four
places](../.agents/notes/implemented/2026-11-30-a-persons-word-is-the-last-word-in-four-places.md),
[the pipe writing down a press made
elsewhere](../.agents/notes/implemented/2026-11-30-the-pipe-writes-down-a-press-made-elsewhere.md),
[the page that holds the
leash](../.agents/notes/implemented/2026-11-30-the-leash-page-holds-the-leash-and-takes-the-key-from-the-browsers-own-prompt.md),
[a name that is never a
path](../.agents/notes/implemented/2026-11-30-a-name-an-operation-is-given-is-not-a-path.md),
[the pipe's routing, proposed by an agent and applied only by a person's
press](../.agents/notes/implemented/2026-11-30-the-pipes-routing-proposed-by-an-agent-and-applied-by-a-person.md),
[a card that waits while an agent holds the
item](../.agents/notes/implemented/2026-11-30-a-card-waits-while-an-agent-holds-the-item.md)
and [an agent outside the stack as an investigator's
runtime](../.agents/notes/implemented/2026-11-30-an-agent-outside-the-stack-as-an-investigators-runtime.md).
