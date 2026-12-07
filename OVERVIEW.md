# hookstack — an overview

hookstack puts agents on a team's production signals without handing them the
keys. A signal arrives; a pipe signs, routes and prices it; an agent
investigates it read-only, measured read-only at startup; anything that writes
waits for a signed press — a person's, or an agent's where a person has put
that one grant at `enforce`; and the whole path leaves a priced, audited record
that says who. The investigator is the product. The pipe and the judge are the
smallest alerting front end for a team that has none.

Since 2026-11-30 an agent can hold the controls too, through one door and
under grants a person set — and the person keeps every path they had, and the
last word ([the operator's door](#hookstack-the-operators-door)).

This page follows an alert, but the alert is where the design started, not its
limit: a chat message, a ticket or a timer take the same path on the same code
([two deployment shapes](docs/deployments.md)). The alert deployment ran in
production until 2026-09-23.

Every screenshot is from a local run started from nothing, not a mockup. The
investigator's pictures come from five real investigations on `glm-5.3` on
2026-11-12 ($0.44 together at Z.ai's list rates, through Zhipu's endpoint that
speaks the Anthropic dialect). The rest come from the no-key demo and the stack
smoke, the same day.

```
upstream alert sources (Grafana / Alertmanager / cloud monitoring …)
      │
      ▼
  hookrelay :8100 ──► hookjudge :8200 ──► hookrelay ──► chat bridge ──► Feishu (DingTalk / WeCom via plugin)
  (pipe: adapt+route+ledger) │ (judge: verdict+cost)   (formats and delivers)
                             │
                             └──► hookprobe :8088 ──► hookrelay ──► the same channels
                                  (investigator: read-only by default)  /hook/probe-notify

an agent ──one token──► hookstack :8400 ──► the three services' own doors, a grant at a time
people ──the leash────► hookstack        ◄── what an agent hands over, through the pipe
```

## Who does what

| Component | Does | Deliberately does NOT |
| --- | --- | --- |
| [`hookrelay/`](hookrelay) | The pipe. Adapts every upstream dialect into one event, routes it, turns verdicts and reports into a neutral card model, and accounts for every hop | Understand content, or judge |
| [`hookjudge/`](hookjudge) | The judge. One event in, one verdict out, by routes tried in cost order: recovery, reuse, rule-reuse, ai, rule | Render cards, or know channels |
| [`hookprobe/`](hookprobe) | The investigator. One read-only agent run per important alert, a root-cause report back, follow-ups in the same session | Receive alerts, or send notifications |
| [`hookstack/`](hookstack) | The operator's door. One token for an agent that operates the stack, a grant at a time; the leash for the person who decides what that means | Do anything a service's own door does not already do |

A per-platform bridge renders the card model ([docs/bridge-protocol.md](docs/bridge-protocol.md)),
so nothing in the pipe or the brains names a chat platform. The judge answers
"is this worth interrupting a person for" in seconds; the investigator answers
"what happened" minutes later, into the same channels.

## hookrelay: the pipe

Upstream dialects are adapted in config: placeholders lift title, body and
level out of the payload, and `level_map` puts every vendor's words on one
scale. Every event goes to the judge; important ones are copied to the
investigator; their returns take routes straight to the channels, so a result
is never processed twice. The ledger keeps the payload as received and the
exact body of each delivery (never the headers), so `/trace/{id}` settles a
receiver's dispute from the record. When the pipe itself breaks, a dead-letter
self-alarm goes straight to an operator bot.

![hookrelay ledger: every event with its decision chain, its deliveries, and what came back](docs/img/hookrelay-ledger.png)

The ledger is the forensic view. The open event shows its decision gate by
gate, both deliveries, and what came back: the verdict a second later. The two
red squares are deliveries that gave up while the chat was down, each with its
retry beside it.

![the pipe's now page: one sentence — six things are waiting — beside the day's activity, then only what needs a person, what broke, what is moving without one (a card an agent holds, an investigation still running), and what an agent withheld](docs/img/hookrelay-timeline.png)

The board reads the same ledger like an inbox, and answers four questions, a
page each. **Now** is the picture: one sentence and the day's activity in one
card, then only what a person can act on or should know — what waits on a
press, what broke, what is moving without anyone (handed to a node, an
approved fix awaiting its condition, a card an agent is holding), what an
agent withheld. **Alerts** is every alert with its seven stages; a row opens
the alert's whole story in a drawer, down to the bytes of both directions and
the audit record. **Agents** gathers what the agents did through this pipe.
**System** holds the four pages below.

![the pipe's agents page: a routing change an agent proposed, with its reason and its diff; the card it withheld, with its reason and a button that sends it now; the cards it holds; what each agent pressed in the last day](docs/img/hookrelay-agents.png)

The agents page is what the other shift did, read from what the pipe already
holds: what each agent pressed, the cards it holds or withheld, and the
routing changes it proposed. The change is decided on its card in the chat, by
a press that names the file it was proposed against; what an agent may do at
all is set on the operator's door, and the page says so.

## hookjudge: the judge

One event in; one verdict (importance, type, one-sentence summary) back to the
pipe; the cost recorded. The routes are tried in cost order: **recovery**
inherits its firing's verdict, **reuse** re-serves the last verdict for a
restated condition, **rule-reuse** re-serves an alert rule's last AI verdict,
**ai** is the one paid call, and **rule** is the keyword floor when the model
is unusable. The saving comes from most events never reaching `ai`.

![hookjudge's board: nine verdicts, every free route exercised, four of them paid, four disagreements waiting for review](docs/img/hookjudge-status.png)

After the demo plus four more alerts, judged by the stub model: 9 verdicts, 4
paid, $0.001 (the stub prices tokens like a real model), zero failed returns.
Every gateway alert arrived `high` from its platform and left `critical`, so
the board opens on four disagreements waiting for review, one click each.

## hookprobe: the investigator

It takes a task, runs one tool-using agent, and returns the text, behind the
OpenClaw-compatible trigger/poll contract (`POST /hooks/agent`,
`GET /sessions/{key}/final`), so a caller already speaking it switches by
changing a URL. The engine is the Claude Agent SDK; hookprobe owns no agent
framework code. A crash, a timeout or a Stop still settles as a well-formed
report the caller sees on its next poll.

Read-only is built in layers, strongest first:

1. **Credentials.** Only read-only principals are mounted.
2. **The bash guard** refuses mutating verbs (kubectl, helm, systemctl, terraform, ssh) before they run, subagents included.
3. **The container** is non-root and disposable.
4. **The input guard** stops a run editing what steers the next one.

The posture is declared per node and measured against the credentials at
startup; a node wider than it declared refuses to start. The one node meant to
change things runs `danger-only`, where the credential is the blast radius and
nothing arrives without a person's signed click.

![hookprobe's sessions tab: five real investigations on the left, the payment-gateway report on the right, its conclusion first and what it observed set apart from what it inferred](docs/img/hookprobe-sessions.png)

The console lists sessions on the left and the conversation on the right,
each turn with its bill under the report (glm-5.3 · in 24.3k · out 11.2k ·
cache 52kr/0w · $0.0968 · 209.2s). The report opens on its conclusion and says
what it could not establish: nothing in the container reaches production, so
it reads gateway-2's 5xx as one symptom of a fleet-wide failure from the
alerts' timing alone — gw-3 and gw-4 fired the same rule within seconds — and
names db-1's filling disk as the leading shared cause, an inference and
labelled as one. It opened the sibling case files first, set what it observed
apart from what it inferred, and ranked the remediation; the three commands it
proposes, two read-only checks and one that deletes old logs, wait in
Approvals for a person. Below the report: the two rulings a person can press,
and the button that distills the run into a runbook draft. A follow-up in the
box at the bottom resumes the same session with everything it gathered.

![audit view: every tool call in every run, subagents included, newest first](docs/img/hookprobe-audit.png)

The audit view is a flight recorder the agent cannot edit: one line per tool
call across all runs. Here, 52 calls: the five runs reading each other's case
files, grepping the audit log for their hosts and asking DNS for the hosts,
and the hourly selftest's four calls, refused as they should be. The disk run's
one refusal is further down: an `ssh -G db-1` the read-only guard stopped
before it ran.

![the waterfall: model and tool calls of one investigation on one time axis](docs/img/hookprobe-waterfall.png)

The CLI reports every model call and tool result to the service itself, and
the run's page draws them on one axis. This run took 209 seconds, all of it
waiting on the model across six rounds; the last call alone spent 165 seconds
writing the 9.6k-token report, and the two costliest calls were 72% of its
$0.10.

![skills browser: the diagnostic runbook distilled from the disk investigation, its six lookups and what they found](docs/img/hookprobe-skills.png)

One press of *Distill into a runbook draft* had the service, never the agent,
write down the six lookups the rehearsal's disk investigation made; a person's
Save put it on the volume with provenance, and the next disk alert starts from
it. Runbooks are the SKILL.md format, so a downloaded skill installs by
unzipping it into `.claude/skills/`.

![environment memory editor: CLAUDE.md reaches every investigation](docs/img/hookprobe-memory.png)

The environment memory (CLAUDE.md) reaches every investigation. The demo's says
the alerts' hosts are fictional and unreachable and that a reading nobody took
must never be reported, and the report above is that memory arriving at the
model: "no reading was taken on any of those systems", "No reading is reported
below that nobody took." What the runs suggest adding waits above it for a
person; a plain fact about this deployment, like the one about top-ups, is
applied by itself under a heading that says so. The prompt view beside it holds
the methodology; both are read fresh at every run.

Four more things fill it out:

- **Case files as episodic memory.** Every investigation's record stays on the volume, and the brief tells the agent to open earlier ones of the same alert first.
- **Subagent roles.** One `.claude/agents/*.md` file per role, delegated to through the Task tool.
- **MCP servers and host skills.** `mcp.json` is read fresh at every run; a host skills library mounts read-only.
- **Accounting.** A budget breaker on the door that spends without a person asking (a refusal still sends a card), and the system view below with secrets shown as set or unset, never their values.

![system view: the whole runtime, from model and budget to MCP servers and health](docs/img/hookprobe-system.png)

## hookstack: the operator's door

Every loop above ended at a person. That was the design, and the stack's own
notes kept finding what it cost: the loop that needs a person who never comes,
and the three tokens and four HTTP surfaces it took to answer a card away from
the chat. An agent can now hold the controls too, and it changes who can knock
— nothing else ([docs/agents.md](docs/agents.md)).

An agent holds one token, for this door, and never a service's. What it may do
is a set of grants, each standing at `off`, `shadow` or `enforce`, and the rung
comes from the bearer: no argument carries one, so no request can raise it.
The page below is where a person holds that leash. It was opened in an ordinary
browser, which was asked for the admin key by its own prompt; nothing on the
page carries the key.

![the leash page: one agent with each grant at its rung, the record of who moved them, and the form that moves one more](docs/img/hookstack-leash.png)

The agent in the picture, `night-shift`, was made in shadow: every grant its
role has was checked and recorded, and nothing done. A person then raised
`rule`, `silence` and `escalate` one at a time — the rows under `make` — and
`approve` from the page itself. What it did with them is the door's record:

![the door's record: what the agent tried, on what and why, and what each service answered](docs/img/hookstack-record.png)

Read it top to bottom. `approve` at shadow was checked and not done, twice,
with the agent's reason beside each — which is what a person reads before
raising a rung. `hand_over`, `silence` and one `rule_run` were done, under the
agent's name. The other `rule_run` answered `moot`: **a person had already
ruled that investigation**, and an agent's word never covers a person's.
`label` was refused, and the answer names the knob that would open it. Each
act also stands where it happened — the ruling on the investigator's own
record as `agent:night-shift`, the silence on the pipe's — and a press a card
could also have made is written down at the pipe, so the board's timeline says
who answered.

The door adds no ability of its own. Each operation is a call to a door of the
pipe, the judge or the investigator, each still behind that service's own
gates: an approval through the door meets the investigator's allowlist, risk
window and cooldown exactly as a press on a card does. The same names answer
over HTTP, over MCP and from a command line that needs nothing but Python.

## The loop: escalation in, report out

The pipe copies every front-door event to the investigator's `/hooks/event`.
The investigator decides by level what is worth paying for (critical and high
by default), funds one investigation per event however often it is
redelivered, and returns the report to the pipe's `probe-notify` door, signed.
The pipe dresses it as a card for the same channels as the verdict. A failed
investigation completes the loop the same way: a timeout, a crash, even a
SIGKILL settles into a report, and a spent budget refuses out loud with a card
saying why.

A crontab that posts "patrol due" to the same door turns it into a scheduled
investigation with no new code. Two such patrols ship as briefs in
[`hookprobe/examples/patrols/`](hookprobe/examples/patrols/README.md): whether
the noise is going up or down week on week, and which nightly condition to
propose silencing. Both propose; neither acts.

## The loop, rehearsed: from report to audit record

Four pictures of one loop, from the no-key demo: a recorded investigation
replayed through the real read-only gate. Every number in its report was
written in advance, and the report says so; everything else happened.

![the investigator's session page: a rehearsal run, one call refused by the read-only gate, the report ending in a two-step procedure](docs/img/hookprobe-rehearsal-run.png)

The report the card was written from. `refused 1` is the recorded
`kubectl exec` meeting the real guard. The run cost `$0.0000`, and its
procedure proposes two observations rather than the fix, so approving it can
damage nothing.

![the actions page: the procedure executed, both steps exit 0 with their output, held because the condition ended, approved by a named actor](docs/img/hookprobe-actions-held.png)

What the approve press did: both steps ran as argv with their exit codes and
output, and the procedure **held**, because the condition ended afterwards.
Exit 0 alone verifies nothing; the recovery is the witness.

![the work board: five pieces of work done, two verified, one by its procedure and one by its recovery, and only the one that ended on its own closed without a person](docs/img/hookprobe-work-board.png)

One card per piece of work. The disk investigation is `verified ·
remediation`; gw-3's is `verified · recovery`, because its condition ended on
its own, and the header counts exactly that one as `closed without anyone
stepping in`. An approval is a person stepping in, and the board says so.

![the disk alert's story on the pipe's board: seven stages top to bottom — the verdict, six cards and what each carried, the report, the approve press named with its actor, the condition ending, the fix held](docs/img/hookrelay-audit-press.png)

The same alert from the pipe's side: received, judged, six cards notified,
investigated, approved by a named actor (here the demo, pressing as a person
would), the condition ending, the fix held.

## On a phone

![the three boards at a phone's width, each with its tab bar along the bottom edge: the pipe's now page under its large title, its sentence glowing amber, the investigator's actions page under its runtime group with the procedure a person approved and what each command printed, and the judge's board](docs/img/hookstack-phones.png)

The same three boards at a phone's width, from a run of the rehearsal above.
Each installs as an app and is laid out as one: a frosted tab bar along the
bottom edge, the page's name as a large title that the header takes over once it
scrolls away, the overview's one sentence glowing in the colour of its answer.
The investigator's two groups each take one cell in the bar, the open one's pages
a segmented control under the title. A dialog rises as a sheet, an installed
board refreshes when pulled down, wide tables become one block per row, and
every field types at a size the phone does not zoom into. A press from a phone,
on a card or in the console, approves the version of the procedure that was on
the screen; one that changed since is refused and the console shows it again.

## Running it locally

One command starts the whole stack, the investigator included, on the
rehearsal, for $0; a model key makes it real. Each service's gate is a local
replica of its CI job.

```bash
# the whole stack: pipe, judge on the stub model, investigator on the rehearsal, sink
git clone https://github.com/itswl/hookstack && cd hookstack
docker compose up -d --build      # relay :8100 · judge :8200 · probe :8088 · the door :8400
bash scripts/demo.sh              # the loop end to end, for $0, an agent on the controls included
bash scripts/stack-smoke.sh       # or the whole smoke check
```

```bash
# make the investigator real (any Anthropic-dialect endpoint works:
# ANTHROPIC_BASE_URL + ANTHROPIC_AUTH_TOKEN instead of the key)
printf 'HOOKPROBE_RUNTIME=claude\nHOOKPROBE_MODEL=claude-opus-5\nANTHROPIC_API_KEY=sk-ant-...\n' >> .env
docker compose up -d --build
open http://127.0.0.1:8088/ui
```

`<service>/deploy/docker-compose.yml` runs one service on its own, and
`deploy/docker-compose.yml` runs all four with real credentials. Both are run
from the repository root with `docker compose --env-file .env -f <file> up -d --build`.

## The loops that tighten

Four feedback loops are what the stack is for:

- **Attention.** The judge also answers whether a person must act *now*. An explicit "no" drops the card but keeps it on the boards, an unanswered verdict fails open into a card, and a regret counter tracks the one failure that matters: a quieted alert a person later ruled worth having.
- **Money per verdict.** One paid verdict answers a storm of restatements, and a recovery inherits its firing's verdict.
- **Money per investigation.** Runbooks answer the re-fires of a condition ruled not worth it, at no cost, and it still gets a real investigation on a schedule.
- **Judgement quality.** A golden set of labelled production incidents replays through the judge's prompt on every deploy; a prompt that under-calls one does not ship.

Where a loop needs a person who never comes, patrols infer the answer and file
it marked as inferred; and since 2026-11-30 an agent may answer it for real,
where a person has put that grant at `enforce` — under its own name, which a
person can take back at any rung.

## Where this stands

The alert shape ran unattended on a production stream from August until
2026-09-23, when the operator retired it; `deploy/shadow.yaml` stays here as
its worked example. What runs today is the work deployment, on the operator's
own machine. It made its first real change with a write credential on
2026-09-30: a plan a person handed off installed a scheduled log cleanup on
three nodes of a test cluster, with the credential mounted on the work node for
that run and taken off afterwards
([how it went](docs/deployments.md#the-first-real-write)). The other way to
change a system, an investigator's proposed procedure run from an approve
button, has so far run only in rehearsal. The operator's door runs from source
and is verified end to end by the stack smoke — an agent made in shadow, one
grant raised, a ruling standing on the node and on the pipe, a hand-over
reaching people, and the human path unchanged beside it. The pictures above
are from that stack, on the rehearsal. No agent has yet worked a live queue
through it. The published quickstart carries the door since 0.12.0.

## Where this sits in an AI-native SDLC

Anthropic's [AI-native SDLC playbook](https://claude.com/blog/the-ai-native-sdlc-playbook)
calls this stage **Maintain**: cheap deterministic answers before a paid
model, an investigator only where one is earned, remediation proposed rather
than applied, every decision in a ledger. [How Anthropic secures its own
AI-native SDLC](https://claude.com/blog/how-anthropic-secures-its-ai-native-software-development-lifecycle)
treats agents as monitored actors rather than trusted authors, and so does
this: the investigator proves it is read-only at startup, cannot edit what
steers its next run, and a red-team run drives injections at its memory path
against a live model.
