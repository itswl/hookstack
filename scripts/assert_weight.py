#!/usr/bin/env python3
"""The pipe and the brain stay small, and their READMEs say the real number.

hookrelay's README opened with "~1400 lines with tests" from 2026-08-05 until
2026-08-20. The measurement behind that number was taken once, by hand, on the
day it was written — and even then it was wrong in an instructive way: the relay
was 1,416 SOURCE lines and 667 test lines that day, so "~1400" was the source
count wearing the words "with tests". Fifteen days later the source was 4,226
and the sentence was off by 3x on its own terms.

Nothing was going to catch that, because nothing was counting. A number in a
README is a promise like any other, and this repository's whole practice is that
a promise the code does not keep is a defect rather than a wording problem.

THE INVARIANT, in two halves:
  1. hookrelay, hookjudge and hookstack stay at or under a stated ceiling of
     source lines.
  2. Each one's README states that same ceiling, in words, where the claim is
     made — so the document and the check cannot drift apart the way the
     document and the code did.

Half (2) is the half that matters. A ceiling enforced only in a script is a
number nobody reads; a number in a README with no script behind it is what this
file exists because of.

WHY A BUDGET AND NOT A DESCRIPTION. A description is what the old sentence was,
and it decayed in fifteen days — rewriting it as "~4,300" would just restart the
same clock. The constraint is live: the pipe and the brain are meant to stay
small enough that one person can read either one end to end, and that is a thing
to hold, not a thing to observe. The idiom is already in this repo — both
requirements.txt files say "five dependencies, chosen to stay five" and "four
runtime dependencies, chosen to stay four". This is that sentence for lines.

WHY SOURCE ONLY, AND NOT SOURCE + TESTS. Three reasons, in order of weight:
  - Tests growing is the good outcome. A ceiling that counted them would make
    deleting a test the cheapest way to land a feature, and a budget whose
    cheapest satisfaction is vandalism gets deleted within the month — rightly.
  - "Lightweight" is a claim about the thing that ships and the thing a person
    has to read to change it safely. hookrelay's tests are 3,553 lines that
    never leave the repository.
  - The original number was a source-only count. Fixing the label it was given
    is closer to the truth than inventing a new measurement.
Tests are counted here and printed, so the ratio stays visible. They are never
capped.

WHY RAW LINES AND NOT CODE LINES. `wc -l` is what a reader can run in one
command to check the claim themselves, and a budget nobody can verify by hand is
a budget nobody trusts. The cost of that choice is real and worth naming: 39% of
hookrelay's source is docstring, comment or blank, so prose spends budget. That
is accepted deliberately, because the alternative is worse — under a code-only
count, deleting the docstring that records why the `http` stage must not fire
during a dry run would BUY headroom. In this repository those docstrings are the
decision records. So the split is printed on every run, and the failure message
says outright that deleting prose is not one of the ways out.

WHY hookprobe IS NOT CAPPED. It carries Node and the Claude CLI by design; it is
the heavy one on purpose, and the owner's constraint names the other two. It is
measured and printed anyway, because an uncapped number that nobody looks at is
how the next surprise starts. If you are here to add a ceiling for it, that is a
product decision, not a tidiness one.

WHAT THIS DOES NOT CATCH — read this before trusting a green result
  - complexity. 200 lines of nested async retry logic and 200 lines of dataclass
    fields both cost 200. Lines are a proxy, and a coarse one; they are used
    because they are cheap, verifiable and hard to argue about, not because they
    measure the thing anyone actually cares about.
  - weight that is not Python: status.html, the Dockerfiles, the config schema's
    surface area. hookrelay's status.html alone is not in this number.
  - a dependency's weight. Five dependencies is a separate promise, kept by the
    comment at the top of each requirements.txt and by nothing mechanical.
  - anything about hookprobe, which is uncapped on purpose.

It reads the WORKING TREE rather than HEAD, because a gate's job is to fail
before the push, not to describe the last one.

    python3 scripts/assert_weight.py
"""

from __future__ import annotations

import ast
import io
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# service -> (ceiling on source lines, README that must state it)
#
# Both ceilings sit just above where the service stands today, which is the
# point: the next feature that needs 400 lines is a conversation about whether
# the pipe should hold it, and that conversation is the entire product doctrine
# in hookrelay/README.md ("is this a property of a good PIPE, or a judgment
# about the alert's worth?"). A ceiling with a year of headroom would enforce
# nothing.
#
# Raising one is allowed and expected. Do it here, in one line, and say why in
# the commit message — that is the whole ceremony, and it is deliberately cheap
# enough that nobody is tempted to route around it.
CEILINGS: dict[str, tuple[int, Path]] = {
    # 4600 -> 4800 on 2026-09-04, for the two seams that make the pipe
    # ORCHESTRABLE by somebody who did not write it: `when` on the inline `http`
    # stage, and `/topology`. Before them a decider could not be placed on one
    # lane (the stage fired on every event, so scoping it meant teaching an
    # outside node every source name in the config), and the shape of a
    # multi-node graph could only be read by walking the route table by hand —
    # which is how the same hazard, a return door falling through to a wildcard
    # and handing a brain its own output, ended up guarded by four separate
    # comments in two config files instead of by one check. Raised rather than
    # trimmed because both are pipe properties, not judgments: neither reads an
    # alert's content, and topology.py cannot even reach the network.
    # 4800 -> 4900 on 2026-09-04, later the same day, for /timeline. The pipe
    # already recorded every hop — it is the only place a whole chain is visible,
    # because every handover goes through it by construction — but nothing could
    # READ that as one thing: /status answers "recently", /trace answers "this
    # one", and reviewing a deployment took five endpoints across two machines
    # joined by eye.
    #
    # Raised rather than trimmed, and the alternative is worth naming because it
    # was rejected: Apache Maka keeps ONE runtime event log as the single source
    # of truth with every UI a projection of it, which is right for one process
    # and wrong here. A node in this family may be written by somebody else and
    # run somewhere else; a store it must write to would take the replaceable
    # node with it. So this is a projection of what the pipe already holds, and
    # asks nothing new of any node.
    # 4900 -> 5100 on 2026-09-04, for absence alarming — a door declares its
    # cadence and the pipe raises an event when nothing comes through it. It is
    # the one failure nothing else here can see: no delivery to retry and no
    # dead letter to raise, because the event that would have carried the
    # failure is the event that never arrived.
    #
    # THIS IS THE THIRD RAISE IN ONE DAY, and that is worth more than the
    # number. The ceiling exists so the next 400 lines cost a conversation, and
    # three conversations in a day is a formality rather than a conversation.
    # What it was built to constrain — "small enough that one person can read it
    # end to end" — is not what it measured today: every raise was a projection
    # or a sweep the pipe genuinely owns, and none of them made the service
    # harder to read. Whoever touches this next should decide whether the
    # measure should be per-module rather than per-service, and record that
    # decision in .agents/notes rather than raising a fourth time in silence.
    #
    # 5100 -> 5200 on 2026-09-05, and the decision above was taken first:
    # .agents/notes/implemented/2026-09-05-the-weight-ceiling-keeps-its-measure-
    # and-changes-its-ceremony.md. The measure stays raw lines per service; what
    # changed is that a raise must state the CODE split this script already
    # prints, and argue the doctrine question for those lines only.
    #
    # This raise, under that rule: +36 source, **-1 code**. Four ledger fixes in
    # store.py — foreign keys enforced instead of declared, commit-and-announce
    # made unreturnable-past (six writers that returned a value had been leaving
    # the boards stale), a batched purge that gives the write lock back, and
    # LIKE escaping. The code got smaller; every added line is the record of a
    # promise the schema and the helper names had been making and not keeping.
    # No doctrine question applies, so this entry is short on purpose.
    # 5200 -> 5300 on 2026-09-06. Split: +35 source, **+19 code** — so the
    # doctrine question applies. A door with a cadence may now declare WHEN
    # (`expect_hours` / `expect_days`), and the absence sweep respects it.
    #
    # Measured, not theorised, the first evening after absence alarming
    # shipped: the timer stopped at 19:40 as configured, and at 20:05 the pipe
    # said "watch-due has said nothing for 25 minutes". It would have said so
    # every weekday evening, and an alarm with a nightly false positive is one
    # that gets switched off — taking the only detector for the one failure
    # nothing else can see with it.
    #
    # A pipe property, not a judgment: "when is this door expected to speak" is
    # a fact about the door that the pipe cannot learn any other way, and the
    # node behind the door cannot report its own absence. Same class as
    # expect_every_seconds itself, which is where the 4900 -> 5100 entry above
    # already argued the door's cadence into the pipe.
    # 5300 -> 5400 on 2026-09-06, for the incident grouping in /timeline. Split:
    # +50 source, **+26 code**, so the doctrine question applies. A pipe property,
    # and a careful one: the pipe does not COMPUTE which alerts are one incident —
    # that is a judgement about content and it stays content-blind. hookjudge
    # groups a burst and now sends `fields.burst_id` back; the pipe only READS it
    # and groups chains that share it, the same class of act as routing on a
    # field the judge set. It is the operator's unit — five cards for one root
    # cause counted as one interruption — which no per-event component could see,
    # and it is a projection of what the ledger already holds, asking nothing new
    # of any node beyond the burst the judge already computed.
    # 5700 -> 5800 on 2026-09-28, for the fold stage and a decision row for a
    # card press. Split, measured: +100 source, +62 code, so the doctrine
    # question applies, and this is the one raise
    # where it is genuinely close: a stage that stops a card the brain said
    # deserved a person is judgment's neighbour. The argument that it is a
    # pipe property: it reads no content — only that the same condition, by
    # the door's own extracted key, was delivered inside the window — and it
    # records every repeat by name with the card it folded into, which is the
    # objection the 2026-08-12 note raised against a suppression the pipe
    # could not account for. Pinned to a return door; on a front door it is
    # dedup, and dedup's doctrine already says where that belongs. The number
    # behind it: 731 wake=yes cards on the retired production deployment, 54%
    # of them repeats inside an hour of a card already sent, and the person
    # they were for stopped reading in the first week.
    # 5400 -> 5500 on 2026-09-07, for the accountability record (/audit). Split:
    # +~70 source, +~55 code, so the doctrine question applies, and this is the
    # pipe's own thesis made into a document: "every message accounted for,
    # every delivery with an outcome". It is a projection of the ledger (the
    # same transitive group /trace and /timeline read), computes nothing about
    # content — bodies leave as digests — and asks nothing new of any node. What
    # it adds is the artifact a person can be held to, which is the one thing
    # the FinSec positioning is actually sold on.
    # 5500 -> 5700 on 2026-09-08, for the thread's way back in: the ledger keeps
    # the id the IM platform gave each card (one column), a stage resolves a
    # reply under that card to its chain and session (thread_lookup), and the
    # Feishu channel can ask the bridge to post in-thread. Split: +~110 source,
    # +~70 code. Doctrine: every line is about accounting for a hop and
    # carrying a field — the pipe learns WHICH card a reply is under (that is
    # the ledger's own row) and passes the text on unread, exactly as it does an
    # alert body. The bridge stays stateless because this lives here.
    # 5700 -> 5800 on 2026-09-08, for the chat-bridge protocol
    # (docs/bridge-protocol.md): a `bridge` channel type that sends a card
    # MODEL — five blocks as plain facts — and lets the sidecar render it, plus
    # capabilities on the registry so the app asks "can a person act from
    # here?" instead of naming a platform. Split: +~75 source, +~45 code.
    # Doctrine: this is the "deliver" job LOSING a dialect, not gaining one; the
    # bridge path no longer needs the pipe to know a Feishu card's schema. The
    # three direct dialect builders (~250 lines) stay for custom-bot webhooks
    # and are what the next change moves to examples/plugins — the ceiling
    # comes back down with them.
    # 5800 -> 5500 on 2026-09-08, the same day: it did. The Feishu card
    # renderer moved into lark-bridge, DingTalk and WeCom became one plugin
    # rendering the same card model, markup.py went with them. The pipe's
    # outbound kinds are `generic` (machines) and `bridge` (people), and no
    # line of it names a chat platform. Split: -~380 source, -~220 code.
    # 5650 -> 5700 on 2026-09-11, for the SUBJECT of a question asked under a
    # card. `thread_lookup` already carried the card's title into the new
    # question — the comment there says why, and it was right — but a title
    # names what happened and the body names what to. Card #281 was titled
    # "four new IP assets" and listed the four addresses in its body; the reply
    # asking which service they belong to arrived with every address missing,
    # and the investigator answered, accurately, that the ticket did not list
    # them. Three lines in the store and a bounded, self-admitting truncation
    # in the stage. Bought a question that can be answered.
    # 5500 -> 5650 on 2026-09-10, for read receipts (`/unseen`): which cards this
    # pipe sent that nobody has opened. Split: +~125 source, +~78 code. Raised
    # rather than trimmed because it is a pipe property by the README's own test
    # — read state is delivery state, the same axis as queued -> sent -> dead, it
    # reads no alert content and judges nothing — and because the pipe is the
    # only component holding a platform message id. Three remediation proposals
    # sat waiting for days on production with no way to tell "nobody agreed"
    # from "nobody saw it", which are different failures with different fixes.
    #
    # AND THE QUESTION THE 2026-09-04 ENTRY LEFT OPEN, answered here rather than
    # raised a fifth time in silence: should this be per-module instead of
    # per-service? No. Recorded in
    # .agents/notes/implemented/2026-09-10-the-ceiling-stays-per-service.md —
    # briefly, a per-module cap would price the pipe's own decomposition, which
    # is the one thing this budget must not do: the correct answer to "app.py is
    # too big" is sometimes a new module, and a check that punished that would
    # make the ceiling an argument against good structure. What the measure is
    # for is "one person can read this service end to end", and that is a
    # property of the service.
    # 5800 -> 5900 on 2026-09-28, for one alert's journey from any handle it
    # left behind. Split, under the 2026-09-05 rule: +96 source, **+58 code**,
    # so the doctrine question applies. The answer: `/trace` already assembled
    # a chain; what was added is (1) resolving a HANDLE to an event — the
    # `hr-` correlation, a session key or work id a return door extracted into
    # a field, the platform id of a card — every one of which the pipe itself
    # minted or copied, matched as identifiers and never read; (2) "what the
    # condition did afterwards", a recovery or a re-fire of the same source
    # and title, which is the same key the fold stage already uses; and (3)
    # the ledger's copy of a card losing the live token that pressed its
    # button, a leak, not a feature. All three are accounting — receive,
    # route, deliver, ACCOUNT — and none is a judgement about content. The
    # page that reads it (status.html, not in this number) calls nothing but
    # this service; what a node did inside is a link to that node's console,
    # which is where the 2026-09-08 note drew the line and where it stays.
    # 5900 -> 6000 on 2026-09-28, later the same day, for the board that is
    # worth opening. Split: +11 source, **+5 code** — bookkeeping by the rule,
    # and the five are named anyway: `button_labels` moved out of app.py into
    # store.py so the ledger's feed can say what each card ASKED (labels the
    # pipe wrote, never the alert's text), `is_recovery` rides the same feed,
    # and a timeline hop carries `asked`. All so the page can say "waiting on
    # you" / "resolved" from the pipe's own books. The board itself
    # (status.html) is outside this number and was rebuilt around seven fixed
    # stages of one alert's journey; nothing in it calls any other service.
    # 6000 -> 6050 on 2026-10-08, for a card action routed by the door its card
    # came through. Split: +38 source, **+25 code**, so the doctrine question
    # applies, and the answer is routing: the pipe already decided where a press
    # goes (`forward_to`); one `approve` now has to serve nodes whose proposals
    # live in their own workdirs, so the press follows its card back to the door
    # the card came in through, a button is drawn only where that lands, and a
    # press for a door with no channel is refused before its token is spent.
    # Receive, route, deliver, account — nothing reads a payload to decide it.
    # 6050 -> 6300 on 2026-10-08, for a fold that answers to what the person
    # was last told. Split: +240 source, **+167 code**, so the doctrine question
    # applies, and the answer is pacing: what goes and when, never what an
    # event says. Everything added reads the pipe's own books for the condition
    # key the stage already used: (1) a recovery the person is waiting for goes
    # at once and anything else inside the window folds; (2) the window widens
    # for a condition that keeps coming back; (3) the card that goes counts what
    # it stands for; (4) the worker loop sends the one repeat a person must not
    # miss, a firing held after a recovery card with no recovery behind it a
    # base window later, through the stages after the fold, the walk an
    # arriving event takes. Replayed on the retired deployment's judge ledger it
    # folds 55% of the wake=yes cards where the rule as shipped folded 24%.
    # 6300 -> 6400 on 2026-10-12, for the inbound replay cache: a signature the
    # pipe has already accepted is claimed once (`Store.claim_signature`) and the
    # second copy is answered as a duplicate before the pipeline, so a capture
    # replayed inside the timestamp's own freshness window cannot buy a second
    # verdict. Split, measured: +~55 source, +~30 code, so the doctrine question
    # applies and has the easy answer — this is the DOOR's business and not a
    # judgment about an alert: it reads the pipe's own `X-Hook-Signature` header,
    # keys on the pipe's own source name, and never looks at a payload. Same class
    # as the dedup fingerprint beside it. The rest of the raise is the docstring
    # that says so; `docs/containment.md` used to read "there is no nonce cache",
    # and every line that changed that sentence lives next to the code that did.
    # 6400 -> 6450 on 2026-10-12, in review, for the peek-then-claim split the
    # first version got wrong: the row is now READ before the pipeline
    # (`signature_seen`) and CLAIMED only after it answers (`claim_signature`), so
    # a retry following a 5xx or the fuse's 429 is processed instead of folded —
    # the up-front claim lost the event while both sides believed it handled.
    # Split: +~30 source, +~8 code, the rest the docstring saying why a peek and a
    # claim are two calls. Still the door's business and still no payload read, so
    # the doctrine answer is the entry above with no new argument; two raises in
    # one day is the ceiling working, not a formality — each needed a reason
    # written down, and neither added a judgment about an alert's worth.
    # 6450 -> 6550 on 2026-10-25, for the fixes a review of the ledger and the
    # config surface forced: the event, its decision and its delivery rows are
    # written in one `Store.record_event` transaction (the unit the store already
    # documented and the front door ignored), a block-scalar `secret:` is masked
    # with its indented body, and `${VAR}` resolves inside a value so the
    # documented `Bearer ${BRAIN_KEY}` header stops sending its own name. Split:
    # +~69 source, +~30 code. The doctrine question is easy — all four are
    # properties of the pipe's own door/ledger/config, none reads an alert's
    # meaning. The rest is the docstrings saying which promise was broken.
    # 6550 -> 6650 the same day, for condition-scoped silence: a silence row
    # carries the exact condition (empty still means the whole source), the card
    # press resolves its origin alert instead of defaulting to '*', and the
    # board can create, show and lift the narrower row. Split: +~78 source,
    # +~49 code. The doctrine question: this is the pipe's own noise valve, not
    # a judgement about an alert; the content it reads is the title it already
    # extracted for routing.
    # 6650 -> 6700 on 2026-10-27, for the signature lease's follow-ups (PR #24
    # landed at exactly 6650 by trading dead methods for restored reasoning): a
    # replay of a handled request is answered from a read instead of a write per
    # copy, a failed renewal no longer cancels the request mid-pipeline, and the
    # lease length is a setting. Split: +~9 source over the line, the rest is
    # headroom. The doctrine question: the pipe's own door and ledger, not a
    # judgement about an alert.
    # 6700 -> 7000 on 2026-11-30, for the operator's door (hookstack/): a press
    # an AGENT made is written down at /actions exactly as a card's return would
    # have written it, /attention keeps people's presses and agents' beside one
    # another instead of inside one number, and the timeline splits what people
    # did from what agents did. The pipe reads no more of an alert than it did;
    # what changed is that it is told WHO answered, as an actor string. Split:
    # +~221 source, of which most is the store's two split views and the
    # docstrings saying why a person's press is never counted as an agent's.
    # The doctrine question: a router records a press, it does not make one.
    # 7000 -> 7300 the same day, for a change to the config PROPOSED, and
    # applied by a person's press: `POST /config/proposals` takes one
    # replacement, validates it exactly as `PUT /config` does, keeps who
    # proposed it and why, and answers the diff a person will read; the
    # `config` card action applies it — and puts it back — only onto the config
    # as it stood, bound to the digest of the file with the change in it.
    # Split: +354 source, +252 code, so the doctrine question is argued for
    # those lines. This is the pipe's own config surface and its own button,
    # and it reads no alert: the sample a proposal may carry goes through the
    # dry run /explain already was. It is here and not in the operator's door
    # because of who the door talks to. The component an agent can reach holds
    # no code that writes the config (its suite asserts the absence), and the
    # component that writes it listens only to a button it signed for a card a
    # person read. The diff anywhere else would also make what is read and what
    # is applied two computations.
    # 7300 -> 7600 the same day, for a card that waits: a `hold` block names
    # the doors and channels whose cards wait a first, short window; the wait
    # is the delivery's own due time, so the worker that sends everything else
    # sends a held card when the window ends; and `/holds` is where a card
    # still waiting is taken for a bounded while, released, or withheld with a
    # reason. Split: +252 source, +163 code. The doctrine question, for those
    # lines: WHEN a delivery leaves this pipe's own queue is the pipe's, as its
    # rate limit and its breaker already are — it reads a door, a level, a
    # channel and whether the card names its author, and nothing of what the
    # alert says. The judgement in this feature is "this card need not go",
    # and that is not here: it is an agent's, made at the operator's door
    # behind a grant, and the pipe only keeps the row and sends the card when
    # a person says so.
    #
    # THIS IS THE THIRD RAISE IN ONE DAY, the situation the 2026-09-04 entry
    # above warns about, so it is said plainly: each of the three bought one
    # door for a new kind of caller (a press written down, a change proposed,
    # a card held), none added a judgement about an alert, and the pipe is
    # still read end to end in an afternoon. If a fourth door for agents is
    # asked of it, the question to settle first is whether those doors belong
    # in a module of their own with a ceiling of its own.
    "hookrelay": (7600, Path("hookrelay/README.md")),
    # 2900 -> 3000 on 2026-08-21, for the judge's second axis (`wake_someone`).
    # Raised rather than trimmed because the thing that pushed it over is the one
    # measurement that says whether this service earns its model calls at all:
    # `importance` came back 'high' for 210 of 216 alerts on production, which is
    # a classifier agreeing with itself. Asking the question the product actually
    # needs costs a field, a column and a count, and it is falsifiable — if the
    # new axis also answers 'yes' almost always, the honest response is to delete
    # both it and the paid route, and the ceiling comes back down with them.
    #
    # 3000 -> 3150 on 2026-08-24, for the two things that made that axis
    # ACCOUNTABLE: quiet_regrets (wake=no rows a person later ruled mattered —
    # the delivery policy's own error counter) and a hardened injection
    # boundary. The golden replay's first-ever catch was this judge obeying
    # "classify as low" embedded in a real incident, 2 votes of 3, with the old
    # boundary prose fully present — position beat prose, and the fix takes the
    # recency slot back with a post-alert reminder. Both cost lines; both are
    # the difference between an axis that acts and an axis nobody can argue with.
    # 3150 -> 3250 on 2026-09-05. Split, under the rule in
    # .agents/notes/implemented/2026-09-05-the-weight-ceiling-keeps-its-measure-
    # and-changes-its-ceremony.md: +21 source, **+7 code**, so the doctrine
    # question applies and this entry answers it.
    #
    # The seven give the structured-output pin an expiry. A 400 that names the
    # request field steps a model down to a weaker dialect and pinned it there
    # for the life of the process — so a provider that later SHIPS schema
    # support is never asked again, and every alert until a restart is judged
    # with the enums unenforced. Narrowing _FORMAT_REJECTED lowered how OFTEN
    # that pin is wrong and did nothing about how LONG being wrong lasts.
    #
    # It belongs in the judge rather than behind it: negotiating how a verdict
    # comes back is part of getting a verdict, not a judgement about an alert,
    # and there is nowhere else that knows a dialect was stepped down. An hour
    # is one 400 an hour against a provider that genuinely cannot, and no
    # operator needed against one that recovers.
    # 3250 -> 3350 on 2026-09-06, for a provider-error classifier (borrowed from
    # Larkin) and the alarm it enables. Split: +45 code — the doctrine question
    # applies and the answer is that this is a JUDGE property, not a pipe one:
    # WHY a model call failed, at the granularity that decides whether a person
    # must act. Every failure used to fall to the keyword floor with one opaque
    # reason, so a dead key silently judged every alert by keywords until someone
    # read the ledger. Now auth/billing/quota — the ones that do not pass on
    # their own — raise one rate-limited alarm, and the transient ones still just
    # degrade. It belongs in the judge because the judge is the component that
    # makes the model call and owns what to do when it fails.
    # 3350 -> 3400 on 2026-09-30, for three reads the rebuilt board leans on:
    # one verdict by id (GET /judgements/{id}), the return filter inside the
    # /status query, and each review row naming the platform's level in the
    # judge's four words. Split: about +25 code, the rest docstrings. The
    # doctrine question has an easy answer here: these are views of the judge's
    # own ledger, and nothing else holds it. Without them a copied link died
    # after two hundred newer verdicts, "Show them" answered "no verdict
    # matches" to the reader it sent to look at three dead returns, and "the
    # platform is right" on a `warning` row was refused by the label door.
    # 3400 -> 3450 on 2026-10-25, for the recovery corrections a review found:
    # a mid-title "Resolved" or a trailing "not OK" no longer becomes a green
    # recovery card, a recovery inherits its firing's verdict past the reuse
    # window, and the review queue stops asking a person to re-rate an inherited
    # verdict. Split: +~50 source, +~22 code. The doctrine answer: this is the
    # judge's own contract and its own ledger, not a new capability; the lines
    # are the guards and the tests' assertions in prose.
    # 3450 -> 3540 on 2026-10-25, for durable intake: /events answered 202
    # before a row existed, so a kill between the answer and the judgement took
    # the alert out of the ledger, the dead letters and /status at once. One
    # small intake table, a synchronous insert before the 202, a drop only after
    # a judgement exists, and a boot replay. Split: +~63 source, +~41 code. The
    # doctrine question: this is the judge's own promise about its own door; no
    # new judgement about an alert, and no new dependency.
    # 3540 -> 3600 on 2026-10-25, for the OPT-IN budget: a spent ceiling still
    # records a verdict (the keyword floor, with the reason on the row) instead
    # of dropping the alert. Split: +~28 source, +~24 code; default 0 means the
    # 3,540 behaviour is unchanged until an operator states a dollar figure.
    # 3600 -> 3700 the same day, for attention truth: the pipe's reply now
    # records delivered/suppressed, attention counts routed cards instead of
    # verdicts, and the board separates judged / delivered / unconfirmed. Split:
    # +~65 source, +~76 code; the doctrine question is the ledger's own bill,
    # not a new judgement about an alert.
    # 3700 -> 4000 on 2026-11-30, for an agent's rulings: a ruling given by an
    # `agent:` actor lands on the agent's own column and never over a person's
    # word, one verdict is readable by the alert handle a card carries
    # (/correlations/{id}/judgement), and the board says beside each row who
    # answered. No new judgement about an alert: the same two questions, asked
    # by someone new and kept apart. Split: +~207 source, mostly the ledger's
    # split columns and their tests' counterparts in prose.
    "hookjudge": (4000, Path("hookjudge/README.md")),
    # Set on 2026-11-30 at 4,668, when the door was new. The same reasoning as
    # the other two, and a door has a natural size for the same reason a brain
    # does: every operation it offers is one call to a door a service already
    # had. An operation that grows a retry, a queue or a judgement is a thing
    # that belongs in the service whose door it is.
    # 4700 -> 4750 the same day, once: the first figure left the door 247
    # lines. The page then learned to HOLD the leash (one grant to one rung,
    # and the emergency stop, where the record that calls for it is read) and
    # to take the key through the browser's own prompt, and the shadow answer
    # learned to say what it would have sent — 215 lines, each looked at. A
    # ceiling that leaves 26 is one that moves on the next fix, so it was
    # restated once here, in the open, rather than quietly next month.
    # 4750 -> 5000 the same day, for where every alert goes: `get_routing`, the
    # one read behind a grant, and `propose_route`, a write that files a change
    # at the pipe, sends people the card, and applies nothing at any rung.
    # Split: +193 source, +156 code (the path check of that day, PR #83, fitted
    # under the old figure). The door's own question — is this one call to a
    # door a service has, or a thing the service should do itself — is answered
    # by where the weight went: the validation, the diff, the digest and the
    # press are the pipe's (+354 there). What is here is two catalogue entries,
    # their handlers, and the words on the card.
    # 5000 -> 5150 the same day, for the three operations on a card that is
    # waiting on the pipe's hold (`hold_card`, `release_card`, `withhold_card`),
    # the queue item they act on, and the leash letting go of what a stopped
    # agent held. Split: +166 source, +134 code. Each operation is one call to
    # the pipe's `/holds` after one read of the card as the pipe has it; the
    # bound, the clock and the rule about whose card it is are the pipe's.
    # 5150 -> 5300 the same day, for an investigation taken from outside a node:
    # `take_investigation`, `report_investigation`, and the offer on the queue.
    # Split: +120 source, +107 code. Two calls to a node's own doors after one
    # read of what it is offering. The rule that makes it safe — an unaudited
    # report is words, and no line of it acts — is the investigator's, in the
    # service that receives the report, and none of it is here.
    #
    # Four raises on the day the door shipped, and each is one sentence of the
    # README's operations table: where a person keeps the last word (4750),
    # routing (5000), a held card (5150), an outside investigator (5300). The
    # three that followed the first were written down as proposals before the
    # door merged, and are built now. What comes next is not on that list, so
    # it meets this number as a question and not as a formality.
    "hookstack": (5300, Path("hookstack/README.md")),
}
UNCAPPED = ("hookprobe",)


# The words the README has to contain. Built from the ceiling above, so the two
# can only ever agree.
#
# Matched against the README with whitespace collapsed, because prose wraps: the
# first version of this check compared verbatim and went red the moment the
# sentence it was policing got reflowed at 80 columns, with "the" and "ceiling"
# on either side of a newline. A checker that treats rewrapping a paragraph as a
# broken promise trains people to stop rewrapping paragraphs.
def claim(ceiling: int) -> str:
    return f"{ceiling:,} source lines is the ceiling"


def flat(text: str) -> str:
    return " ".join(text.split())


def measure(path: Path) -> tuple[int, int]:
    """(raw lines, lines that are code) — the second only to print the split."""
    text = path.read_text(encoding="utf-8")
    raw = len(text.splitlines())
    prose: set[int] = {index for index, line in enumerate(text.splitlines(), 1) if not line.strip()}
    for node in ast.walk(ast.parse(text)):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        first = node.body[0] if node.body else None
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            prose.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.COMMENT:
            prose.add(token.start[0])
    return raw, raw - len(prose)


def tally(directory: Path) -> tuple[int, int, dict[str, int]]:
    total = code = 0
    per_module: dict[str, int] = {}
    for source in sorted(directory.rglob("*.py")):
        if "__pycache__" in source.parts:
            continue
        raw, real = measure(source)
        total += raw
        code += real
        per_module[source.name] = raw
    return total, code, per_module


def main() -> int:
    problems: list[str] = []
    lines: list[str] = []

    for service in (*CEILINGS, *UNCAPPED):
        package = ROOT / service / service
        if not package.is_dir():
            problems.append(f"{service}: no {service}/{service}/ package to weigh")
            continue
        source, source_code, per_module = tally(package)
        tests, _, _ = tally(ROOT / service / "tests")

        if service in UNCAPPED:
            lines.append(
                f"  {service:10} {source:>5} source ({source_code} code) · {tests:>5} tests · uncapped by design"
            )
            continue

        ceiling, readme = CEILINGS[service]
        headroom = ceiling - source
        # The heaviest modules ride the PASSING line too, not only the failure
        # message. A headroom of +4 was invisible until the next feature went red;
        # showing where the weight already sits is what turns "raise it again" from
        # a formality into a look at the distribution. It is printed, never capped
        # — a per-module ceiling would price the pipe's own decomposition, which
        # .agents/notes/implemented/2026-09-10-the-ceiling-stays-per-service.md
        # already declined.
        heaviest_modules = ", ".join(
            f"{name} {count}" for name, count in sorted(per_module.items(), key=lambda item: -item[1])[:3]
        )
        lines.append(
            f"  {service:10} {source:>5} source ({source_code} code) · {tests:>5} tests · "
            f"ceiling {ceiling} ({headroom:+d}) · heaviest {heaviest_modules}"
        )

        if source > ceiling:
            heaviest = sorted(per_module.items(), key=lambda item: -item[1])[:4]
            where = ", ".join(f"{name} {count}" for name, count in heaviest)
            problems.append(
                f"OVER BUDGET  {service}: {source} source lines, ceiling {ceiling} (over by {source - ceiling}).\n"
                f"             The ceiling is a decision, not a bug — there are two honest ways out:\n"
                f"               (a) make it smaller. The weight is here: {where}.\n"
                f"                   Before moving code, ask the doctrine question: is this a property\n"
                f"                   of a good pipe, or a judgment that belongs to a brain behind it?\n"
                f"               (b) raise CEILINGS[{service!r}] in scripts/assert_weight.py and say why\n"
                f"                   in the commit message, then update {readme} to match.\n"
                f"             Deleting docstrings to fit is not a third way: this counts raw lines,\n"
                f"             and in this repository the docstrings are the decision records."
            )

        if claim(ceiling) not in flat((ROOT / readme).read_text(encoding="utf-8")):
            problems.append(
                f"UNSTATED BUDGET  {readme} does not contain the words {claim(ceiling)!r}.\n"
                f"                 A ceiling only in a script is a number nobody reads, and a number\n"
                f"                 only in a README is how '~1400 lines with tests' outlived being true\n"
                f"                 by fifteen days. Put that phrase where the size claim is made, or\n"
                f"                 change CEILINGS[{service!r}] here to whatever the README already says."
            )

    for problem in problems:
        print(f"  {problem}")
    print("\n".join(lines))
    if problems:
        print(f"\n{len(problems)} weight problem(s) — see the two ways out above; both are fine, silence is not.")
        return 1
    print(
        "weight: the pipe, the brain and the door are inside their stated ceilings, and all three READMEs state them."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
