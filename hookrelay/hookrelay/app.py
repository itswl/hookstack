"""HookRelay — receive webhooks, decide, fan out. The FastAPI wiring.

Endpoints:
    POST /hook/{source}   inbound door (per-source HMAC)
    GET  /status          queue health + recent decisions (read token)
    POST /silences        quiet a source or everything (admin token)
    DELETE /silences/{id}
    POST /card-action     a button pressed on a card (signed token)
    POST /actions         a press that happened off a card, written down (admin token)
    POST /config/proposals  one change to the config, for a person to apply from a card (admin token)
    GET  /healthz
"""

from __future__ import annotations

import asyncio
import contextlib
import difflib
import errno
import hashlib
import html
import json
import logging
import mimetypes
import os
import tempfile
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import yaml
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from hookrelay import actions, channels, metrics, registry
from hookrelay.actors import agent_name, is_agent
from hookrelay.alarm import SelfAlarm
from hookrelay.breaker import CircuitBreaker
from hookrelay.config import Config, ConfigError, Source, _warn_posture_mix
from hookrelay.delivery import process_due
from hookrelay.fuse import StormFuse
from hookrelay.live import Live
from hookrelay.pipeline import handle_hook, record_storm_suppressed, settle_folds
from hookrelay.security import replay_token, token_ok, verify_signature
from hookrelay.settings import Settings
from hookrelay.store import _ACTION_SOURCE, Store, button_labels, now_ts
from hookrelay.timeline import render as render_timeline
from hookrelay.topology import render as render_topology

# A `secret:` whose value is written out rather than referenced is masked; an
# empty one and a ${REF} are not — the one thing this must never do is mask an
# unsigned door into looking like a signed one, so those are decided in the code
# below and not filtered after a pattern has already matched.
#
# No pattern is involved: the text is read with string methods. It is no longer
# only the operator's own file — a proposed change to the config goes through
# it (`/config/proposals`) — and the patterns this replaced took time quadratic
# in a run of blanks after `secret:`, which a caller could choose.


def _after_secret_key(bare: str) -> int:
    """Where the `secret:` key of this line ends, or -1 when it has none.

    The key sits after the indentation and, in a list, after the dash and the
    blanks that follow it. `-secret:` is not a key: a dash with nothing after
    it is part of a scalar.
    """
    rest = bare.lstrip(" \t")
    if rest.startswith("-"):
        item = rest[1:].lstrip(" \t")
        if len(item) == len(rest) - 1:
            return -1
        rest = item
    return len(bare) - len(rest) + len("secret:") if rest.startswith("secret:") else -1


def _opens_block_scalar(value: str) -> bool:
    """`|` or `>`, a chomping sign and indent digits in either order, then nothing or a comment.

    Either order, because YAML takes both: `|2-` is the same header as `|-2`,
    and read as an ordinary value its body would follow the masked line in
    plain sight.
    """
    if value[:1] not in ("|", ">"):
        return False
    at = 1
    while at < len(value) and (value[at] in "+-" or value[at].isdecimal()):
        at += 1
    tail = value[at:].lstrip(" \t")
    return not tail or tail.startswith("#")


def _redact_secrets(text: str) -> str:
    """Mask `secret:` values, inline and block, leaving the rest byte-identical.

    Read from the raw text rather than through a YAML round-trip on purpose:
    the configs in this family carry their reasoning in comments, and a re-emit
    would drop every one of them to redact a line that is usually `${NAME}`
    anyway.

    Block scalars are handled as blocks because the key's own line holds only
    the `|`: masking that line alone would hand the indented body back verbatim
    — a credential in plain sight on an endpoint whose docstring promises
    redaction.
    """
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        bare = line.rstrip("\r\n")
        end = _after_secret_key(bare)
        index += 1
        if end < 0:
            out.append(line)
            continue
        rest = bare[end:]
        value = rest.strip(" \t")
        shown = bare[: len(bare) - len(rest.lstrip(" \t"))]  # the key and the blanks after it
        if _opens_block_scalar(rest.strip()):
            out.append(f"{shown}<redacted>\n")
            key_indent = len(bare) - len(bare.lstrip(" \t"))
            # The body is indented deeper than the key. A blank line belongs to
            # the block; the next key at the same indent does not.
            while index < len(lines):
                body = lines[index]
                if body.strip() and len(body) - len(body.lstrip(" \t")) <= key_indent:
                    break
                index += 1
        elif value and not value.startswith("${") and value not in ('""', "''"):
            out.append(f"{shown}<redacted>{line[len(bare) :]}")
        else:
            out.append(line)
    return "".join(out)


logger = logging.getLogger("hookrelay.app")

# The synthetic source a press is recorded under is `_ACTION_SOURCE` in store.py:
# named rather than blank so it is obvious in the ledger that an operator, not an
# upstream, made this event — and spelled once, because two doors write one (the
# card's, and the operator's).

# What `POST /actions` will read: a press is a few handles and a sentence, and a
# body larger than this is not a press.
_PRESS_MAX_BYTES = 64 * 1024

# Why a config file could not be replaced, in this pipe's own words.
_UNWRITABLE = {
    errno.EROFS: "Read-only file system",
    errno.EACCES: "Permission denied",
    errno.EPERM: "Operation not permitted",
    errno.EBUSY: "Device or resource busy",
    errno.ENOSPC: "No space left on device",
}

# How large a proposed change to the config may be: what a person can read on
# a card, whole. A change that needs more than this needs a person at the file.
_PROPOSAL_MAX_LINES = 30
_PROPOSAL_MAX_CHARS = 2400

# The door an absence arrives at. Named rather than borrowed from the silent
# source, because routing an absence the way that source routes would send it to
# whatever has stopped answering — a timer's absence would go to the watcher the
# timer feeds. It gets its own name in the ledger for the same reason
# card-action does: it is obvious that the PIPE made this event, not an upstream.
_ABSENCE_SOURCE = "absence"


def _card_token(payload: dict[str, Any]) -> str:
    """Find our token in whatever envelope the IM platform wrapped it in.

    The bridge protocol puts the token at the top level; a platform's own
    callback pointed straight here nests it under action.value. Both, rather
    than a per-platform parser: the token is what carries the authority, so
    where it was nested is a detail.
    """
    for candidate in (payload, payload.get("action"), payload.get("event"), payload.get("value")):
        if isinstance(candidate, dict):
            nested = candidate.get("value")
            if isinstance(nested, dict) and nested.get("hookrelay_action"):
                return str(nested["hookrelay_action"])
            if candidate.get("hookrelay_action"):
                return str(candidate["hookrelay_action"])
    return ""


def _im_actor(payload: dict[str, Any]) -> str:
    """An opaque user id if the platform sent one — never a display name.

    Who pressed it belongs in the timeline; who they are does not belong in this
    service's ledger.
    """
    for key in ("open_id", "user_id", "operator_id", "senderId"):
        for holder in (payload, payload.get("event"), payload.get("operator")):
            if isinstance(holder, dict) and holder.get(key):
                return str(holder[key])
    return ""


async def _capped_body(request: Request, limit: int) -> bytes:
    """Read the body, refusing anything over `limit` — cheaply where possible.

    `await request.body()` buffers the WHOLE request before anyone can object,
    so a length check after it means a 1 GB POST is paid for in memory and only
    then refused: the door was open the entire time it was being filled.
    Content-Length is the cheap first gate. It is caller-supplied, so it can lie
    or be absent (chunked encoding sends none), which is exactly why the
    post-read check stays — two gates, one answer.
    """
    declared = request.headers.get("content-length")
    if declared is not None and declared.strip().isdigit() and int(declared) > limit:
        raise HTTPException(status_code=413, detail="body too large")
    body = await request.body()
    if len(body) > limit:
        raise HTTPException(status_code=413, detail="body too large")
    return body


def _escalation_can_work(settings: Settings, cfg: Config) -> bool:
    """Can a human press anything at all in this deployment?

    Three things have to line up, and if any is missing the escalation sweep is
    left disarmed with a reason in the log rather than firing on every alert:

      a secret        — without it no card carries an action of any kind.
      an enabled kind — card_actions decides what is offered; empty offers none.
      a channel that can carry one — a type declaring `callbacks` (the bridge,
        as an app) posts one back; a type declaring `links` (the markdown
        plugins) carries a URL, which needs public_url to point anywhere. Asked
        of the registry, so a type takes part by declaring, not by being named here.

    KNOWN LIMIT, stated because it is a real one: this is a per-DEPLOYMENT
    answer, not a per-alert one. A deployment whose critical route reaches only a
    plain `generic` webhook, while some other route reaches Feishu, passes this
    check and will still escalate those critical alerts as untouched. Answering
    per alert means asking which channels each event was delivered to — a query
    per event on a loop that runs every second — and that cost is not worth
    paying for a mixed setup nobody has yet reported having.
    """
    if not settings.action_secret or not cfg.card_actions:
        return False
    for channel in cfg.channels.values():
        if registry.channel_can(channel.type, "callbacks"):
            return True
        if registry.channel_can(channel.type, "links") and settings.public_url:
            return True
    return False


def create_app(settings: Settings | None = None, cfg: Config | None = None) -> FastAPI:
    """App factory: tests hand in Settings/Config directly; production loads
    them from the environment and config.yaml."""
    app_settings = settings or Settings.load()
    # Plugins load BEFORE config validation: config references adapters,
    # processors and channel types by name, and unknown names must fail the
    # boot, not the first event.
    loaded_plugins = registry.load_plugins(app_settings.plugins_dir)
    if loaded_plugins:
        logger.info("plugins loaded: %s", ", ".join(loaded_plugins))
    app_config = cfg or Config.from_file(app_settings.config_path)
    # The doctrine's own asterisk, said out loud once at boot. It had lived only
    # in README prose, so a pipeline could run dedup in front of a brain forever
    # and nothing would mention it.
    posture_warning = _warn_posture_mix(app_config.pipeline, app_config.channels)
    if posture_warning:
        logger.warning("%s", posture_warning)
    # Buttons that cannot be signed are buttons that do nothing, and until now
    # that was silent. `_mint_card_actions` returns early without a secret, so
    # every card shipped with `value: {}` — it RENDERED, the label was right, and
    # a press carried nothing back. On this deployment that had been true since
    # the feature landed, which is most of the reason `ruled` sat at 0 while I
    # was reading it as "nobody answers".
    #
    # Not fatal: a verdict must still reach its channel. But an operator who
    # wrote `card_actions` into their config asked for working buttons, and the
    # gap between that and what ships has to be said out loud.
    if app_config.card_actions and not app_settings.action_secret:
        logger.error(
            "card_actions configures %s but HOOKRELAY_ACTION_SECRET is empty: "
            "every button will render and do nothing, because there is no key to sign the token in it",
            ", ".join(sorted(app_config.card_actions)),
        )
    store = Store(app_settings.db_path)
    live = Live()
    store.on_change = live.changed

    async def _worker_loop(client: httpx.AsyncClient) -> None:
        next_purge = next_settle = 0.0
        while True:
            try:
                now = now_ts()
                await process_due(
                    store,
                    app.state.config,
                    app_settings,
                    client,
                    now,
                    alarm=app.state.alarm,
                    breaker=app.state.breaker,
                )
                # Nobody was awake. The family judges an alert well, dresses it
                # well and delivers it well, and then has no answer for the case
                # where it lands in a channel at 3am and no human touches it.
                # This is that answer, and it deliberately needs no identity
                # model: the card_actions ledger says whether ANY person acted.
                await _escalate_cold(now)
                # And the failure with no delivery to fail: a door that was
                # expected to speak and did not. Same loop, because it is the
                # same kind of sweep — something the ledger can see only by
                # being asked, on a clock.
                await _alarm_absent(now)
                # A folded firing that stayed after a recovery card: the one
                # repeat a person must not miss (processors.FoldProcessor).
                # Once a minute is plenty against a window of an hour.
                if now >= next_settle:
                    next_settle = now + 60
                    await settle_folds(store, app.state.config, now, settings=app_settings, client=client)
                # Retention rides the same loop, hourly: once ALL traffic
                # passes through this ledger it must not grow forever.
                if app_settings.retention_days > 0 and now >= next_purge:
                    next_purge = now + 3600
                    purged = await store.purge_older_than(now - app_settings.retention_days * 86400, now)
                    if any(purged.values()):
                        logger.info(
                            "retention: purged %(events)d events, %(silences)d silences, %(presses)d presses, "
                            "%(proposals)d config proposals",
                            purged,
                        )
            except Exception:  # noqa: BLE001 — the loop must survive anything
                logger.exception("worker error")
            await asyncio.sleep(app_settings.worker_interval_seconds)

    async def _escalate_cold(now: float) -> None:
        """Re-deliver alerts that went cold with nobody touching them.

        Enqueued as ordinary deliveries against the SAME event, so the second
        attempt inherits the retry, the rate limit, the dead letter and the
        ledger row — and reads on the board as what it is: this alert, sent
        somewhere else, later. No new event, because a second event about the
        first one is how a ledger starts lying about how many alerts arrived.

        The stamp is taken BEFORE the deliveries are enqueued and only one
        caller can win it, so a crash between the two costs one escalation
        rather than an escalation every tick forever.
        """
        rule = app.state.config.escalation
        if rule is None or not app.state.escalation_armed:
            return
        cold = await app.state.store.cold_events(before=now - rule.after_minutes * 60, levels=rule.levels, limit=50)
        for event in cold:
            if not await app.state.store.mark_escalated(int(event["id"]), now):
                continue  # another tick got there first
            for channel in rule.send_to:
                await app.state.store.enqueue_delivery(int(event["id"]), channel, now)
            logger.info(
                "escalated event #%s (%s) to %s — untouched for %d minutes",
                event["id"],
                event["level"],
                ", ".join(rule.send_to),
                rule.after_minutes,
            )

    async def _alarm_absent(now: float) -> None:
        """Raise an event for a door that was expected to speak and has not.

        THE ONE FAILURE NOTHING ELSE HERE CAN SEE. Every other guard in this
        pipe watches something that happened: a delivery that failed, a verdict
        that came back wrong, a route that matched nothing. An absence produces
        no delivery to retry and no dead letter to raise, because the event that
        would have carried the failure is the event that never arrived. A
        watcher that was never triggered and a quiet afternoon are the same
        bytes — measured, not theorised: a timer failed silently on 2026-09-04
        and two rounds were lost while the pipe, the investigator and the chat
        all looked healthy.

        A NEW EVENT, unlike the escalation sweep beside this, which deliberately
        makes none. That rule is about not restating an alert that already
        exists; here there is nothing to restate, and the absence is a fact the
        ledger has never held. It walks the ordinary pipeline, so it is deduped,
        silenceable, routed and accounted like anything else.
        """
        for name, source in app.state.config.sources.items():
            if source.expect_every_seconds <= 0 or not source.expected_now(now):
                continue
            last = await app.state.store.last_event_at(name)
            if last is None:
                # Never spoken. A deployment that just came up must not alarm
                # about a timer whose first tick has not landed yet.
                continue
            overdue = now - last
            if overdue <= source.expect_every_seconds:
                await app.state.store.clear_absence(name)
                continue
            if not await app.state.store.claim_absence(name, now, last):
                continue  # already alarmed; it stays claimed until the door speaks
            minutes = int(overdue // 60)
            extracted = {
                "title": f"{name} has said nothing for {minutes} minutes",
                "body": (
                    f"The `{name}` door expects something every "
                    f"{source.expect_every_seconds // 60} minutes and last spoke "
                    f"{minutes} minutes ago. Whatever produces it is not producing it. "
                    "Nothing failed — that is what makes this worth saying."
                ),
                "level": "high",
                "fields": {"door": name, "silent_minutes": str(minutes), "kind": "note"},
            }
            await handle_hook(
                app.state.store,
                app.state.config,
                # An empty secret here is not an unsigned DOOR — this source has
                # no door at all. Nothing posts to it; the pipe constructs the
                # event itself, having already decided the fact is true. The
                # extraction templates are empty for the same reason: `extracted`
                # is passed in whole, so there is nothing to extract from.
                Source(name=_ABSENCE_SOURCE, secret="", title="", body="", level=""),  # nosec B106
                {"door": name, "silent_seconds": int(overdue)},
                now,
                settings=app_settings,
                client=app.state.http_client,
                extracted=extracted,
            )
            logger.warning("absence: %s silent for %d minutes", name, minutes)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await store.open()
        client = httpx.AsyncClient(timeout=10.0)
        app.state.http_client = client
        worker = asyncio.create_task(_worker_loop(client))
        try:
            yield
        finally:
            worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await worker
            await client.aclose()
            await store.close()

    app = FastAPI(title="hookrelay", lifespan=lifespan)
    app.state.settings = app_settings
    app.state.config = app_config
    app.state.store = store
    # The fuse sits in the fusebox, not in application logic: process-local
    # counters, applied at the door regardless of what the pipeline says.
    app.state.fuse = StormFuse()
    app.state.alarm = SelfAlarm(app_settings.alarm_url, app_settings.alarm_min_interval_seconds)
    app.state.breaker = CircuitBreaker(
        threshold=app_settings.breaker_threshold, cooldown_seconds=app_settings.breaker_cooldown_seconds
    )
    # Escalation asks "did any human touch this?", and the only evidence of that
    # is a card action press. So on a deployment where no press can EVER happen
    # it would read every alert as ignored and escalate all of them — turning a
    # feature meant to catch the one alert nobody saw into a second copy of every
    # alert. Decided once here rather than per event, because the answer cannot
    # change without a restart and this loop runs every second.
    app.state.escalation_armed = _escalation_can_work(app_settings, app_config)
    if app_config.escalation is not None and not app.state.escalation_armed:
        logger.warning(
            "escalation is configured but disarmed: no card action can be pressed in this deployment "
            "(needs HOOKRELAY_ACTION_SECRET, a card_actions kind, and either a channel type with callbacks "
            "— a bridge — or HOOKRELAY_PUBLIC_URL for a channel type that carries links). "
            "Every alert would look untouched."
        )

    # ── the page ──────────────────────────────────────────────────────────
    # One self-contained file, no build step, no CDN. The page itself is a
    # static shell; the DATA sits behind /status and its read token — so
    # serving the shell unauthenticated leaks nothing.
    status_page = (Path(__file__).parent / "status.html").read_text(encoding="utf-8")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> str:
        """The operator board — every page this service serves hangs off it."""
        return status_page

    # The board as an app on a phone (2026-10-05): the manifest and icons under
    # /static, and the service worker at the page's own level so its scope is
    # the board. The manifest's start URL and scope are relative, so a board
    # served under a path prefix installs under it. The worker keeps the shell
    # and never the data — static/sw.js says why — and is served no-cache so a
    # new page is never pinned behind an old worker.
    static = Path(__file__).parent / "static"
    mimetypes.add_type("application/manifest+json", ".webmanifest")
    app.mount("/static", StaticFiles(directory=static), name="static")

    @app.get("/sw.js")
    async def service_worker() -> FileResponse:
        """The board's service worker: the shell offline, never the data (static/sw.js)."""
        headers = {"Cache-Control": "no-cache"}
        return FileResponse(static / "sw.js", media_type="application/javascript", headers=headers)

    # ── inbound ───────────────────────────────────────────────────────────

    @app.post("/hook/{source_name}")
    async def hook(source_name: str, request: Request) -> JSONResponse:
        """The front door: one source's webhook, walked through the gate pipeline and routed."""
        source = app.state.config.sources.get(source_name)
        if source is None:
            raise HTTPException(status_code=404, detail="unknown source")
        body = await _capped_body(request, app_settings.max_body_bytes)
        # The source's ADAPTER owns both verification and payload reading —
        # GitHub's header scheme and Grafana's are one plugin apart.
        adapter = registry.SOURCE_ADAPTERS[source.adapter]
        headers = {key.lower(): value for key, value in request.headers.items()}
        if not adapter.verify(source, body, headers):
            raise HTTPException(status_code=401, detail="bad signature")
        # A captured request replayed inside the skew is the same signed BYTES,
        # and the content fingerprint cannot see that: it folds a restatement of
        # the same alert however long ago the content window closed. So the
        # signature is held while this request runs and marked spent only once
        # the pipeline has answered (below): spent before it, a sender's identical
        # retry after a 5xx, a timeout or the fuse's 429 would read as a replay,
        # losing the event while both sides believed it was handled. The hold is
        # a renewable lease, so an identical copy arriving meanwhile is told to
        # retry (503) instead of entering the pipeline beside the first, and a
        # crashed holder's lease runs out. Off when the window is 0, and a scheme
        # this cannot name (a plugin adapter's own header) yields no token, which
        # is a refusal to guess rather than a miss.
        replay: str | None = None
        owner = uuid.uuid4().hex
        lease_seconds = app_settings.signature_lease_seconds
        heartbeat: asyncio.Task[None] | None = None
        if app_settings.signature_replay_seconds > 0:
            replay = replay_token(source.name, headers.get("x-hook-signature"))
            if replay is not None:
                state = await app.state.store.acquire_signature(
                    replay, owner, app_settings.signature_replay_seconds, now_ts(), lease_seconds
                )
                if state == "completed":
                    return JSONResponse({"outcome": "skipped", "skip_code": "replayed_signature"})
                if state == "busy":
                    return JSONResponse({"detail": "identical request is still processing"}, 503, {"Retry-After": "1"})

                async def renew() -> None:
                    # A failed renewal does not stop the request: cancelling it left
                    # the sender a dropped connection and the pipeline half-run.
                    # complete_signature decides below, 503 if the lease is gone.
                    while True:
                        await asyncio.sleep(lease_seconds / 3)
                        try:
                            if not await app.state.store.renew_signature(replay, owner, now_ts(), lease_seconds):
                                logger.error("signature processing lease was lost")
                                return
                        except Exception:
                            logger.exception("signature processing lease renewal failed")

                heartbeat = asyncio.create_task(renew())
        try:
            try:
                payload = json.loads(body or b"{}")
            except ValueError:
                raise HTTPException(status_code=400, detail="body is not JSON") from None
            # ── storm fuse (volume, not content) ──────────────────────────
            # After verification (an unsigned flood is already 401 and free) and
            # before the pipeline. Two stages: suppress keeps the account, reject
            # protects the account itself.
            verdict = app.state.fuse.check(source.name, source.storm_threshold, source.storm_window_seconds, now_ts())
            if verdict == "reject":
                raise HTTPException(status_code=429, detail="storm fuse open (hard)")
            # The adapter reads the payload for BOTH paths from here on. A suppressed
            # event is still recorded, so it must be recorded the way this door
            # actually reads its senders: the storm path used to re-extract with the
            # door's templates alone, and a reshaping adapter (SNS hides the alert
            # inside a JSON-string `Message`) mis-titled every row the storm made.
            # It sits after the hard reject, which stores nothing and so reads nothing.
            extracted = adapter.parse(source, payload)
            if verdict == "suppress":
                event_id = await record_storm_suppressed(
                    app.state.store,
                    source,
                    payload,
                    now_ts(),
                    app.state.fuse.window_count(source.name),
                    source.storm_threshold,
                    extracted=extracted,
                )
                result = {"event_id": event_id, "outcome": "skipped", "skip_code": "storm_suppressed"}
            else:
                result = await handle_hook(
                    app.state.store,
                    app.state.config,
                    source,
                    payload,
                    now_ts(),
                    settings=app_settings,
                    client=app.state.http_client,
                    extracted=extracted,
                )
            # The pipeline answered, so the event was handled once: the signature is
            # spent now. Anything that raised above (the 400 for a body that is not
            # JSON, the 429 from the hard fuse, a fault inside handle_hook) reaches
            # `finally` having spent nothing and is released there, so a retry is processed.
            if replay is not None and not await app.state.store.complete_signature(
                replay, owner, app_settings.signature_replay_seconds, now_ts()
            ):
                logger.error("signature processing lease was lost before completion")
                raise HTTPException(status_code=503, detail="signature lease lost; outcome needs reconciliation")
            return JSONResponse(result)
        finally:
            if heartbeat is not None:
                heartbeat.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await heartbeat
            if replay is not None:
                with contextlib.suppress(Exception):
                    await app.state.store.release_signature(replay, owner)

    @app.post("/explain/{source_name}")
    async def explain(
        source_name: str, request: Request, x_admin_token: str | None = Header(default=None)
    ) -> JSONResponse:
        """Dry run: what WOULD this payload do? Admin-gated because it reveals
        routing, and because the config page is its consumer.

        Signature verification is skipped ON PURPOSE — you are asking about a
        payload you are holding, not delivering one. Nothing is recorded and
        nothing is enqueued, so the explain button can never become a way to put
        a message in the group; and every stage is TOLD it is a dry run
        (Runtime.dry_run), because the `http` stage used to POST to the
        configured brain on the way past — a "side-effect-free" answer that
        reached the network and handed a real payload to a real service. It
        reports the call it would have made instead."""
        _admin_guard(x_admin_token)
        source = app.state.config.sources.get(source_name)
        if source is None:
            raise HTTPException(status_code=404, detail="unknown source")
        try:
            payload = json.loads(await request.body() or b"{}")
        except ValueError:
            raise HTTPException(status_code=400, detail="body is not JSON") from None
        extracted = registry.SOURCE_ADAPTERS[source.adapter].parse(source, payload)
        return JSONResponse(await _dry_run(app.state.config, source, payload, extracted))

    async def _dry_run(cfg: Config, source: Any, payload: Any, extracted: Any) -> dict[str, Any]:
        """One payload through one door of `cfg`: nothing recorded, enqueued or called."""
        return await handle_hook(
            app.state.store,
            cfg,
            source,
            payload,
            now_ts(),
            settings=app_settings,
            client=app.state.http_client,
            extracted=extracted,
            dry_run=True,
        )

    @app.get("/topology")
    async def topology(x_admin_token: str | None = Header(default=None)) -> JSONResponse:
        """The whole shape, from config alone — the read that belongs BEFORE a
        route change rather than after one.

        `/explain` answers "where does THIS event go"; this answers "what is my
        graph", which is the question somebody composing nodes actually has. It
        names the structural hazards it can see: a door no route can match, an
        exit no route feeds, and a door that can fall through to a wildcard —
        the loop every config in this family guards against by hand.

        Admin-gated for the same reason /explain is: it reveals routing. It
        REPORTS and never refuses — a topology check that could block a reload
        would be a gate nobody can iterate a new orchestration behind, and the
        hazard it names is legitimate on a front door."""
        _admin_guard(x_admin_token)
        return JSONResponse(render_topology(app.state.config))

    # ── the card's way back ───────────────────────────────────────────────

    @app.get("/card-action", response_class=HTMLResponse)
    async def card_action_confirm(t: str = "") -> str:
        """Ask before doing. This GET performs nothing.

        DingTalk and WeCom webhook robots cannot call back, so their actions are
        LINKS — and a link in a chat message gets fetched by the client to build
        a preview. A GET that silenced an alert would therefore fire when the
        card was rendered rather than when a person decided, which is the worst
        kind of bug: an alert quietly muted by nobody.

        So the link lands here and this page does one thing — a form whose POST
        is the real action. Deliberately not a designed page: this service serves
        one board and this is not it, and an operator standing in a corridor
        wants a button, not a layout.
        """
        token = t.strip()
        if not token:
            return "<!doctype html><meta charset=utf-8><p>This link is missing its action."
        # The token is NOT verified here on purpose — verifying it would mean
        # reporting whether it is valid to anyone who fetches the URL, and a
        # preview fetch is not a caller worth answering. The POST verifies.
        safe = html.escape(token, quote=True)
        return (
            "<!doctype html><meta charset=utf-8>"
            "<title>hookrelay</title>"
            "<style>body{font:16px/1.5 system-ui;margin:3rem auto;max-width:22rem;text-align:center}"
            "button{font:inherit;padding:.6rem 1.4rem;cursor:pointer}</style>"
            "<p>Confirm this action on the alert it came from.</p>"
            f'<form method="post" action="/card-action?t={safe}"><button>Confirm</button></form>'
            "<p><small>Nothing has happened yet. This link works once.</small></p>"
        )

    @app.post("/card-action")
    async def card_action(request: Request) -> JSONResponse:
        """A human pressed a button on a notification card.

        This is the return leg the cards never had: a report arrived in chat and
        every useful response to it — quiet this, ask the investigator, approve
        that fix — lived behind a web board and a token. So nobody used them.

        WHAT AUTHORISES THIS. The token in the button, minted by this service
        (hookrelay/actions.py), signed, short-lived and single-use. Not the
        caller's identity: an IM platform's callback arrives as whatever that
        platform is, and pinning a scheme per platform is how this would grow
        four verifiers. When HOOKRELAY_CARD_CALLBACK_SECRET is set the ordinary
        family signature is also required, which is defence in depth for anyone
        who can put a gateway in front; the token is the control that always
        applies.

        Claim BEFORE acting, always: the actions on the far side of this door
        spend money and restart services, so a double press must lose the race
        rather than be handled twice.
        """
        body = await _capped_body(request, app_settings.max_body_bytes)
        callback_secret = app_settings.card_callback_secret
        if callback_secret and not verify_signature(
            callback_secret,
            body,
            request.headers.get("x-hook-signature"),
            timestamp_value=request.headers.get("x-hook-timestamp"),
            now=now_ts(),
            require_timestamp=True,
        ):
            raise HTTPException(status_code=401, detail="bad callback signature")
        try:
            payload = json.loads(body or b"{}")
        except ValueError:
            raise HTTPException(status_code=400, detail="body is not JSON") from None
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="body is not an object")

        # Two shapes reach here: an IM platform's JSON callback (Feishu), and the
        # confirm form above, which is a plain HTML POST carrying the token in
        # the query string because a form has no JSON body to put it in.
        token = _card_token(payload) or str(request.query_params.get("t") or "").strip()
        if not token:
            raise HTTPException(status_code=400, detail="no hookrelay_action in the callback value")
        now = now_ts()
        try:
            claims = actions.verify(app_settings.action_secret, token, now=now)
        except actions.ActionError as error:
            # The reason is for our log; the caller learns only that it failed.
            logger.warning("card action refused: %s", error)
            raise HTTPException(status_code=401, detail="action token refused") from None

        kind = str(claims["k"])
        configured = app.state.config.card_actions.get(kind)
        if configured is None:
            # Enabled when the button was minted, since gone. Refuse rather than
            # act on a capability this deployment has withdrawn.
            raise HTTPException(status_code=409, detail=f"action {kind!r} is no longer offered")

        correlation_id = str(claims.get("c") or "")
        event_id = int(claims.get("e") or 0) or None
        # Where the press goes, decided BEFORE the token is spent: a kind routed
        # by source follows the card back to the door it came through, and a
        # card whose door has no channel any more is refused, not swallowed.
        source = await app.state.store.event_source(event_id) if event_id and configured.forward_by_source else ""
        target = configured.channel_for(source)
        if kind not in actions.OWN_KINDS and not target:
            raise HTTPException(status_code=409, detail=f"action {kind!r} is not offered for this card")
        actor = str(payload.get("actor") or _im_actor(payload))
        if kind == "config":
            # A press that cannot act spends nothing and says why: "Put it back"
            # pressed before "Apply" has to still be a button after it.
            raw = claims.get("p")
            unable = await _apply_proposal(raw if isinstance(raw, dict) else {}, actor, now, act=False)
            if unable:
                return JSONResponse({"outcome": unable, "kind": kind, "correlation_id": correlation_id})
        if not await app.state.store.spend_action(
            str(claims["j"]),
            kind=kind,
            event_id=event_id,
            correlation_id=correlation_id,
            actor=actor,
            now=now,
        ):
            # Not an error: the human pressed twice, or the platform retried.
            return JSONResponse({"outcome": "already_done", "kind": kind}, status_code=200)

        outcome = await _dispatch_action(kind, target, claims, correlation_id, event_id, actor, now)
        await app.state.store.record_action_outcome(str(claims["j"]), outcome)
        return JSONResponse({"outcome": outcome, "kind": kind, "correlation_id": correlation_id})

    async def _dispatch_action(
        kind: str,
        target: str,
        claims: dict[str, Any],
        correlation_id: str,
        event_id: int | None,
        actor: str,
        now: float,
    ) -> str:
        """Silence and the config are ours; everything else rides the outbox to whoever owns it."""
        raw_params = claims.get("p")
        params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
        if kind == "config":
            return await _apply_proposal(params, actor, now)
        if kind == "silence":
            minutes = int(params.get("minutes") or 60)
            minutes = max(1, min(minutes, 7 * 24 * 60))
            # The alert a card is about, not the synthetic return door that
            # carried it: a verdict quotes the alert, a report quotes the
            # verdict. A press means "quiet THIS", so resolve the origin.
            origin = await app.state.store.event_origin(event_id) if event_id else None
            source = str(params.get("source") or (origin or {}).get("source") or "")
            if not source:
                raise HTTPException(
                    status_code=409,
                    detail="cannot resolve the alert this press belongs to; refusing to widen the silence",
                )
            if source != "*" and source not in app.state.config.sources:
                # A card minted before the config changed still names its door.
                # Widening that to "*" turned "quiet this one alert" into a
                # deployment-wide mute — the opposite of what the press meant.
                raise HTTPException(
                    status_code=409,
                    detail=f"source {source!r} is no longer configured; refusing to silence every door instead",
                )
            # Default is the condition the person is looking at. `scope: source`
            # is the deliberate wider action; a title-less alert falls back to
            # the source because there is no narrower thing to name.
            condition = ""
            if str(params.get("scope") or "condition").lower() != "source":
                condition = str((origin or {}).get("title") or "")[:200]
            await app.state.store.add_silence(
                source,
                now + minutes * 60,
                f"silenced from a card by {actor or 'an operator'}",
                now,
                condition,
            )
            return f"silenced {source}{' · ' + condition if condition else ''} for {minutes}m"

        # An action press becomes an EVENT and a delivery, so forwarding it
        # inherits the retry, the rate limit, the dead letter and the ledger row
        # rather than becoming a second, thinner delivery mechanism.
        envelope = {
            "action": {"kind": kind, "params": params},
            "correlation_id": correlation_id,
            "event_id": event_id,
            "actor": actor,
            "at": int(now),
        }
        extracted = {
            "title": f"card action: {kind}",
            "body": f"{actor or 'an operator'} pressed {kind} on {correlation_id or f'event #{event_id}'}",
            "level": "info",
            "fields": {"kind": kind, "actor": actor},
            "reference": await app.state.store.event_reference(int(event_id)) if event_id else "",
        }
        channels = [target]
        touch_to = app.state.config.touch_forward_to
        if touch_to and extracted["reference"]:
            channels.append(touch_to)
        # The press's event, its decision and its deliveries are one unit, like
        # the front door's: a crash between them would leave a routed press with
        # no delivery row and nothing to retry.
        await app.state.store.record_event(
            _ACTION_SOURCE,
            f"card-action:{claims['j']}",
            extracted,
            json.dumps(envelope, ensure_ascii=False),
            now,
            outcome="routed",
            skip_code=None,
            channels=channels,
            steps=[{"gate": "card-action", "kind": kind, "forwarded_to": channels}],
            correlation_id=correlation_id or None,
        )
        return f"forwarded {kind} to {target}"

    @app.post("/actions")
    async def operator_press(request: Request, x_admin_token: str | None = Header(default=None)) -> dict[str, Any]:
        """An operator acted on what a card offered, somewhere other than the card.

        The card's own way back is `POST /card-action` above: a signed token, a
        claim, and the press FORWARDED as a delivery to whoever owns the action.
        That path needs a card. A person at a node's console has none, and since
        2026-11-30 neither does an agent working the queue through the operator's
        door (docs/agents.md) — both act at the node directly, and until this door
        the pipe never heard of it: the board's person stage stayed dark on an
        approval that had run a procedure, and the investigator's console was the
        only place that said who gave it.

        So this WRITES DOWN a press that has already happened elsewhere. It
        forwards nothing and delivers nothing — the caller did the act and says
        how it went (`outcome`), which is what makes this honest: the pipe is
        told a fact by the component that performed it, at the time, with the
        answer the node gave. Two rows, as a landed card press leaves: the press
        ledger row, and the hop in the alert's chain.

        Admin-gated: whoever calls this is vouching for an act and for who did it.
        `actor` is taken as written, `agent:<name>` included — whether a caller
        may wear that prefix is the operator's door's to refuse (a person may
        not give it to themselves), and this door is that door's, not the
        public's.

        `ref` is any handle the journey left (`/trace/{ref}` reads the same
        ones). A press about nothing this ledger knows is still a press — it is
        written without a chain rather than refused — but it becomes no hop,
        because a hop that quotes nothing is a row on everybody's board about
        nothing they can open.
        """
        _admin_guard(x_admin_token)
        body = await _capped_body(request, _PRESS_MAX_BYTES)
        try:
            payload = json.loads(body or b"{}")
        except ValueError:
            raise HTTPException(status_code=400, detail="body is not JSON") from None
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="body is not an object")
        kind = str(payload.get("kind") or "").strip().lower()
        if kind not in actions.OPERATOR_KINDS:
            raise HTTPException(status_code=400, detail=f"kind must be one of {', '.join(actions.OPERATOR_KINDS)}")
        actor = str(payload.get("actor") or "").strip()
        outcome = str(payload.get("outcome") or "").strip()
        if not actor:
            raise HTTPException(
                status_code=400, detail="actor is required: who pressed, as the record should name them"
            )
        if not outcome:
            raise HTTPException(
                status_code=400, detail="outcome is required: what the act did, in the node's own words"
            )
        raw_params = payload.get("params")
        ref = str(payload.get("ref") or "")
        written = await _write_press(
            kind,
            actor,
            outcome,
            await app.state.store.resolve_ref(ref),
            ref=ref,
            params=raw_params if isinstance(raw_params, dict) else {},
            reason=str(payload.get("reason") or ""),
        )
        return {"recorded": True, **written}

    async def _write_press(
        kind: str,
        actor: str,
        outcome: str,
        event_id: int | None,
        *,
        ref: str = "",
        params: dict[str, Any] | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        """The two rows a landed press leaves: the press-ledger row, and the hop in the alert's chain."""
        now = now_ts()
        # `hr-<id>` of the hop the press is about, which is what a card's token
        # carries: the chain gathers under it exactly as it does for a card press.
        correlation = f"hr-{event_id}" if event_id is not None else ""
        envelope = {
            "action": {"kind": kind, "params": params or {}},
            "correlation_id": correlation,
            "event_id": event_id,
            "actor": actor,
            "at": int(now),
            "outcome": outcome,
            "reason": reason[:600],
        }
        about = correlation or ref[:200] or "nothing in this ledger"
        extracted = {
            "title": f"card action: {kind}",
            "body": f"{actor} pressed {kind} on {about} — {outcome}",
            "level": "info",
            "fields": {"kind": kind, "actor": actor, "outcome": outcome[:200]},
            "reference": await app.state.store.event_reference(event_id) if event_id is not None else "",
        }
        written: dict[str, Any] = await app.state.store.record_press(
            kind=kind,
            actor=actor,
            outcome=outcome,
            now=now,
            event_id=event_id,
            correlation_id=correlation,
            extracted=extracted,
            payload_json=json.dumps(envelope, ensure_ascii=False),
        )
        logger.info("operator press kind=%s actor=%s about=%s outcome=%s", kind, actor, about or "-", outcome[:80])
        return written

    @app.post("/holds")
    async def hold(request: Request, x_admin_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Admin: take, release or withhold a card that is waiting on a hold.

        A card the config's `hold` block covers waits a first, short window
        before it is sent (`Config.hold`). Inside it, whoever is working the
        item — an agent through the operator's door, or a person — says one of
        three things. `take`: "I have it", and the card waits longer, for
        `minutes` or as long as the config allows, counted from the card's
        arrival and never past it. `release`: send it now. `withhold`: it need
        not go, with the reason. Each is a row in the press ledger and a hop on
        the alert's chain, under the name of whoever said it.

        Nothing here keeps a card back past its window: the worker sends it
        when the clock says so, whoever holds it. A withheld card is sent by a
        person's retry of the delivery. An agent moves what nobody has taken
        and what it took; a person moves any. `release` naming no event lets go
        of everything `by` holds — the leash's move when an agent is stopped.
        """
        _admin_guard(x_admin_token)
        try:
            data = json.loads(await _capped_body(request, _PRESS_MAX_BYTES) or b"{}")
        except ValueError:
            raise HTTPException(status_code=400, detail="body is not JSON") from None
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="body is not an object")
        move, by = str(data.get("move") or "").strip(), str(data.get("by") or "").strip()
        reason = str(data.get("reason") or "").strip()[:400]
        if move not in ("take", "release", "withhold") or not by:
            raise HTTPException(status_code=400, detail="move is take, release or withhold, and by is who says so")
        if move == "withhold" and not reason:
            raise HTTPException(status_code=400, detail="a card is withheld for a reason a person can read")
        now, store = now_ts(), app.state.store
        if data.get("event_id") is None:
            if move != "release":
                raise HTTPException(status_code=400, detail="only release may name no event")
            return {"move": move, "by": by, "deliveries": await store.move_hold(move, by=by, now=now)}
        try:
            event_id = int(data["event_id"])
            asked = float(data.get("minutes") or 0) * 60
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="event_id and minutes are numbers") from None
        waiting = await store.held_cards(event_id, now)
        if not waiting:
            raise HTTPException(
                status_code=409, detail=f"event {event_id} has no card waiting on a hold: it went out, or never waited"
            )
        until = 0.0
        if move == "take":
            limit = (app.state.config.hold.taken_for_minutes if app.state.config.hold else 30) * 60
            until = min(now + (asked if asked > 0 else limit), float(waiting[0]["received_at"]) + limit)
            if until <= now:
                raise HTTPException(status_code=409, detail=f"the hold on event {event_id} is spent: the card goes out")
        moved = await store.move_hold(move, by=by, now=now, event_id=event_id, until=until, note=reason)
        if not moved:
            holder = next((str(row["held_by"]) for row in waiting if row["held_by"]), "somebody else")
            raise HTTPException(status_code=409, detail=f"{holder} has this card: it is theirs to release or withhold")
        # Relative, because the press row carries its own clock: no zone to get wrong.
        longer = f"held for up to {max(1, round((until - now) / 60))} more min"
        said = {"take": longer, "release": "released: the card goes out now", "withhold": "withheld"}
        await _write_press("hold", by, f"{said[move]} — {reason}" if reason else said[move], event_id, reason=reason)
        return {"move": move, "by": by, "event_id": event_id, "deliveries": moved, "until": until or None}

    # ── read side ─────────────────────────────────────────────────────────

    def _read_guard(
        x_read_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ) -> None:
        """X-Read-Token, or the standard Authorization: Bearer form.

        A route DEPENDENCY rather than a call each handler remembers to make:
        seven routes repeated the two header parameters and the invocation, and
        a guard you can forget to call is a guard that will eventually not be
        called. FastAPI reads the headers for it — the same shape hookprobe's
        `require_token` already uses.

        Both accepted because tooling speaks Bearer: Prometheus can carry a
        scrape credential from a FILE that way (its config has no env-var
        expansion), which keeps the token out of any config file."""
        configured = app.state.settings.read_token
        if not configured:
            return
        bearer = None
        if authorization and authorization.lower().startswith("bearer "):
            bearer = authorization[7:].strip()
        if not (token_ok(configured, x_read_token) or (bearer and token_ok(configured, bearer))):
            raise HTTPException(status_code=401, detail="read token required")

    @app.get("/live", dependencies=[Depends(_read_guard)])
    async def live_stream() -> StreamingResponse:
        """The ledger's wake-up line: one `changed` per write, a `ping` through the quiet.

        No rows: this board carries a source filter, an outcome filter, a search
        and a cursor, so "look again" is smaller than pushing rows the viewer
        may not be asking for — and it cannot get their filters wrong.
        """
        return StreamingResponse(
            live.stream(),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.get("/status", dependencies=[Depends(_read_guard)])
    async def status(
        source: str | None = None,
        outcome: str | None = None,
        skip_code: str | None = None,
        q: str | None = None,
        before_id: int | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """The board's data: recent events, deliveries, breaker and silence state as JSON."""
        now = now_ts()
        return {
            "queue": await app.state.store.queue_counts(),
            "fuse": app.state.fuse.snapshot(),
            "breakers": app.state.breaker.snapshot(now),
            "silences": await app.state.store.list_silences(now),
            "ui_links": app_settings.ui_links,
            "recent": await app.state.store.recent_events(
                limit, source=source, outcome=outcome, skip_code=skip_code, query=q, before_id=before_id
            ),
        }

    @app.get("/timeline", dependencies=[Depends(_read_guard)])
    async def timeline(
        limit: int = 50,
    ) -> dict[str, Any]:
        """What happened — one stream, chains gathered, with what each one spent.

        `/status` answers "recently" and `/trace/{id}` answers "this one".
        Neither answers "what happened", and the gap was measurable: reviewing a
        deployment meant five endpoints across two machines joined by eye.

        This is a PROJECTION, not a second ledger. The pipe already records every
        hop, because every handover goes through it by construction — the only
        thing missing was a way to read that as one thing. Nothing new is asked
        of any node, which is the point: a node here may be written by somebody
        else and run somewhere else, and a store it had to write to would take
        the replaceable node down with it.

        Cost appears per hop when a return door extracts `meta.cost_usd` into a
        field, and `unpriced_hops` counts the ones where it does not — because a
        free hop and an unpriced one are different facts and only the config
        knows which is which."""
        rows = await app.state.store.recent_events(min(limit * 4, 400))
        return render_timeline(rows, limit=limit)

    @app.get("/unseen", dependencies=[Depends(_read_guard)])
    async def unseen(
        hours: int = 24,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Which cards this pipe sent that nobody has opened.

        A board that says something is waiting cannot tell you WHICH waiting it
        is: a decision nobody has made, or a card nobody has seen. Those have
        different fixes — one needs a person to choose, the other needs somebody
        to look at why the card is not landing — and until now they were the
        same row. Three remediation proposals sat for days on the production
        deployment with no way to tell which of the two it was.

        Read state is delivery state, which is why it is here and not in a
        brain: this is the same axis as queued -> sent -> dead, and the pipe is
        the only component that holds a platform message id. It reads no alert
        content and makes no judgement about worth.

        Asked on demand rather than polled and stored. The question is only ever
        asked while somebody is looking, a poller would query the platform about
        every card forever, and a stored answer would go stale in the one
        direction that matters (unread becomes read, never the reverse).

        Three outcomes per card, and the third is the point: `unseen` (the
        platform says nobody), `seen` (it says somebody), and `unknown` — a
        bridge that could not be asked, a channel that is not a bridge, or a
        platform that will not report on that message. An unknown reported as
        unseen would be this feature telling the exact lie it exists to stop.
        """
        window = max(1, min(hours, 24 * 14))
        now = now_ts()
        # Bounded, newest first, and `checked` reports what was actually asked
        # about: a bridge answers this with one platform call PER ID, so "look
        # at everything" is a request that times out and returns unknowns.
        rows = await app.state.store.delivered_cards(now - window * 3600, limit=max(1, min(limit, 100)))
        by_channel: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            by_channel.setdefault(str(row["channel"]), []).append(row)
        unseen_rows: list[dict[str, Any]] = []
        counts = {"seen": 0, "unseen": 0, "unknown": 0, "unseen_asking": 0}
        for name, cards in by_channel.items():
            channel = app.state.config.channels.get(name)
            answers: dict[str, Any] | None = None
            if channel is not None and channel.type == "bridge":
                answers = await channels.ask_read_status(
                    app.state.http_client,
                    channel,
                    [str(c["platform_message_id"]) for c in cards[: channels.READ_BATCH_MAX]],
                    now,
                )
            for card in cards:
                answer = (answers or {}).get(str(card["platform_message_id"]))
                readers = answer.get("readers") if isinstance(answer, dict) else None
                if not isinstance(readers, int):
                    counts["unknown"] += 1
                    continue
                if readers > 0:
                    counts["seen"] += 1
                    continue
                counts["unseen"] += 1
                # What the card was FOR, from the bytes this pipe itself sent.
                # An unseen notification is noise; an unseen card with a button
                # on it is somebody waiting on an answer that was never asked
                # for. Reading `card.actions` is not reading the alert — the
                # pipe wrote that block, and the button LABELS are its own text.
                asks = button_labels(card.get("sent_body"))
                if asks:
                    counts["unseen_asking"] += 1
                unseen_rows.append(
                    {
                        "event_id": card["event_id"],
                        "channel": name,
                        "source": card["source"],
                        "title": card["title"],
                        "sent_at": card["sent_at"],
                        "waiting_hours": round((now - float(card["sent_at"] or now)) / 3600, 1),
                        "asking": asks,
                    }
                )
        return {"window_hours": window, "checked": len(rows), **counts, "cards": unseen_rows}

    @app.get("/attention", dependencies=[Depends(_read_guard)])
    async def attention(hours: int = 168) -> dict[str, Any]:
        """When a card reached a person, and when a PERSON pressed one: the two
        numbers the weekly page holds against pilot zero. A card is a delivery
        sent on a bridge, the channel a person reads; a press is a row in
        card_actions, the only evidence this service has that a person was
        there. Times and kinds, never who: the page does the arithmetic, and
        the night in its operator's own time zone.

        What an AGENT pressed is counted beside, under `agent_presses` and
        `agents`, and is in neither number above. An agent working the queue
        presses a dozen cards an hour, and folding those into `presses` would
        have made the one number the operator asked to see move — "a real
        person's presses" — for a reason that is not a person."""
        since = now_ts() - max(1, min(hours, 24 * 35)) * 3600
        bridges = {name for name, ch in app.state.config.channels.items() if ch.type == "bridge"}
        pressed = [a for a in await app.state.store.recent_actions(500) if float(a["pressed_at"]) >= since]
        people = [a for a in pressed if not is_agent(a["actor"])]
        agents = [a for a in pressed if is_agent(a["actor"])]
        return {
            "since": since,
            "cards": [d["sent_at"] for d in await app.state.store.sent_since(since) if d["channel"] in bridges],
            "presses": [{"kind": a["kind"], "pressed_at": a["pressed_at"]} for a in people],
            "people": len({a["actor"] for a in people if a["actor"]}),
            "agent_presses": [
                {"kind": a["kind"], "pressed_at": a["pressed_at"], "agent": agent_name(a["actor"])} for a in agents
            ],
            "agents": len({agent_name(a["actor"]) for a in agents}),
            "capped": len(pressed) >= 500,
        }

    @app.get("/trace/{ref}", dependencies=[Depends(_read_guard)])
    async def round_trip(
        ref: str,
    ) -> dict[str, Any]:
        """One alert's whole journey, from any handle it left behind: the
        original, where it fanned out to, what each processing system sent
        back, what a person pressed, and what the condition did afterwards.

        `ref` is an event id, the `hr-<id>` the pipe stamps on egress, a session
        key or work id a return door extracted, or the platform id of a card the
        pipe sent — each one minted or copied by the pipe itself, so the lookup
        reads identifiers and never content. Works from either end: ask about a
        return and you get the group assembled around its origin. Also the
        comparison view: every brain received the SAME payload, so differences
        in what came back are differences in judgement, not in input.
        """
        event_id = await app.state.store.resolve_ref(ref)
        trip = await app.state.store.round_trip(event_id) if event_id is not None else None
        if trip is None:
            raise HTTPException(status_code=404, detail="no such event")
        return trip

    @app.get("/audit/{event_id}", dependencies=[Depends(_read_guard)])
    async def audit_record(
        event_id: int,
    ) -> dict[str, Any]:
        """One operation as an accountability record: every hop, delivery,
        return, cost and human press, with bodies replaced by digests. The
        document an auditor is handed; /trace is where the bytes behind each
        digest live."""
        record = await app.state.store.audit_record(event_id)
        if record is None:
            raise HTTPException(status_code=404, detail="no such event")
        return record

    @app.get("/metrics", response_class=PlainTextResponse, dependencies=[Depends(_read_guard)])
    async def prometheus_metrics() -> str:
        """Prometheus text: events by door and outcome, deliveries, outbox, breaker state."""
        # Same guard as /status: the numbers describe the estate's alert flow.
        now = now_ts()
        return metrics.render(
            queue=await app.state.store.queue_counts(),
            fuse=app.state.fuse.snapshot(),
            silences=len(await app.state.store.list_silences(now)),
            retention_days=app.state.settings.retention_days,
            breakers=app.state.breaker.snapshot(now),
        )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Liveness only — no dependencies consulted, so an unhealthy ledger cannot hide a live process."""
        return {"status": "ok"}

    # ── admin: silences ───────────────────────────────────────────────────

    def _admin_guard(token: str | None) -> None:
        # No admin token configured = the endpoints do not exist, effectively:
        # an unconfigured instance cannot be muted by whoever finds the port.
        if not token_ok(app.state.settings.admin_token, token):
            raise HTTPException(status_code=403, detail="admin token required")

    @app.post("/silences")
    async def create_silence(request: Request, x_admin_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Admin: quiet a source, or one exact condition of it, for a window.

        Every silenced event still lands in the ledger. `condition` is the
        extracted title; omitted or empty keeps the old source-wide meaning.
        """
        _admin_guard(x_admin_token)
        data = await request.json()
        source = str(data.get("source", "*"))
        if source != "*" and source not in app.state.config.sources:
            raise HTTPException(status_code=400, detail="unknown source")
        minutes = int(data.get("minutes", 60))
        if minutes < 1 or minutes > 7 * 24 * 60:
            raise HTTPException(status_code=400, detail="minutes out of range (1..10080)")
        condition = str(data.get("condition") or "").strip()[:200]
        now = now_ts()
        silence_id = await app.state.store.add_silence(
            source, now + minutes * 60, str(data.get("note", "")), now, condition
        )
        return {
            "id": silence_id,
            "source": source,
            "condition": condition,
            "until_ts": now + minutes * 60,
        }

    # ── admin: config (the FILE stays the source of truth) ───────────────
    # The page is an editor for config.yaml, not a second config store:
    # GET returns the raw text (${ENV} refs, never resolved secrets), PUT
    # validates + writes atomically + hot-swaps, reload re-reads the file.
    # Validation failure changes NOTHING — the running config keeps serving.

    def _config_summary(loaded: Config) -> dict[str, Any]:
        return {
            "sources": sorted(loaded.sources),
            "channels": sorted(loaded.channels),
            "routes": [route.name for route in loaded.routes],
            "pipeline": [stage.name for stage in loaded.pipeline],
        }

    @app.get("/config")
    async def get_config(x_admin_token: str | None = Header(default=None)) -> JSONResponse:
        """Admin: the running config file, with inline `secret:` values redacted.

        This docstring used to say "with secrets redacted" while returning the
        file's bytes unchanged. It was true only by convention — every config in
        this family writes `secret: ${NAME}` — and a convention is not what a
        promise like that should rest on, least of all in a repository where the
        docstring IS the decision record.

        What is redacted: a `secret:` whose value is written out rather than
        referenced. What is NOT, deliberately:

        - `secret: ""` stays visible. An unsigned door is a fact an admin reading
          this needs, and hiding it behind the same mask as a real credential
          would make the two indistinguishable.
        - `secret: ${NAME}` stays visible. The name is the useful part and the
          value is not here.
        - URLs. A webhook URL can BE a credential (a Lark bot URL carries its
          token in the path), and this cannot tell one from an internal service
          address — so inline such a URL and this endpoint will serve it. Write
          it as `${NAME}`; `/topology` is the view that prints host only.
        """
        _admin_guard(x_admin_token)
        path = Path(app.state.settings.config_path)
        if not path.is_file():
            raise HTTPException(status_code=404, detail=f"no config file at {path}")
        return JSONResponse({"path": str(path), "yaml": _redact_secrets(path.read_text(encoding="utf-8"))})

    def _parse_config(text: str) -> Config:
        """The config this text would be, or a 400 in the parser's own words."""
        try:
            return Config.from_dict(yaml.safe_load(text) or {})
        except (ConfigError, Exception) as error:  # noqa: BLE001 — every parse error is a 400
            raise HTTPException(status_code=400, detail=f"{error.__class__.__name__}: {error}") from None

    def _write_config(text: str, candidate: Config) -> str:
        """Put `text` in the config file and serve `candidate`. Empty when done;
        otherwise why not, with the file and the running config as they were."""
        path = Path(app.state.settings.config_path)
        # Atomic replace: never leave a half-written config on disk.
        tmp_name = ""
        try:
            fd, tmp_name = tempfile.mkstemp(dir=str(path.parent) or ".", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.replace(tmp_name, path)
        except OSError as error:
            # Every compose in this family mounts the config read-only, so this is
            # the usual answer, not an edge: say so instead of a bare 500, and
            # leave both the file and the running config as they were.
            if tmp_name:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_name)
            # The reason is chosen from this table by the error's NUMBER, and the
            # error's own text goes to the log: this sentence is read on a card
            # and in an API answer, and an exception's text is not ours to send.
            logger.warning("the config file could not be written: %s", error)
            why = _UNWRITABLE.get(error.errno or 0, "the write failed")
            return (
                f"the config file cannot be written here ({why}) — "
                "edit it where it is mounted from, then POST /config/reload"
            )
        app.state.config = candidate
        return ""

    @app.put("/config")
    async def put_config(request: Request, x_admin_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Admin: replace the config after a dry parse — a config that cannot load never becomes the config."""
        _admin_guard(x_admin_token)
        text = (await request.body()).decode("utf-8")
        candidate = _parse_config(text)
        problem = _write_config(text, candidate)
        if problem:
            raise HTTPException(status_code=409, detail=problem)
        return {"applied": True, **_config_summary(candidate)}

    # ── admin: one change to the config, proposed ─────────────────────────
    # `PUT /config` above takes the whole file from whoever holds the admin
    # key. This takes ONE replacement, validates it exactly as that does, and
    # applies nothing: the change waits for a person's press on a card that
    # showed it (`config` in card_actions, `_apply_proposal` below). It exists
    # for the operator's door (docs/agents.md) — an agent that finds a routing
    # fault can say precisely what would fix it, and still cannot rewrite where
    # every alert goes.

    def _sha(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    async def _would(cfg: Config, name: str, payload: Any) -> dict[str, Any]:
        """What one payload would do through one door of `cfg`. A dry run: see `explain`."""
        source = cfg.sources.get(name)
        if source is None:
            return {"outcome": "no such door"}
        try:
            extracted = registry.SOURCE_ADAPTERS[source.adapter].parse(source, payload)
        except (ValueError, TypeError, KeyError, AttributeError):
            return {"outcome": "not a payload this door can read"}
        result = await _dry_run(cfg, source, payload, extracted)
        return {key: result[key] for key in ("outcome", "skip_code", "channels") if key in result}

    @app.post("/config/proposals")
    async def propose_config(request: Request, x_admin_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Admin: propose ONE replacement in the config file. Nothing is applied.

        `find` must name exactly one place in the file as it is on disk, and
        `replace` is what goes there. The answer is the diff a person will read,
        the file's digest before and after, and — given a `sample` (a source and
        a payload) — what that payload does through the config as it runs and
        what it would do through the proposed one. `dry_run` answers the same
        and keeps nothing.

        What is refused, and each for the reader of the card: a change that
        does not load (the parser's own sentence); one too large to read on a
        card; one that writes a secret out, or reaches into one — `GET /config`
        masks those, so the diff could not show what the press would apply; and
        the exact change a person has already put back.
        """
        _admin_guard(x_admin_token)
        try:
            data = json.loads(await _capped_body(request, _PRESS_MAX_BYTES) or b"{}")
        except ValueError:
            raise HTTPException(status_code=400, detail="body is not JSON") from None
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="body is not an object")
        find, put, by = str(data.get("find") or ""), str(data.get("replace") or ""), str(data.get("by") or "").strip()
        if not by:
            raise HTTPException(status_code=400, detail="by is required: who proposes, as the record should name them")
        path = Path(app.state.settings.config_path)
        if not path.is_file():
            raise HTTPException(status_code=404, detail=f"no config file at {path}")
        text = path.read_text(encoding="utf-8")
        places = text.count(find) if find else 0
        if places != 1:
            raise HTTPException(
                status_code=400, detail=f"`find` must name exactly one place in the config; it matches {places}"
            )
        at = text.index(find)
        proposed = text[:at] + put + text[at + len(find) :]
        if proposed == text:
            raise HTTPException(status_code=400, detail="this changes nothing: `replace` is what is there already")
        diff = list(
            difflib.unified_diff(
                _redact_secrets(text).splitlines(),
                _redact_secrets(proposed).splitlines(),
                "the config",
                "proposed",
                n=2,
                lineterm="",
            )
        )
        changed = [line for line in diff if line[:1] in "+-" and line[:3] not in ("+++", "---")]
        if _redact_secrets(put) != put or _redact_secrets(find) != find or not changed:
            raise HTTPException(
                status_code=400,
                detail="a proposal may not write a secret out, or change one that is: this door masks those, so "
                "a card could not show what a press would apply. Reference it as ${NAME}, or edit the file",
            )
        if len(changed) > _PROPOSAL_MAX_LINES or sum(len(line) for line in diff) > _PROPOSAL_MAX_CHARS:
            raise HTTPException(
                status_code=400,
                detail=f"too large to read on a card: {len(changed)} changed lines, and {_PROPOSAL_MAX_LINES} is "
                "the most. A change this size needs a person at the file",
            )
        candidate = _parse_config(proposed)
        base, digest = _sha(text), _sha(proposed)
        same = [row for row in await app.state.store.config_proposals(limit=200) if row["digest"] == digest]
        for row in same:
            if row["status"] == "put_back" and row["base"] == base:
                raise HTTPException(
                    status_code=409,
                    detail=f"proposal #{row['id']}, this exact change, was applied and put back by "
                    f"{row['decided_by'] or 'a person'}: their word on it stands",
                )
        answer: dict[str, Any] = {
            "diff": "\n".join(diff),
            "changes": len(changed),
            "base": base,
            "digest": digest,
            # Whether a press could apply it HERE: the kind is offered, there is
            # a key to sign its button with, and the file can be REPLACED — not
            # mounted read-only, and not itself a mount (one file bound into the
            # container opens for writing and still cannot be renamed over).
            "appliable": bool(
                "config" in app.state.config.card_actions
                and app_settings.action_secret
                and os.access(path, os.W_OK)
                and os.access(path.parent, os.W_OK)
                and not os.path.ismount(path)
            ),
            "summary": _config_summary(candidate),
        }
        sample = data.get("sample")
        if isinstance(sample, dict) and sample.get("source"):
            name = str(sample["source"])
            answer["sample"] = {
                "source": name,
                "before": await _would(app.state.config, name, sample.get("payload")),
                "after": await _would(candidate, name, sample.get("payload")),
            }
        if data.get("dry_run"):
            return {"dry_run": True, **answer}
        waiting = next((row for row in same if row["status"] == "proposed" and row["base"] == base), None)
        ident = (
            int(waiting["id"])
            if waiting
            else await app.state.store.add_config_proposal(
                by=by,
                reason=str(data.get("reason") or ""),
                at=at,
                find=find,
                put=put,
                base=base,
                digest=digest,
                now=now_ts(),
            )
        )
        logger.info("config proposal #%s by %s: %d changed line(s)", ident, by, len(changed))
        return {"id": ident, "already": waiting is not None, **answer}

    @app.get("/config/proposals")
    async def config_proposals(x_admin_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Admin: the changes proposed to this config, newest first, and where each stands."""
        _admin_guard(x_admin_token)
        return {"proposals": await app.state.store.config_proposals()}

    async def _apply_proposal(params: dict[str, Any], actor: str, now: float, *, act: bool = True) -> str:
        """A person pressed Apply, or Put it back, on a card that showed a proposed change.

        The button's token names the proposal AND the digest of the file with
        the change in it, so the press applies what its card showed or nothing:
        the config as it stood when the change was proposed, with exactly that
        change. A file edited since — by hand, by `PUT /config`, by another
        proposal — is left as that edit made it, and the answer says so.
        Putting back is the same press in the other direction, and only onto
        the file exactly as the proposal left it.

        Answers in a sentence and never with an error. With `act` off it only
        looks: the sentence a press would get that cannot act now, or nothing —
        which is how the card's door asks before it spends a button.
        """
        rows = await app.state.store.config_proposals(ident=int(params.get("proposal") or 0))
        if not rows or str(params.get("digest") or "") != rows[0]["digest"]:
            return "not done: this card is about no proposal this pipe holds"
        row = rows[0]
        back = str(params.get("move") or "apply") == "revert"
        was, now_is = ("applied", "put_back") if back else ("proposed", "applied")
        old, new = (row["put"], row["find"]) if back else (row["find"], row["put"])
        have, want = (row["digest"], row["base"]) if back else (row["base"], row["digest"])
        if row["status"] != was:
            return f"not done: proposal #{row['id']} is {str(row['status']).replace('_', ' ')}"
        try:
            text = Path(app.state.settings.config_path).read_text(encoding="utf-8")
        except OSError:
            return "not done: the config file cannot be read here"
        at = int(row["at"])
        changed = text[:at] + new + text[at + len(old) :]
        if _sha(text) != have or text[at : at + len(old)] != old or _sha(changed) != want:
            return (
                f"not done: the config was edited after proposal #{row['id']} was "
                f"{'applied' if back else 'made'}, and is left as that edit made it"
            )
        try:
            candidate = Config.from_dict(yaml.safe_load(changed) or {})
        except Exception:  # noqa: BLE001 — it loaded when it was proposed; a plugin or a variable has moved since
            return f"not done: proposal #{row['id']} no longer loads as a config here"
        if not act:
            return ""
        if not await app.state.store.settle_config_proposal(row["id"], was=was, now_is=now_is, by=actor, now=now):
            return f"not done: proposal #{row['id']} was decided a moment ago"
        problem = _write_config(changed, candidate)
        if problem:
            await app.state.store.settle_config_proposal(row["id"], was=now_is, now_is=was, by="", now=now)
            return f"not done: {problem}"
        logger.info("config proposal #%s %s by %s", row["id"], now_is, actor or "an operator")
        if back:
            return f"put back: the config is as it was before proposal #{row['id']}"
        return f"applied proposal #{row['id']}: the pipe is serving it now"

    @app.post("/config/reload")
    async def reload_config(x_admin_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Admin: re-read the config file from disk, same dry-parse rule as PUT."""
        _admin_guard(x_admin_token)
        try:
            candidate = Config.from_file(app.state.settings.config_path)
        except (ConfigError, FileNotFoundError, Exception) as error:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"{error.__class__.__name__}: {error}") from None
        app.state.config = candidate
        return {"applied": True, **_config_summary(candidate)}

    # ── admin: dead-letter retry ──────────────────────────────────────────

    @app.post("/deliveries/{delivery_id}/retry")
    async def retry_delivery(delivery_id: int, x_admin_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Admin: put one dead delivery back in the queue with a fresh attempt budget — or send a card
        that is waiting on a hold, or that an agent withheld, now."""
        _admin_guard(x_admin_token)
        if not await app.state.store.retry_delivery(delivery_id, now_ts()):
            raise HTTPException(status_code=404, detail="no dead, held or withheld delivery with that id")
        return {"requeued": delivery_id}

    @app.delete("/silences/{silence_id}")
    async def remove_silence(silence_id: int, x_admin_token: str | None = Header(default=None)) -> dict[str, Any]:
        """Admin: lift a silence before its window ends."""
        _admin_guard(x_admin_token)
        if not await app.state.store.delete_silence(silence_id):
            raise HTTPException(status_code=404, detail="no such silence")
        return {"deleted": silence_id}

    return app
