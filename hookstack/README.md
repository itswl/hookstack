# hookstack

The operator's door. **One address, one token, one vocabulary — for an agent
that operates the stack, and for the person who holds the leash on the agents
that do.**

Part of [hookstack](../README.md): the pipe is `hookrelay/`, the brain is
`hookjudge/`, the investigator is `hookprobe/`, each alongside it. Runs on its
own all the same — its gate, Dockerfile and CI workflow are its own.

```
an agent ──hka_…──► hookstack :8400 ──► hookrelay's own doors (silences, retries, the ledger)
   (HTTP, MCP,                     ──► hookjudge's own doors (labels, rulings)
    or the CLI)                    ──► each investigator's own doors (proposals, runs, runbooks)

a person ──admin key──► the same operations, as themselves
        ├─ the leash: make an agent, grant by grant, rung by rung
        └─ GET / : who may act, what is waiting, what was done
people ◄── hookrelay /hook/operator ◄── what an agent hands over
```

Until this service existed, operating the stack meant holding three tokens and
knowing four HTTP surfaces: the only "agent" that could approve a procedure was
whatever already sat inside an investigator's container, and the only way to
tell who answered a card was a platform's opaque id. The door changes who can
hold the controls, and nothing else. Every operation it offers is a call to a
door the service already had; the door adds the three things an agent needs to
hold those controls responsibly:

- **a name.** An agent acts as `agent:<name>` in every ledger this stack keeps.
  The pipe's board, the judge's ledger and the investigator's records already
  told an agent from a person by that prefix; through the door the prefix is
  earned rather than typed.
- **a rung.** A service's token is all-or-nothing. An agent's token is a set
  of grants, each standing at `off`, `shadow` or `enforce`, set by a person and
  lowered — never raised — by the agent.
- **a reason.** Every write carries one sentence, filed beside the act in the
  service's own record.

And one thing it takes away: **nothing an agent does is invisible.** Every
write, at every rung, with every outcome, is a row in the door's record, and
every press a card could also have made is written down at the pipe, so it
appears on the board's timeline under the agent's name.

It stays small: **5,300 source lines is the ceiling** — see [Size](#size). Four
runtime dependencies, chosen to stay four.

## A person keeps everything they had

Agent-first does not mean person-last. Nothing a person could do before the
door existed is removed, moved or made harder:

- The three boards, the cards and their buttons, each console: untouched. A
  press on a card still lands where it landed.
- A person's word is **final**. Where a person has already ruled, approved,
  labelled or refused, the door answers `moot` and says a person already did.
  An agent's answer or a patrol's inference may be reconsidered — by an agent
  or by a person; a person's may not be reconsidered by an agent.
- A person may not act under the `agent:` prefix. Every ledger here reads an
  agent by that prefix, so a person wearing it would be counted as an agent
  forever, and an agent's worth figures would stop meaning anything.
- The leash is a person's and only a person's: no operation, no tool and no
  path through this service makes, grants or revokes an agent. It takes the
  admin key, which is never handed to an agent.
- A person gains the same door: with the admin key every operation runs at
  `enforce` as themselves, `--dry-run` shows what a press would have done
  before they make it, and the queue an agent works is the same queue a person
  can work by hand.

## Five minutes, on the demo stack

```bash
docker compose up -d --build          # the whole family, the door on :8400
alias hs='python3 hookstack/hookstack/cli.py'   # the CLI: standard library only, no install
export HOOKSTACK_ADMIN_TOKEN=demo-admin-secret  # the compose's demo leash key

hs agent make night-shift --shadow    # an agent that may try everything and does nothing
export HOOKSTACK_AGENT_TOKEN=hka_…    # the token, shown once
hs whoami                             # who the door takes you for, and at what rungs
hs work --wait 30                     # what is waiting, across every service
hs brief proposal_waiting:probe:8f2a1c3b9d
hs call approve node=probe proposal=8f2a1c3b9d reason="the report names the full disk"
#   → {"outcome": "would_have", …}: checked and recorded, not done

unset HOOKSTACK_AGENT_TOKEN           # back to the leash key
hs agent grant night-shift approve=enforce
```

Put a real secret in `.env` (`HOOKSTACK_ADMIN_TOKEN`) anywhere the port is
reachable; the compose's values are demo values on purpose, as its card-action
secret is. [Configuration](#configuration) lists what the door must be told.

## The words

| word | what it is |
| --- | --- |
| **actor** | how every service is told who acted. An agent is `agent:<name>`; a person is `operator:<name>`, or an opaque id from a chat. |
| **grant** | permission for one kind of act. [Grants, roles and rungs](#grants-roles-and-rungs) lists them. |
| **rung** | where a grant stands: `off` (not offered), `shadow` (checked and recorded, not done), `enforce` (done). |
| **role** | a starting set of grants at a rung: `operator`, `responder`, `reviewer`, `observer`. |
| **the leash** | the agents, their grants, and the record of every change to either. |
| **an item** | one thing waiting somewhere. The queue is derived from what each service already says is waiting; the door keeps no queue of its own. |

## Grants, roles and rungs

| grant | what it lets an agent do |
| --- | --- |
| `silence` | quiet a source, or one exact condition of it, and end a silence |
| `deliver` | put a dead delivery back in the pipe's queue |
| `rule` | rule on worth: labels, standing verdicts on conditions, rulings on interruptions and on investigations |
| `approve` | approve and refuse parked procedures |
| `handoff` | hand a plan to the node that carries it out |
| `investigate` | ask an investigation another turn, retry a failed one, stop one |
| `memory` | write, review and delete runbooks; adopt queued memory lines |
| `escalate` | give an item to people, and wake them |
| `route` | read the pipe's routing, and propose a change to it — a person's press applies one, never an agent |
| `hold` | keep a card that is waiting on the pipe's hold back while you work its item, let it go, or withhold it with the reason |
| `report` | take an investigation a node offers to an investigator outside it, and hand in the report — filed as your word, unaudited |

| role | grants at `enforce` (the rest at `off`) |
| --- | --- |
| `operator` | `silence`, `deliver`, `rule`, `approve`, `handoff`, `investigate`, `escalate` |
| `responder` | `silence`, `deliver`, `rule`, `investigate`, `escalate` — approves nothing, runs no procedure |
| `reviewer` | `rule`, `memory` — changes nothing that runs |
| `observer` | `escalate` — looks, and hands things to people |

No role starts with `memory` except the reviewer's: a runbook is offered to
every later investigation, so it is the widest thing an agent can write. And no
role starts with `route`, `hold` or `report`: where every alert goes, whether a
card reaches a person now or in a few minutes, and whose word a person reads
as an investigation, are given to an agent a person named for exactly that.
`hookstack agent make <name> --shadow` starts every grant the role has at
`shadow`; `hookstack agent grant <name> <grant>=<rung>` moves one. Reads need no
grant — an operator that cannot see the queue cannot work it — but one, which
says so; and a claim (`take_work`, `release_work`) touches only the door's own
ledger.

**A caller may lower its own rung and nothing can raise it here.** `--dry-run`
(or `"dry_run": true`) answers a write at `shadow`. There is no argument that
carries a rung, so no argument can raise one: the rung comes from the bearer,
settled per request.

## The operations

Each name is the same name on every door — HTTP, MCP and the CLI.
`whoami` answers the catalogue with your rungs filled in; `hookstack
operations` prints it.

**Reads** — no grant:

| operation | what it answers |
| --- | --- |
| `whoami` | your actor, each grant and its rung, the services the door can see, the paths `read` may ask for |
| `list_work` | the queue across every investigator, the judge and the pipe. Each item says what it is, since when, and `can`: the operations YOU could settle it with. `wait` holds the call on an empty queue. |
| `get_brief` | everything about one item: the work row, the report, the proposal and what an approval would be told, the alert's trace |
| `get_trace` | one alert's whole journey through the pipe, from any handle it left |
| `shift_review` | the last few hours as a handover brief: what reached people and who answered, what agents did and handed over, what is waiting, what is broken |
| `get_status` | one service's board data, whole |
| `list_actions` | what was done through this door: yours; everyone's for a person with the leash key |
| `read` | one read door of one service, by path. The paths are a closed list. |

One read takes a grant, because the pipe opens it to its admin key only:

| operation | grant | what it answers |
| --- | --- | --- |
| `get_routing` | `route` | where every alert goes: the pipe's config as it is on disk (secrets masked), its graph with the hazards the shape implies, and the changes proposed to it. With a sample `source` and `payload`, what that payload would do now. |

**Claims** — the door's own ledger, no service touched:

| operation | what it does |
| --- | --- |
| `take_work` | says an item is yours so another agent leaves it. It expires on its own. |
| `release_work` | lets an item go, with a note for whoever takes it next |

**Writes** — one grant each, and each carries why: a `reason`, or a `why` where
the sentence is filed beside the verdict; a wake's reason is its own body:

| operation | grant | what it does |
| --- | --- | --- |
| `silence` · `unsilence` | `silence` | quiet a source or one condition, for a window; end one early |
| `retry_delivery` | `deliver` | a dead letter's second chance |
| `label` | `rule` | which importance was right where the platform and the judge disagreed |
| `rule_judgement` | `rule` | was this interruption worth it |
| `rule_condition` | `rule` | a standing verdict on a condition: investigate it again, or not |
| `rule_run` | `rule` | was this investigation worth its bill |
| `approve` · `reject` | `approve` | decide a parked procedure |
| `remember` · `forget` | `memory` | adopt a queued memory line, or drop it |
| `write_skill` · `forget_skill` · `review_skill` | `memory` | write, delete and review a runbook |
| `follow_up` · `retry_run` · `stop_run` | `investigate` | another turn, a retry, a stop |
| `handoff` | `handoff` | hand a plan to the node that carries it out |
| `hand_over` | `escalate` | give an item to people, with the reason |
| `wake` | `escalate` | tell people something now |
| `take_investigation` · `report_investigation` | `report` | an investigation a node offers to an investigator outside it (the `external` runtime): take it and be handed the brief, then hand in the report — or give it back with a sentence. The report is filed as unaudited: your word, opening with your name, and no line of it acts on the node |
| `hold_card` · `release_card` · `withhold_card` | `hold` | a card that is waiting on the pipe's hold: keep it back a bounded while longer while you work its item, let it go to people now, or say it need not go — with the reason, on the board, where a person sends it if they disagree |
| `propose_route` | `route` | propose ONE replacement in the pipe's config. People get a card with the pipe's own diff and what a sample would do before and after; a person's press applies it, and puts it back. |

An **approval binds to what was read**. `get_brief` names the proposal's
version; `approve` sends that version; if the proposal changed in between, the
investigator refuses and nothing runs. At `enforce` the investigator's own
gates — the allowlist, the risk window, the cooldown — still decide whether an
approved procedure runs. The door never bypasses a gate; it holds the door
open for someone new to knock.

A **routing change is proposed, and a person applies it**. `propose_route`
takes `find` — the exact text as `get_routing` shows it, in one place — and
`replace`; the pipe validates the result as it validates any config, keeps the
proposal with who made it and why, and the card people get carries *Apply* and
*Put it back*. Each button names the proposal and the digest of the config
with the change in it, so a press applies what was read or nothing: a config
edited since is left as that edit made it. A change a person applied and put
back is `moot` when proposed again. Where the pipe cannot write its config, or
does not offer the `config` card action, the card carries no button and says a
person edits the file. No operation applies a change, at any rung, for anyone.

A **card can wait for an agent, briefly**, where the pipe's config says so
(`hold`, off unless written). A waiting card is a `card_held` item, first in
the queue, with `until`: the moment the pipe sends it whatever anybody does.
Inside that window an agent granted `hold` may `hold_card` (the pipe bounds how
long, counted from the card's arrival), `release_card`, or `withhold_card`
with its reason. Nothing here can keep a card back past the pipe's bound; a
card an agent or a person handed in under their own name never waits;
`hand_over` on a held card lets it go; and stopping an agent, or taking `hold`
away, releases every card it was holding. What agents withheld is on the
pipe's board with a button that sends it, and in `shift_review` by name.

An **investigation can be done from outside a node**. A node on the `external`
runtime runs no model: each turn is an `investigation_offered` item, first in
the queue while nobody has taken it, with the moment the offer lapses. An
agent granted `report` takes it (`take_investigation` answers with the brief a
model there would have been handed), looks with whatever it has, and answers
with `report_investigation`. Nobody on the node saw how the report was
reached, so it is filed as **unaudited** and the node treats it as words for a
person: it opens with who wrote it, and no line of it queues a memory, files a
ruling, parks a procedure or becomes a runbook — each of those is an operation
of its own, behind its own grant. What the agent says it spent travels as its
word and never reaches the node's budget.

### What a write answers

Always HTTP 200, and the JSON says what happened:

| `outcome` | meaning |
| --- | --- |
| `acted` | done, and the service's own answer is in `result` |
| `would_have` | a shadow run: checked, not done, and `told` says so. `would` is what would have been sent to the write door, `checked` what the read side made of it. |
| `moot` | nothing to do — already decided, already ruled, not in the queue. `told` says which. |
| `refused` | a door turned it back. `told` says why, in that service's words. |

`recorded` is the row the door wrote in its own record. `written_down` says
whether the pipe was told: a press a card could also have made is written down
at the pipe so the board shows who answered. An act that succeeded stays
`acted` even when the pipe could not be told — `written_down: false` is the
part to read then.

Only a caller's own mistakes are 4xx: an operation that does not exist (404),
an argument it does not take (400), a credential that is no good (401). An
agent never has to parse an error page to learn that a proposal was already
decided.

### Working the queue

1. `list_work`. Kinds: `proposal_waiting`, `run_failed`, `suggestion_open`,
   `run_unruled`, `disagreement`, `card_waiting`, `work_blocked`,
   `delivery_dead`, `card_held`, `investigation_offered`. What has a clock
   first — a held card, an offer nobody has taken — then oldest first. `can`
   on each item names what would settle it.
2. `take_work`, so another agent leaves the item.
3. `get_brief`. Read before deciding.
4. Act within `can`, with a reason.
5. `hand_over` what you cannot settle. **An item may be answered or handed
   over; it may not be dropped.**

A hand-over enters the pipe's `operator` source and travels exactly as any
other card: out along the routes, with the pipe's retries and its ledger row,
joined to the chain of the alert it is about. Which chat hears it is the pipe's
config — the door names no platform. The guide and four procedures are served
over MCP (`hookstack://guide`, `hookstack://skills/…`) and are the same text a
person reads in [`content/`](hookstack/content/guide.md).

## The three doors

**HTTP.** `GET /v1/ops` is the catalogue; `GET|POST /v1/ops/{name}` runs one
operation. A read takes its arguments from the query string or a JSON body; a
write takes them from a JSON body — `{"arguments": {…}, "dry_run": true}`, or
the bare arguments.

```bash
curl -s http://127.0.0.1:8400/v1/ops/list_work -H "Authorization: Bearer $HOOKSTACK_AGENT_TOKEN"
curl -s -X POST http://127.0.0.1:8400/v1/ops/hand_over \
  -H "Authorization: Bearer $HOOKSTACK_AGENT_TOKEN" -H 'content-type: application/json' \
  -d '{"arguments": {"key": "card_waiting:relay:4242", "reason": "it asks for a credential only a person holds"}}'
```

The credential travels as `Authorization: Bearer …` (an agent's token, or a
person's read or admin key), or as `X-Read-Token` / `X-Admin-Token` as on the
other services. `X-Actor` names a person who holds the admin key.

**MCP.** `POST /mcp` speaks MCP's Streamable HTTP transport, stateless: every
request carries the same bearer as the HTTP routes. The operations are the
tools — there is no tool that is not an operation, so there is no tool that
mints a token — each with a JSON schema and `readOnlyHint` /
`destructiveHint` annotations. The guide and the procedures are resources and
prompts. The wire is implemented by hand (`mcp.py`, standard library JSON-RPC:
`initialize`, `ping`, `tools/*`, `resources/*`, `prompts/*`); the official
client SDK connects to it unchanged. A refused or unreachable tool call is a
tool result with `isError: true` and the reason in `structuredContent.told`.

For a client that only speaks stdio, `hookstack mcp` is the server:

```json
{"command": "python3", "args": ["/path/to/hookstack/hookstack/cli.py", "mcp"],
 "env": {"HOOKSTACK_URL": "http://127.0.0.1:8400", "HOOKSTACK_AGENT_TOKEN": "hka_…"}}
```

**The command line.** `python3 hookstack/hookstack/cli.py` — standard library
only, so it runs from a bare checkout with whatever Python is on the machine.

```bash
hookstack whoami | operations [--all] [--grants a,b]
hookstack work [--wait SECONDS] [--after TIME] [--kinds a,b] [--json]
hookstack brief KEY
hookstack call OP [name=value | name:=json]… [--dry-run] [--as NAME]
hookstack actions [--agent NAME] [--limit N] [--json]
hookstack agent make|token|revoke|grant|show|list …      # the leash; the admin key
hookstack serve | hookstack mcp
```

It reads `HOOKSTACK_URL`, and one credential: `HOOKSTACK_AGENT_TOKEN`, or a
person's `HOOKSTACK_ADMIN_TOKEN` / `HOOKSTACK_READ_TOKEN`. An agent's token
wins when a shell holds both — a shell that inherited both is an agent's
shell, and an agent must not find itself holding the leash by accident. Exit
codes: **0** acted (or answered, for a read); **3** answered without acting —
shadow, moot or refused, and the JSON says which; **2** usage; **1** the door
could not be reached or refused the credential.

## The leash

With the admin key, over HTTP or the CLI.

A page at `GET /` shows the same thing for a person — who may act, on what, and
what was done — and is read-only: the key is what works the leash, and a form
on a page must never carry it. A browser cannot put a header on a navigation,
so opening the page the first time brings up the browser's own prompt: any
name, and the admin key as the password. That envelope opens this one page and
nothing else — an operation still wants the key in a header, as every client
sends it — and the key is in no address and on no page.

| route | what it does |
| --- | --- |
| `GET /v1/agents` | every agent with its grants, and the leash's own record |
| `POST /v1/agents` | make one: `{"name", "role", "shadow", "grants": {grant: rung}}`. The token is in this answer and nowhere else. |
| `POST /v1/agents/{name}/token` | a new token for the same agent; the old one stops at once |
| `POST /v1/agents/{name}/revoke` | revoke: its token stops at once, its record stays |
| `PUT /v1/agents/{name}/grants/{grant}` | put one grant at one rung: `{"mode": "off" | "shadow" | "enforce"}` |

What holds it together:

- A token is `hka_` and 48 hex characters — 192 bits — kept as a SHA-256
  digest and answered once. A lost one is reissued; the old one stops the
  moment that answers.
- **A name is never reused**, live or revoked. Every ledger reads an act by
  it, so a second agent under a first one's name would make the first one's
  acts look like its own.
- Revoking is immediate, on every door: the bearer is looked up per request.
- Every change to an agent is a row in the leash: who, when, what.

## Configuration

The reference is generated from the code: [docs/reference.md](docs/reference.md)
lists every variable with its default, and every route. What matters beyond
the table is that **the door holds the three services' credentials and an
agent never sees one**. Compose wires it; these are the pairs that must agree:

| on the door | the same value on | what breaks when they do not |
| --- | --- | --- |
| `HOOKSTACK_RELAY_ADMIN_TOKEN` | the pipe's `HOOKRELAY_ADMIN_TOKEN` | silences, retries, every press the board would show, and the routing — reading it and proposing a change to it |
| `HOOKSTACK_RELAY_READ_TOKEN` | the pipe's `HOOKRELAY_READ_TOKEN` | every read of the pipe |
| `HOOKSTACK_JUDGE_READ_TOKEN` | the judge's `HOOKJUDGE_READ_TOKEN` | every read of the judge. Empty on both: the judge's label and ruling doors are switched off, and the door says so instead of promising. |
| `HOOKSTACK_NODE_TOKEN_<NAME>` | the investigator's `HOOKPROBE_TOKEN` | every call to that node |
| `HOOKSTACK_SIGNAL_SECRET` | the pipe's `operator` source | every hand-over: a 401 at the pipe |

`HOOKSTACK_SIGNAL_URL` empty means an agent cannot hand anything over;
`HOOKSTACK_BOARD_URL` set puts a link to the pipe's board on every hand-over
card. `HOOKSTACK_JUDGE_URL` set and empty means the deployment has no judge:
none is read, the queue says nothing about one, and `label` and
`rule_judgement` answer that there is none — the work shape in
[docs/deployments.md](../docs/deployments.md) routes with no brain behind the
pipe. What an agent may do is **not** configuration: it is the leash, kept in
the door's own ledger (`/data`), changed only through it.

## What is deliberately not here

- **A retry.** The services are neighbours on one network; a call either
  answers or something is broken that a retry would hide.
- **A queue of the door's own.** The queue is derived, per call, from what each
  service says is waiting. A second copy of "what is waiting" is a second thing
  to be wrong.
- **A pass-through.** `read` reaches a closed list of read paths, and there is
  no path to a write door except the operations. A door added to a service
  tomorrow is not an agent's until someone decides it is.
- **Applying a routing change.** An agent granted `route` reads the pipe's
  config and proposes one replacement; what applies it is a person's press on
  the card, verified by the pipe. `PUT /config` is behind no operation.
- **An investigator's `regret`** (a person's sampling review): not offered to
  agents, on purpose.
- **A chat platform.** The door names none. What an agent hands to people is an
  event in through the pipe; the pipe and its bridge decide what it looks like.
- **Tool authority.** An MCP tool is a name. Who may run it at what rung is
  settled per request from the bearer, in `Door.call`, exactly as for HTTP and
  the CLI.

## Development

```bash
cd hookstack && bash scripts/gate.sh     # what CI runs, in the same order
.venv/bin/python -m pytest -q             # the three services are stand-ins
```

The tests stand the three services up in-process behind the door's real HTTP
client (`tests/standins.py`) and speak their doors — including the refusals.
What they pin is the contract the door relies on; whether the real services
still keep it is the pipe's own suite (`hookrelay/tests/test_operator_door.py`
pushes the door's hand-over through the real pipeline) and the stack smoke's
to say.

| module | what it holds |
| --- | --- |
| `catalogue.py` | the operations, their arguments and schemas, the grants and roles |
| `door.py` | each operation: its check against the read side, its write, its answer |
| `principal.py` | who a caller is, from the credential alone |
| `store.py` | the leash, the record, the claims, the hand-overs |
| `work.py` | the queue, derived from the three services |
| `mcp.py` · `cli.py` · `app.py` | the three doors over the same `Door.call` |
| `signals.py` | the card an agent hands people, in the family's own dialect |
| `needs.py` | what needs a person — the board's rules, shared with `scripts/needs_you.py` |

### Size

**5,300 source lines is the ceiling**, and `scripts/assert_weight.py` holds
this file to it. Each time the figure moved is written in that script with
what the room bought and how much of it was code — the point being that the
next 80 lines are a conversation about whether a door should hold them. The
largest module is `door.py`, and that is where to look first: an operation
that needs more than a lookup and a write is probably a thing a service should
do itself.

Tests are counted and printed, never capped.
