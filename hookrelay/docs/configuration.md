# Configuration reference

One file — `config.yaml` (in Docker: `data/config.yaml`, mounted at `/data`) —
with four sections: `sources` (upstream), `pipeline` (processors), `channels`
(downstream), `routes` (what goes where). Any value written as `${NAME}`
resolves from the environment at startup; with the shipped compose file the
whole `.env` is injected, so a new secret is one line in `.env`.

Apply changes with `docker compose restart hookrelay`. Validation runs at
boot: an unknown adapter/processor/channel type, a route pointing at a missing
channel, or a pipeline without a `routes` stage **refuses to start** with a
named error (`docker compose logs hookrelay`) — config mistakes must never
wait for the first event to surface.

## 1. Upstream — `sources`

A source is one inbound door: `POST /hook/{name}`.

```yaml
sources:
  - name: grafana                      # → POST /hook/grafana
    secret: ${GRAFANA_HOOK_SECRET}     # HMAC-SHA256 of the raw body,
                                       # X-Hook-Signature header ("sha256=" prefix ok).
                                       # EMPTY = accepted unsigned (trusted networks only).
    adapter: default                   # who verifies + reads; plugins add more (e.g. github)
    title: "{title}"                   # {dotted.path} into the JSON payload
    body: "{message}"
    level: "{state}"                   # rendered, lowercased, then mapped:
    level_map: {alerting: high, ok: info}   # unmapped values pass through; empty → "info"
    # Optional: truthy rendering marks the event a recovery (top-level
    # is_recovery on the outbound event, tri-state: omit = receivers use
    # their own detection). Never a field — fields build identity, and a
    # flag that flips between firing and recovery would split the pair.
    recovery: "{meta.is_recovery}"
    fields:                            # extra extracted keys — visible on the page,
      rule: "{ruleId}"                 # usable in route/filter conditions
    fingerprint_fields: [title]        # duplicate identity; empty = title+body
                                       # names checked AT BOOT (see below)
    dedup_window_seconds: 60
    storm_threshold: 60                # storm FUSE: arrivals per window; 0 = off
    storm_window_seconds: 60
    require_timestamp: false           # replay protection, see below
    max_skew_seconds: 300
    expect_every_seconds: 0            # 0 = off; silence on this door is a defect
    expect_hours: "9-19"              # optional: WHEN it is expected — same shape as
    expect_days: "1-5"                #   a patrol timer's PATROL_HOURS / PATROL_DAYS
```

**Replay protection — `require_timestamp` / `max_skew_seconds`.** The preferred
signature covers `"{timestamp}.{body}"`, sent as `X-Hook-Timestamp` beside
`X-Hook-Signature`, and `max_skew_seconds` bounds how long a captured request
stays replayable. `require_timestamp: true` refuses the legacy body-only form
outright; it defaults to false so an existing sender keeps working, which means
**turning it on is a deliberate act and leaving it off is a decision too**. What
this does and does not buy is in [docs/containment.md](../../docs/containment.md).

**A door that is expected to speak — `expect_every_seconds`.** Most doors have
no cadence: an alert source is silent when nothing is wrong, and that is the
good outcome. A door fed by a TIMER has the opposite property, and declaring the
interval is the only way the pipe can tell the two apart. Set it and a door that
goes quiet for longer raises an `absence` event, which walks the ordinary
pipeline and needs a route (`source: absence`) to reach anybody.

This is the one failure nothing else here can see. Every other guard watches
something that happened — a delivery that failed, a route that matched nothing.
An absence produces no delivery to retry and no dead letter to raise, because
the event that would have carried the failure is the one that never arrived. It
is off by default, and never inferred: a deployment that just came up must not
alarm about every timer whose first tick has not landed.

**A door with a schedule declares it — `expect_hours` / `expect_days`.** A timer that
stops at 19:40 on a Friday is doing its job, and without these the sweep called it
silent at 20:05 and would have every weekday evening. Same shape and same values as
the timer's own `PATROL_HOURS` / `PATROL_DAYS` — wire both from one variable so they
cannot drift — and read in the pipe's **local zone**, so the relay must run in the
operator's TZ, which the deployment files set. The window's opening is a grace, not an
alarm: at 09:00 Monday the door has been silent since Friday and the first tick is a
second away, so silence only counts once the window has been open for one interval.

**The storm fuse is volume, not content** — it catches the high-cardinality
flood that dedup structurally cannot (every payload different, so no
fingerprint repeats). Two stages, one knob:

| stage | trigger | behaviour |
|---|---|---|
| soft | count > `storm_threshold` | event RECORDED (`skipped · storm_suppressed`, window count in its trace), no pipeline, no channel |
| hard | count > 10 × threshold | HTTP 429, nothing stored — at this volume the ledger itself is what needs protecting |

Counters per source appear under `fuse` in `/status` (absent when healthy).
The window is process-local by design: a restart resets it, which is correct
for a fuse — it protects, it does not account.

**When is it mandatory?** Whenever the thing behind the relay has no ingress
backpressure of its own. A comprehensive platform brain usually has one (its own
storm gate), so a deploy in front of one can run without a fuse; **a lite
brain does not** — put a fuse on every door in front of it. Signature verification always
runs first, so an unsigned flood is rejected as unauthenticated and never
consumes fuse budget.

**A door an operator agent hands work in by.** The `hookstack` service ([the
operator's door](../../docs/agents.md)) posts what an agent hands to people —
and what it wakes them with — to a source of its own, `operator` in
`examples/stack.yaml`. Its templates read `meta.alert_name`, `analysis.summary`
and `meta.importance`: the family's processed-event dialect, the one a brain's
return carries, so every `payload: processed` channel dresses a hand-over
without knowing who wrote it. `fields.correlation_id` closes the round trip as
it does for a return door, which puts the card in the chain of the alert it is
about. Three things about it are deliberate. It is **signed**: the sender sits
outside the pipe on a credential of its own. Its route takes a higher
`priority` and **`stop: true`**: the agent has already decided this needs a
person, and a route with `source: "*"` would have it judged — an alert about an
alert. And in that file no route escalates it to the investigator: the level
that carries it to people is not a request to pay for an investigation, so a
deployment that wants hand-overs investigated says so with a route.

Path syntax: dots walk objects, integers walk arrays — `{alerts.0.labels.alertname}`.
A missing path renders as `""` (an empty title is recoverable; a dropped event is not).

### One door, many payload shapes — named templates

A door often faces more than one sender (the reference production `inbound`
door takes Grafana alerts and SNS relays through the same public URL). Give it
an ORDERED list of named templates, each with an optional selector over the
RAW payload; first match wins, and **the last one must have no selector** —
it is the fallback, and config refuses a list that could leave a payload
unclaimed.

```yaml
templates:
  - name: grafana-in
    kind: extract                  # the only kind today; render is additive later
    match:
      exists: [evalMatches]        # every path must be present
    title: "{title}"
    body: "{message}"
    level: "{state}"
    level_map: {alerting: high}
    fields: {metric: "{evalMatches.0.metric}"}
  - name: sns-in
    match:
      exists: TopicArn             # a bare string works too
      equals: {Type: Notification} # path must render to this value (AND)
    title: "{Subject}"
    body: "{Message}"
  - name: catch-all                # no match = fallback, must be last
    title: "{title}"

sources:
  - name: inbound
    templates: [grafana-in, sns-in, catch-all]
```

**Which template read the event is recorded in the decision trace** (`{"gate":
"extract", "template": "sns-in"}`) — "why is this title empty" has to be
answerable from the ledger, not by re-deriving the payload by hand.

Templates define the vocabulary routing speaks: a field only one template
extracts can still drive a route, and events read by the other templates
simply miss it. Field names may not collide with `source` / `level` / `title`
(the routing context merges fields last, so a collision would silently shadow
a routing key) — config refuses it.

**`fingerprint_fields` is checked against that vocabulary at boot.** A
misspelled name used to resolve to `""` for every event, so every alert of that
source shared ONE fingerprint and all but the first were skipped as
`duplicate` — total alert loss that reads on the board as excellent dedup. The
check is the UNION of every template the door lists, plus `title` / `body` /
`level`, plus any `set` stage standing ahead of the dedup stage that takes the
fingerprint (a field set after it is still empty when identity is decided). A
pipeline whose enrichment cannot be enumerated — an `http` brain, or a plugin
processor — is not judged at all: refusing honest config is worse than missing
a typo.

**`reference`** (optional, per source) — a template for the SENDING platform's own
id of the event, e.g. `"{meta.event_id}"`. Rendered at ingest beside the fields,
never into them: fields feed the judge's identity, and an id that differs on
every event would split a firing from its recovery. It travels to brains as a
top-level `reference` in the normalized payload, and a brain echoes it as
`meta.reference` on its result — which is how a platform's report intake files
an investigation this pipe started on its own onto the alert page it is about.
Missing path renders empty, like every template here.


**A filter may keep a silent-audit sample.** A `filter` drops what it matches; set `sample_pct` and a deterministic fraction PASSES instead, delivered and banner-marked, so the thing a filter quietly swallows can occasionally be looked at. The case it was built for: the judge drops ~64% of cards on `wake=no`, and the regret counter that would say whether that was right reads 0 because a card never delivered cannot be pressed — a number nothing can move is not a measurement. `sample_by` is the STABLE key (default `title`), so one condition is always sampled or never; sampling per fire would deliver a storm's Nth restatement and look like dedup broke. sha256, so the sample survives a restart. A sampled card carries `fields.audit_sample` so the ledger separates it from a real delivery, and the banner so a person knows they were NOT going to be paged. Off by default, and worth nothing on a channel nobody can press.

The single-shape inline form (`title:`/`body:`/`level:` directly on the source)
stays valid forever; it becomes a one-entry list called `inline`.

**Custom adapter** (different signature dialect / payload shape): drop a file
in `data/plugins/`, reference by name. `examples/plugins/github_source.py` is
a complete one — copy it in and write `adapter: github`; the door then expects
GitHub's `X-Hub-Signature-256`.

## 2. Processors — `pipeline`

Omit the key entirely → default `[dedup, silence, routes]` (the STANDALONE
posture: dedup here is a storm fuse for deployments with no brain behind the
relay). Write it → the walk is exactly your list, in order. **Must contain
`routes`.**

**Paired with a comprehensive brain?** Use `pipeline: [silence, routes]`
— the brain owns dedup/noise judgment and its accounting must stay truthful;
the edge keeps only the valve. This is how the reference production deploy
runs.

A stage is either a bare string (a built-in with no options) or a mapping whose
`type` names the processor. `use` is accepted as a synonym for `type` and means
exactly the same thing — one spelling per file, please; both exist only because
early configs used `use` and breaking them buys nothing.

```yaml
pipeline:
  - dedup                              # bare string = built-in, no options
  - silence
  - type: set                          # static enrichment
    name: tag-env
    when: {source: grafana}            # optional guard
    set: {fields: {env: prod}}
  - type: http                         # hand the event to an external brain
    name: triage
    url: ${BRAIN_URL}
    headers: {authorization: Bearer ${BRAIN_KEY}}
    timeout_seconds: 3
    on_error: pass                     # pass = fail-open · drop = fail-closed
  - type: filter                       # named drop
    name: mute-low
    when: {level: [low]}
    skip_code: low_muted
    sample_pct: 0                      # 5 = deterministic 1-in-20 PASS instead of drop
    sample_by: title                   #   the STABLE key to sample on
    sample_banner: "audit — not paged"  #   prepended to the card so a reader knows
  - type: fold                         # one card per condition per window, on a RETURN door
    name: fold-repeats
    when: {source: judge-notify, wake: "yes"}
    window_seconds: 3600
    max_window_seconds: 14400          # widen for a condition that keeps coming back; absent = fixed
    key: title                         # or a field the door extracts (the judge's `rule`)
    skip_code: folded
  - routes
```

**`fold` is pacing on a return door, not judgment.** The brain said this
verdict deserves a person; the stage decides only that the same condition does
not deserve a person again inside the window. The repeat is skipped by name
(`folded`) with the id of the card it folded into on its own trace, so the
ledger still describes what a human saw. The window is anchored on the card
that was **delivered**, not on the last repeat, so a condition firing every
fifteen minutes surfaces once a window rather than never.

What the person was last told decides the edges:

- **A recovery the person is waiting for goes at once.** If the last card said
  firing, the recovery is never folded, so a firing and its end are two cards.
- **Anything else inside the window folds**: a repeat, a recovery after a
  recovery card, and a firing after a recovery card.
- **A held firing after a recovery card is settled.** The worker loop checks
  once a minute. A held firing with no recovery after it a base window later
  goes, the first one only, walking the stages after the fold as an arriving
  event would. The last card never says "ended" about a condition that came
  back and stayed.
- **The window widens** when `max_window_seconds` is set. It doubles with each
  card in the condition's current run, up to the ceiling. Cards more than twice
  the ceiling apart start a new run at the base window.
- **The card that goes counts what it stands for.** `fields.folded` reads like
  "3 more since the last card, over 46 min", and a bridge card shows it under
  the brain's details.

Replayed on the retired production deployment's judge ledger, 731 wake=yes
cards over five weeks with one rule 65% of them, this folds 36% at a fixed
hour, 55% widening from one hour to four, and 67% to eight, with four or five
settles in the five weeks. Pin it with `when.source` to a return door; on a
front door it is dedup by another name and dedup's doctrine applies.

`when` conditions (same everywhere — routes, filter, set):

| form | meaning |
|---|---|
| `level: high` | exact match |
| `level: [high, critical]` | membership |
| `title: {contains: database}` | substring |

Keys available: `source`, `level`, `title`, plus every extracted `fields` key.
All conditions in one `when` must match (AND).

**Order is semantics**: `set` before `dedup` changes the fingerprint; `http`
before `routes` lets the brain's rewritten `level` decide the routing. Every
stage appends its step to the trace, so the page shows the walk you configured.

**`http` contract** — request:
```json
{"source": "grafana", "event": {"title": "…", "body": "…", "level": "high", "fields": {}}, "received_at": 1700000000.0}
```
response:
```json
{"action": "pass" | "drop", "skip_code": "optional-name", "set": {"level": "high", "fields": {"scored_by": "brain"}}}
```

**Custom processor**: a plugin file with `@registry.processor("mine")` on a
class exposing `async def run(self, rt, ctx, options) -> ("pass"|"skip", code)`.

### Four processing topologies — pick by SPEED

| | shape | when |
|---|---|---|
| **A. inline fast** ✓ | `http` stage: call out, wait, apply `pass`/`drop`/`set` | sub-second work — scoring, tagging, allowlist checks |
| **B. inline slow** ✗ | the same, with a big timeout | **never**: the stage holds the sender's connection, so the sender times out and RETRIES — you get duplicate alerts while the first copy is still being analysed. `timeout_seconds` above 10 is refused at config load |
| **C. async handoff** ✓ | deliver TO the brain as a channel; it re-enters through its own door | anything slow. This is how a 47-second AI analysis is wired in production |
| **D. park and resume** ✗ | hold the event, ask, continue the pipeline later | not built: the relay would hold in-flight state and start becoming a workflow engine, and "is a parked event accounted for?" pollutes the ledger's promise. C covers the same need |

Topology C splits one logical alert into two ledger events (inbound, and the
brain's return). To make the round trip findable, every outbound delivery
carries `X-Hook-Correlation-Id` (and `X-Request-Id`, which allowlist-minded
receivers actually keep). A brain that quotes it back — e.g. in a field the
return door extracts as `correlation_id` — gets a `{"gate": "correlate",
"with": "hr-86"}` step in the return event's trace.

### Fan out to several brains, then compare

The relay can hand the SAME alert to more than one processing system and
gather what each made of it. Because the input is byte-identical, the
differences in what comes back are differences in JUDGEMENT — which is the
point of running two brains side by side.

```yaml
routes:
  - {name: fan-to-brains, source: inbound, send_to: [to-brain-a, to-brain-b], stop: true}
  - {name: a-to-chat,     source: a-notify,    send_to: [ops-chat], stop: true}
  # The shadow brain is gathered and compared, never delivered onward —
  # comparing two brains must not double every notification an operator gets.
  - {name: lite-compare,  source: lite-notify, send_to: [compare-log], stop: true}
```

**The correlation contract.** Every outbound delivery carries
`X-Hook-Correlation-Id: hr-<event_id>` (and `X-Request-Id`). A brain that
quotes it back — in a field the return door extracts as `correlation_id` —
gets its reading gathered under the original alert. A brain that cannot quote
it still lands in the ledger; it just is not grouped. Contract, not
requirement.

`GET /trace/{ref}` assembles the group from either end (ask about a
return, get the same view), with each brain's **latency** — the number that
answers "what does the slow one buy us". `ref` may be any handle the journey
left behind: the event id, the `hr-<id>` above, a session key or work id a
return door extracted into `fields.session` / `fields.session_key` /
`fields.work_id`, or the platform id of a card the pipe sent — the ledger
resolves it, so a person holding a session key from a console or a card from
a chat lands on the same page. The answer also carries `recoveries` and
`refires`: later events of the same source and title within a day, which is
what a verdict on a fix is measured against.

```json
{"origin": {"id": 86, "title": "Single top-up over 500", "deliveries": [...]},
 "returns": [{"fields": {"brain": "brain-lite"}, "level": "medium", "latency_seconds": 0.4},
             {"fields": {"brain": "brain-full"}, "level": "high",   "latency_seconds": 47.0}]}
```

The board's ledger shows it when an event opens, under what came back.

Two standing limits on processors, both deliberate:

- they may only **set fields and pass/drop** — never pick channels, split an
  event, or hand back a rendered payload. Routes stay the only authority. Need
  to influence routing? Write a field and let a route match it.
- multiple brains **chain** (N `http` stages, order is semantics) but do not
  run in parallel.

## 3. Downstream — `channels` + `routes`

Channels define pipes; routes decide which events enter which pipes.

```yaml
channels:
  - name: ops-chat
    type: bridge                       # a card MODEL to a chat sidecar (docs/bridge-protocol.md); secret = header signature
    url: http://lark-bridge:9100/
    secret: ${BRIDGE_SECRET}
    max_per_minute: 20                 # rate limit DEFERS (reschedules), never drops
    options: {thread_replies: true}    # an event naming fields.thread_root goes out as a reply in that thread

  # Two markdown dialects from a SHIPPED PLUGIN (examples/plugins/chat_markdown_channels.py,
  # loaded from HOOKRELAY_PLUGINS). Custom-bot webhooks: actions become links (HOOKRELAY_PUBLIC_URL).
  - name: ops-dingtalk
    type: dingtalk                     # markdown; secret = query-string signing
    url: ${DINGTALK_WEBHOOK_URL}
    secret: ${DINGTALK_WEBHOOK_SECRET}

  - name: ops-wecom
    type: wecom                        # markdown; WeCom bots have no signing
    url: ${WECOM_WEBHOOK_URL}

  - name: platform                     # feed a brain downstream, zero code
    type: generic                      # canonical JSON bytes, HMAC over EXACT wire bytes
    url: https://your-platform/v1/webhook
    secret: ${PLATFORM_SECRET}
    signature_header: X-Webhook-Signature   # speak the receiver's dialect

  # Writing a STATUS BACK to the system that raised the work: the same generic
  # channel, told how its receiver wants to be written to. Both keys describe
  # the RECEIVER, which is what a channel is for — the builder owns the message.
  - name: ticket-writeback
    type: generic
    url: ${TICKET_API_URL}
    options:
      payload: raw                     # the receiver's shape is the brain's business
      method: PATCH                    # POST (default), PUT or PATCH — see below
      headers: {Authorization: "Bearer ${TICKET_API_TOKEN}"}

routes:                                # walked by priority, highest first
  - name: high-everywhere
    source: "*"                        # "*" or one source name
    when: {level: [high, critical]}
    send_to: [ops-chat, ops-dingtalk]
    priority: 100
    stop: false                        # true = stop the walk after this match

  - name: everything-to-archive
    source: "*"
    send_to: [platform]
    priority: 0
```

An event matching several routes goes to the UNION of their channels (each
channel once). No route matched → the decision records `skipped · no_route` —
a named outcome, visible on the page, not a mystery.

**`options.method` and `options.headers`** are checked at boot, not at the first
delivery. The method may be `POST`, `PUT` or `PATCH` and nothing else: `GET` is
the verb `/card-action` deliberately refuses to act on, because chat clients
fetch links to build previews, and `DELETE` from a config typo is not a mistake
anybody recovers from. Config headers are merged **under** the pipe's own, so a
channel can add the receiver's credential and can never quietly replace a
signature — and headers are never written to the ledger, which keeps bodies
only.

Delivery semantics (all channel types): outbox row per (event × channel),
exponential backoff 30s·2ⁿ capped at 10 min, 8 attempts, then a visible
`dead` with the last error. A platform's in-body error codes (`code`/`errcode`
≠ 0) count as failures even on HTTP 200.

### Raw mode — the transparent-edge split

Every channel type accepts:

```yaml
options:
  payload: raw          # deliver the ORIGINAL inbound payload, not the summary
  payload_path: card    # optional: a sub-object of it (dotted path)
```

Two recipes this enables:

**Transparent edge (monitoring → hookrelay → your platform)** — the platform
unchanged, its own per-ecosystem adapters keep working; hookrelay adds the ledger, storm
dedup and a named door in front:

```yaml
channels:
  - name: to-platform
    type: generic
    url: https://your-platform/v1/webhook/grafana   # the platform's per-source ingest
    secret: ${PLATFORM_SECRET}
    signature_header: X-Webhook-Signature
    options: {payload: raw}
# edge dedup must not swallow recoveries: put the state in the fingerprint —
# and a name in fingerprint_fields must be one this door really extracts
sources:
  - name: grafana
    fields:
      state: "{state}"
    fingerprint_fields: [title, state]
```

**Finished payloads out (brain → hookrelay → a webhook)** — the brain builds
the exact message and hookrelay passes it through untouched, owning only retry /
rate limit / dead letters (`generic` + `payload: raw`; a bot that wants its own
in-body signing needs the brain to include it — a bridge takes a card model
instead, never a finished payload):

```yaml
sources:
  - name: brain-out
    secret: ${WW_OUT_SECRET}
channels:
  - name: webhook-final
    type: generic
    url: ${CHAT_WEBHOOK_URL}
    options: {payload: raw, payload_path: notification}
routes:
  - {name: brain-to-webhook, source: brain-out, send_to: [webhook-final]}
```

`payload: raw` with a missing/empty path fails INTO the delivery ledger with a
named error — a misconfiguration must never silently deliver an empty body.

## 4. The card's way back — `card_actions`

A notification card can carry buttons. The brain **declares** which actions its
result deserves (that is judgement — see the processed-event contract); this
block decides which of those a deployment actually offers, and where a press
goes. A kind that is absent here is dropped before a button is minted, so a
brain asking for one is making a request, not a guarantee.

```yaml
card_actions:
  silence:                          # the pipe owns silences — no channel needed
    params: {minutes: 60}           # optional: override what the brain asked for
  followup:
    forward_to: probe-action        # a channel; must exist
  approve:
    forward_to: probe-action
  useful:
    forward_to: judge-feedback
  useless:
    forward_to: judge-feedback
  remember:
    forward_to: probe-action        # adopt one queued memory line, in one tap
  handoff:
    forward_to: plan-action         # "act on this plan": the planner hands its report to the runner
  config:                           # the pipe owns its config — no channel needed
```

The kinds: `silence`, `followup`, `approve`, `useful`, `useless`, `remember`,
`handoff`, `config`. Unknown kinds, a `forward_to` naming no channel, and any
kind the pipe does not perform itself (`silence` and `config` are its own)
without a `forward_to` all fail **at boot** — a button that 404s when an
operator finally presses it is worse than no button.

A kind can instead be routed by the door its card came in through,
`forward_by_source: {<source>: <channel>}` — for `approve` on a deployment with
more than one investigator, where a proposal lives in the workdir of the node
that parked it and the press must go back there. The card gets the button only
when its door has an entry, a press for a door without one answers 409 before
its token is spent, and a kind takes `forward_to` or `forward_by_source`, not
both; the doors and channels it names are checked at boot like every other
name. The work deployment routes `approve` from `work-notify` to the runner's
action door and offers it on no other card.

`handoff` is the work shape's approval: a planner that is wired to a handoff
door (`HOOKPROBE_HANDOFF_URL`) declares it on every finished plan, and the
press does exactly what the console's *Hand off* button does — posts the plan,
signed, to the door the runner listens on — with the presser recorded on the
plan's run. Until this kind existed that step needed the console, which the
phone cannot reach.

`config` is how a change to this file is applied when an agent PROPOSED it.
The operator's door files one replacement (`POST /config/proposals`) and hands
people a card carrying the pipe's own diff; the press — *Apply*, and later
*Put it back* — is the only thing that writes the file. The button names the
proposal and the digest of the config with the change in it, so a press
applies what its card showed or nothing: a config edited since the proposal is
left as that edit made it, and a press that cannot act says why without
spending the button. Offer the kind only where the pipe can write its config
and you mean a press in a chat to change where alerts go. A file mounted
read-only — every compose here mounts it so — gets no button, and the card
tells a person to edit the file. Absent, which is how every config here ships,
a proposal is a card to read and nothing else.

### Buttons where a platform calls back, links where it cannot

A bridge sending as an application posts a callback, so its cards carry
buttons. Custom-bot webhooks cannot call back — a bridge in webhook mode, the
DingTalk and WeCom plugins — so there an action is rendered as a **link**
instead, and that needs the pipe's public address: `HOOKRELAY_PUBLIC_URL` for the
plugins, `options.action_link_base` on a `bridge` channel (the pipe puts it in
the envelope). Empty means those channels carry no actions at all, which is the
honest default: a link nobody can reach is worse than no link.

The link lands on `GET /card-action`, which **performs nothing** — it shows a
Confirm button whose POST is the real action. That indirection is not politeness:
chat clients fetch links to build previews, so a GET that silenced an alert would
fire when the card was rendered rather than when a person decided.

This also matters for the `escalation` block below, which asks "did any human
touch this?" and has a card action press as its only evidence. On a deployment
where no press can ever happen — no secret, no enabled kind, or no channel that
can carry one — the escalation sweep **disarms itself and says so in the log**,
rather than reading every alert as ignored and escalating all of them.

`HOOKRELAY_ACTION_SECRET` signs the buttons and verifies them on the way back.
**Empty means no card carries an action at all**, which is the right default: an
unsigned button is a URL anyone in the group chat can press on your behalf. A
token is single-use (a second press answers `already_done`) and expires after
`HOOKRELAY_ACTION_TTL_SECONDS` (default 86400) — a card forwarded into a chat is
a token in everyone's scrollback.

Presses arrive at `POST /card-action`. `silence` and `config` are performed
here; every other kind becomes an event plus a delivery to its channel, so a forwarded press
inherits the retry, the rate limit, the dead letter and the ledger row. The
receiving door verifies the channel's signature, so **the channel's `secret`
must equal the door's own secret** — the same coupling `to-judge` and `to-probe`
already have. Set `HOOKRELAY_CARD_CALLBACK_SECRET` to additionally require the
family's timestamped signature on the callback itself; useful when a gateway
sits in front of the IM platform.

The forwarded body:

```json
{"action": {"kind": "followup", "params": {"prompt": "Why do you believe that?"}},
 "correlation_id": "hr-11", "event_id": 11, "actor": "ou_z", "at": 1787135929}
```

`actor` is whatever opaque user id the platform sent, never a display name.
Every honoured press is a ledger row, and `GET /trace/{event_id}` returns them
under `human_actions` — so the timeline answers "and what did a person do about
it", not only what the machine did.

## 4b. A person touched it — `touch`

```yaml
touch:
  forward_to: to-platform-touch
```

A card press (any `card_actions` kind) and a reply under a card are the two
things only a person does. When `touch.forward_to` names a channel, each is
ALSO delivered there as a normalized event carrying the alert's `reference`
(the sending platform's own id, see `sources[].reference`) — so the platform
can count the touch as the acknowledgement of the incident that alert belongs
to, without anyone pressing a second button. Presses without a reference (a
card about something the platform did not send) are not forwarded; a thread
reply always is, and the platform answers 200 to one it cannot place. Nothing
automatic — a verdict, a report — travels this way.

## 4c. A card waits for an agent — `hold`

An agent working the queue through the operator's door does not reduce
interruptions if the card has already gone out by the time it reads the item.
So a card to the channels people read may wait a short while first:

```yaml
hold:
  minutes: 5                        # the first look: how long a card waits when nobody has taken it
  taken_for_minutes: 20             # the most an agent that took it may keep it, from the card's arrival
  channels: [ops-feishu]            # the channels people read; only a delivery to one of these waits
  sources: [judge-notify, probe-notify]   # the doors whose cards may wait — a list, never a wildcard
  levels: []                        # empty = every level but critical; name them to choose
```

**Off unless written, and a deployment with no agent at the operator's door
should not write one**: there a hold is only every card arriving late.

What a hold is, exactly:

- **A delay, never a drop.** The wait is the delivery's own due time, so the
  worker that sends everything else sends a held card when its window ends —
  whoever took it, and whether or not they came back.
- **Bounded twice.** `minutes` when nobody takes the card; `taken_for_minutes`
  from the card's arrival when somebody does. Taking again cannot move the
  second bound.
- **Decided once, where the event is enqueued.** A retry, an escalation, a
  settled fold and a forwarded press are never held: each is already
  somebody's decision that the thing should go.
- **Never a card somebody handed in under their own name.** A hand-over or a
  wake from the operator's door says who wrote it (`meta.actor`) and IS
  somebody asking for a person; it does not wait, whatever this block lists.
- **`critical` does not wait** unless `levels` names it.

Inside the window, `POST /holds` (admin token) takes one of three moves for an
event's waiting cards: `take` (keep it longer, within the bound), `release`
(send it now) and `withhold` (it need not go — a reason is required). An agent
moves what nobody has taken and what it took itself, never another agent's; a
person moves any. Each move is a row in the press ledger and a hop on the
alert's chain, under the name of whoever made it. A withheld card stays on the
board as `withheld`, with who and why, and `POST /deliveries/{id}/retry` sends
it — the same press sends a card that is still waiting.

The escalation sweep below is the net under this. It asks whether a *person*
touched the alert, and an agent holding or withholding a card is not that: a
deployment that escalates cold alerts still does, to people.

## 5. Nobody was awake — `escalation`

An alert can be judged well, dressed well and delivered well, and still be
ignored because it arrived at 3am. This is the answer to that, and it is
deliberately the smallest one: there is no on-call rotation in this family (see
[the decision record](../../.agents/notes/proposed/2026-08-19-nobody-owns-an-alert-and-no-component-picked-it-up.md)),
so instead of asking *who* should have acted it asks whether **anybody** did.

```yaml
escalation:
  after_minutes: 15
  send_to: [pager]                  # channels; must exist
  levels: [critical, high]          # empty = every level, rarely what you want
```

**Off unless configured.** An escalation nobody asked for is a second alert
about the first alert, in the middle of the night.

"Touched" means a card action was pressed — the `card_actions` ledger is the
only evidence the pipe has that a person was there, which is why this could not
exist before the buttons did. A silence counts, a follow-up counts, a "not worth
it" counts: each of them is somebody awake. A press recorded against the
verdict's card (carrying `hr-<event_id>`) counts for the front-door alert it
belongs to, because that is where the button actually lives.

Three conditions before an alert is eligible, each one load-bearing:

| | why |
| --- | --- |
| it was **delivered** | an alert that never left is not unacknowledged, it is undelivered — and the dead-letter alarm already owns that story |
| it is **untouched** | no card action for it, by event id or by correlation id |
| it has **not escalated** | stamped before the second delivery is enqueued, so a cold alert escalates once and not once per worker tick |

The escalation is an ordinary delivery against the **same event**, so it
inherits the retry, the rate limit, the dead letter and the ledger row — and the
board reads it as what it is: this alert, sent somewhere else, later. It is not a
new event, because a second event about the first one makes the ledger lie about
how many alerts arrived.

Unconfigured, misrouted or impossible values fail **at boot**, like every other
name in this file.

### Retention

`HOOKRELAY_RETENTION_DAYS` (default 14, `0` = keep forever): an hourly sweep
purges events older than the window **whose deliveries are all settled** — a
queued promise is never deleted out from under the worker. Expired silences go
with them, the card presses of events that are gone, and config proposals that
old.

**Custom channel**: a plugin file with

```python
from hookrelay import registry


@registry.channel("pagerduty")
def build(channel, message, now):
    # message: event_id, source, title, body, level, fields, received_at
    return channel.url, {"summary": message["title"]}, {}
```

`message` is the normalized event; return `(url, dict_or_bytes, headers)` —
return BYTES when you sign, so the signature covers exactly what is sent.
