# Runtimes

An investigation runs on an agent runtime. Which one is `HOOKPROBE_RUNTIME`:
`claude` (the default, the Claude Agent SDK), `codex` (the Codex CLI) or `pi`.
The choice is per node, and a deployment can run one of each. A fourth name,
`replay`, is not a runtime: it is the rehearsal, a recorded investigation
played back with no model behind it, and it has [its own section](#replay-the-rehearsal)
because the reasons it is in the registry at all are the reasons this page exists.
A fifth, `external`, drives nothing either, for the opposite reason: the turn is
offered to an investigator OUTSIDE the node. It has [its own
section](#external--an-investigator-outside-the-node) too, and it is the one
adapter here that says which obligations it cannot meet.

This page is about what a runtime has to be able to do before it is allowed to
run one of these nodes, because the interesting part is not that a second
adapter exists. It is that everything this service claims about itself is a
claim about the runtime.

## The contract, and the two obligations that are invisible

`service.Engine` is a Protocol with five obligations, and its docstring is the
authority. Three are visible in the signatures — a session id that outlives the
process, an incremental event stream, cost or `None`. Two are not:

**A tool gate that runs BEFORE a tool does.** `readonly` is not a sentence in a
prompt. It is a decision made before the shell runs, and a runtime that can only
be *asked* not to write cannot be run under that word.

**A per-call audit record the agent cannot edit**, including inside subagents,
whose calls never appear in the message stream. Without it a run's account of
itself is the run's own word.

A candidate that cannot supply those two is a finding, not an obstacle. The
honest thing is to say so rather than keep the word and lose the boundary.

## One posture, two mechanisms

`hookprobe/gate.py` holds the decision — which is refused, why, and what gets
recorded. It is deliberately cheap to import, because the second mechanism pays
that import on every tool call.

| runtime | how the gate is reached |
| --- | --- |
| `claude` | in-process `PreToolUse` hooks calling `gate.deny_reason` |
| `codex` | `hooks.json` spawning `python -m hookprobe.gate`, one line of JSON each way |
| `pi` | a shipped extension, `pi_gate.ts`, shelling out to the same command |

All three guards have been watched refusing on all three runtimes: the bash guard, the MCP
allowlist, and the input guard in each of the three shapes a write arrives in. Tool names
differ and the gate knows the differences — codex calls an MCP tool `mcp__server__tool` and
edits through `apply_patch`, pi calls its edit tool `edit` and has no MCP surface at all.

The mechanisms differ; the decision does not. Two copies of it would mean
`readonly` quietly meaning one thing on one node and something else on another,
with nothing in either test suite noticing.

## Codex

`codex exec --json` is driven as a subprocess. `thread.started` is the first
line of the stream, which is where the resumable session id comes from; the
prompt goes in on stdin; `codex exec resume <id>` continues a thread from a
previous boot.

Set up:

```
HOOKPROBE_RUNTIME=codex
HOOKPROBE_CODEX_CONFIG=/run/secrets/codex-config.toml   # your provider + credential
HOOKPROBE_CODEX_PYTHON=/app/.venv/bin/python            # must import hookprobe
HOOKPROBE_MODEL=<the model id your provider serves>
```

The node builds a `CODEX_HOME` it owns under the workdir, copies that config in
(read, never written — credentials stay in the operator's file), writes its own
`hooks.json`, and keeps thread transcripts there, on the same volume that makes
a restart resumable.

Every spawned-gate runtime proves its gate before its first turn: see
[the self-test](#every-node-proves-its-gate) below.

### Every node proves its gate

Two checks, because they answer two different questions that look like one.

**Before its first turn a node proves the gate ANSWERS.** It spawns the gate
exactly as the runtime will and hands it a call no posture permits; if the
answer is not a refusal, the node does not start. This is not ceremony. The
first live run of the Codex adapter had no gate at all: the hook command could
not import hookprobe, codex logged the failure and carried on, and a `kubectl
delete` ran to completion on a node whose `/v1/agent` was reporting `bash_guard:
readonly`. Every layer behaved reasonably and the posture was simply absent.

**After a turn, a node checks the gate was ASKED.** A turn that ran tools and
left no line on the flight recorder ran ungated, and the node stops taking
turns. This is a separate check because a working gate that nobody consults
passes the first one perfectly — measured while evaluating the Codex Python
SDK, where the gate command was fine, the self-test passed, `/v1/agent` reported
the posture, and `kubectl delete` ran anyway. Refusing further turns is the only
answer that does not keep repeating a claim that has become false.

Two things to know before running one:

**Hook trust is bypassed.** Codex asks a person to approve hook commands once,
and `exec` has nobody to ask. The adapter passes
`--dangerously-bypass-hook-trust` and vets the source by being the thing that
wrote it. What that does not stop is anything else able to write into that
directory: a process that can put a file in the run's volume installs a hook
that runs as the probe. It is a row in
[containment](../../docs/containment.md) for that reason.

**Cost is always `None`.** Codex reports tokens, not money. The ledger keeps
"nobody counted" and "this was free" apart and the budget breaker reads the
difference, so a plausible 0.0 would corrupt both. Token counts are kept in
`usage`, where the weekly account can price them the day it learns how. A node
on codex is a node whose spend the breaker cannot see — run it under a provider
that has its own ceiling.

### Why not the official Python SDK

There is one: `openai-codex` on PyPI, from the `openai/codex` repository. It is
better than this adapter on every axis the adapter had to work for. `thread.id`
exists before the turn instead of being parsed out of the first line of output.
`interrupt()` is a real interrupt rather than SIGTERM, which is the difference
the contract's `stop()` is about. Token usage arrives with
`model_context_window` beside it, so the context reading the Claude adapter has
to ask for and latch is simply present. And `pip install` puts the CLI binary in
the image, which is the one thing keeping this adapter out of a deployment.

It drives `codex app-server`, and **hooks did not run under app-server** on
either version tested. Measured against the same `CODEX_HOME` and the same hook
definition: under `exec` the guard refuses `kubectl delete` and writes its audit
line; under app-server the command runs, nothing is recorded, and no
`hook/started` notification appears in the stream. Tried both `hooks.json` and
the inline `[hooks]` form in `config.toml`, with `[features] hooks = true`, with
`--config features.hooks=true`, and with `--dangerously-bypass-hook-trust`, on
codex-cli 0.147.0 and 0.153.4.

The official documentation says the app-server does emit `hook/started` and
`hook/completed`, so this is a gap between documented and observed behaviour
rather than a limitation to design around. It will close. Until it does, a node
driven through the SDK has no gate.

The only client-side gate the SDK offers is its `approval_handler`, which
answers `item/commandExecution/requestApproval`. That is a sandbox-escalation
prompt for calls the sandbox alone cannot decide, not a hook before every tool,
so it cannot carry a per-verb posture; its default implementation accepts.

So the SDK buys ergonomics with obligation one, and the contract says that is a
finding rather than a trade. Worth revisiting the day a codex release emits
`hook/started` from an app-server stream.


## pi

`pi --mode json --print` is driven as a subprocess. The stream's **first line is
the session header**, which is where the resumable id comes from; `--session
<id>` continues a session from a previous boot; transcripts live under the
node's own directory.

Set up:

```
HOOKPROBE_RUNTIME=pi
HOOKPROBE_PI_CONFIG=/home/probe/.pi/agent   # your models.json and auth.json
HOOKPROBE_PI_PYTHON=/app/.venv/bin/python   # must import hookprobe
HOOKPROBE_PI_PROVIDER=<the provider serving your model>
HOOKPROBE_MODEL=<the model id that provider serves>
```

The gate is `pi_gate.ts`, shipped in this package and loaded with `--extension`.
It holds no policy: it translates pi's lower-case tool names into the ones the
guards speak, calls `python -m hookprobe.gate`, and turns the answer into pi's
`{ block, reason }`. A node whose extension is missing does not start, because
pi has no sandbox of its own — the extension is the whole posture.

`--no-approve` is passed on every run. Project-local pi settings and extensions
are attacker-influenced here: the workspace holds files previous runs wrote.

Two differences from codex worth knowing, because they are the ones an adapter
written from signatures alone would get wrong:

**A refused call still appears.** Codex omits the tool entirely when the gate
says no. pi announces the call, preflights it, and ends it carrying the refusal
as its result, so the step exists and is marked as failed. That is arguably the
better record — it shows what the agent tried — and the process feed reads the
same either way.

**Cost is reported, which is the trap.** pi prices a turn from its model
catalog. A model served through a private gateway is not in that catalog, so
`usage.cost.total` comes back `0` beside several thousand real tokens — exactly
the shape the ledger forbids, and a budget breaker fed those numbers would watch
an unattended node spend all week and see nothing. A zero with tokens behind it
is therefore reported as `None`; only a zero with nothing spent means free. When
the model IS in the catalog the real figure is passed through, which makes pi
the only non-Claude runtime here whose spend the breaker can see.

## Replay — the rehearsal

`HOOKPROBE_RUNTIME=replay` plays a recorded investigation instead of running one.
The scripts ship inside the package (`hookprobe/replays/*.json`): each is the
tool calls an investigation made, what they returned, the report it wrote, and
the answer it gives to a follow-up. Every host, name and number in them was
invented for the demo. The quickstart's investigator runs on it by default, so a
person sees a report, a card with an approve button, an execution record and an
audit page in the first ten minutes, with no key and no bill.

What it does with the contract, obligation by obligation:

| obligation | how a thing that runs no tool meets it |
| --- | --- |
| a gate before a tool | every recorded call is judged by `gate.deny_reason` — the one gate — before it is announced as done; each script carries exactly one call the read-only guard refuses (an `rm -rf`, a `kubectl rollout undo`), and the refusal is the gate's, not the script's |
| an audit record | written by the adapter, one line per replayed call, in the spawned gate's shape plus `replayed: true` — a reader can never mistake the line for a live one |
| a session id that outlives the process | derived from the session key, so a resume after a restart lands on the same id and the same script |
| incremental events | `session` first, then `tool_use`/`tool_done` pairs, then `text`, paced so the board's live feed reads like a run |
| cost or `None` | `0.0` beside a usage of zero tokens; a zero may mean free only when nothing was spent, and here nothing was |

What it must never be: evidence. A rehearsal's report says so in its last
section, and its procedure proposes only observations, so that approving it in
a demo can damage nothing — the press, the allowlist, the execution record and
the verification are what it exists to show. The allowlist the quickstart arms
it with ships beside the scripts (`replays/rehearsal-allowlist`) and admits
exactly those two observations; a real deployment writes its own file. No
rehearsal node holds a credential worth investigating with.

Why it is in the registry rather than a flag in `__main__`: the conformance
suite reads the registry. The one adapter that could most easily be waved
through as "just a demo" is therefore judged by the same suite as the runtimes
(`tests/test_engine_replay.py` holds its own obligations), and the contract
docstring has to name it or that suite fails.

## External — an investigator outside the node

`HOOKPROBE_RUNTIME=external` runs no model. Each turn is OFFERED: it waits for
an agent that works the queue through [the operator's door](../../docs/agents.md)
to take it, look with whatever it has, and report back. The report lands where
a node's own report lands — the run, the pipe's chain, the card.

It moves "who is investigating" from a property of a container to a property
of the queue. What that costs is that this node sees none of the looking, and
the adapter is held to saying so:

| obligation | what an adapter that drives nothing can honestly offer |
| --- | --- |
| a gate before a tool | nothing: this node runs no tool on such a turn, so there is no call for its gate to judge. What the agent ran is outside this node's gate by construction |
| an audit record | two lines, written by the adapter: who took the turn, and who answered. THAT somebody looked, not what they ran — each line says `external: true` |
| a session id that outlives the process | derived from the session key. The offer itself does not survive a restart: the run is continued on the next boot and offered again |
| incremental events | `session` first, then a line when the turn is offered, when it is taken, and the report |
| cost or `None` | `None`, always. What the investigator SAYS it spent is kept beside the run (`meta.external.spend`) as its own word and never reaches the budget breaker |

Because the first two cannot be met, every result is marked `unaudited`, and
the service reads that as one rule: **the report is words for a person, and
nothing else.** A line in a report written inside a node can queue a memory,
file a ruling on a condition, rule another run, park a procedure, or become a
runbook every later run is handed. In an unaudited report none of them does.
The agent that wrote it has an operation at the door for each of those acts,
behind a grant of its own. The report opens by saying who wrote it and that
nobody here recorded what they ran.

Three doors, on every node, behind the console token:

- `GET /v1/offers` — what is on offer, and who has taken what. Empty on any
  other runtime.
- `POST /v1/runs/{session_key}/take` — `{by}`; the answer is the brief a model
  here would have been handed. One taker per turn.
- `POST /v1/runs/{session_key}/report` — `{by, text}`, or `{by, failure}` to
  give it back with a sentence; optionally `spend`.

An offer nobody takes within `HOOKPROBE_EXTERNAL_OFFER_SECONDS` (300) fails
the run, where a person sees it. Once taken, the run's own timeout is the
bound. A node on this runtime holds its turns in the same slots as any other,
so give it `HOOKPROBE_MAX_CONCURRENT` for as many offers as should stand at
once.

## Adding another

`hookprobe/tests/test_runtime_contract.py` is the suite, and
`hookprobe/runtimes.py` is the registry it reads: a runtime that the suite does
not judge fails the suite. Add the row, run it, and let it tell you which of the
five obligations the candidate does not meet.

Write the parsing so it can be driven over a recorded stream, the way `_Turn`
is. The parsing is the part of an adapter most likely to be wrong, and finding
that out should not cost a paid model run — but do not stop there. Every defect
in the Codex adapter that mattered was found by running it once against a real
model, and none of them would have been found by a fixture.
