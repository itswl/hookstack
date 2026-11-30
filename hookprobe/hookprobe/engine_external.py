"""external: the turn is offered to an investigator outside this node, and waits for its report.

Not a runtime this node drives. `claude`, `codex` and `pi` each run a model
inside the container, on a network with no route out; this adapter runs
nothing. It OFFERS the turn — the same message a model would have been handed —
and waits. An agent that works the queue through the operator's door
(docs/agents.md) takes the investigation, looks with whatever it has, and
reports back; the report lands where a node's own report lands.

It moves "who is investigating" from a property of a container to a property
of the queue — the move the door already made for "who answered". What that
costs is said here rather than discovered: this node sees none of the looking.

The Runtime Contract (service.Engine) has five obligations. How an adapter that
drives nothing meets them, and where it cannot:

  * a gate BEFORE a tool — this node runs no tool on such a turn, so there is
    no call for its gate to judge. What the agent outside ran is outside this
    node's gate by construction, and the adapter does not pretend otherwise:
    every result is marked `unaudited`, and the service treats an unaudited
    report as words for a person. No line in it queues a memory, files a
    ruling, parks a procedure or becomes a runbook.
  * an audit record the agent cannot edit — this module writes it: one line
    when the turn is taken and one when the report arrives, each naming who.
    It records THAT someone looked and answered. It cannot record what they
    ran, and the line says `external: true` so no reader takes it for a call.
  * a session id that outlives the process — derived from the session key. The
    OFFER does not survive a restart: the service continues the run on the next
    boot and the turn is offered again, with the same message.
  * incremental events — `session` first, then a line when the turn is offered,
    one when it is taken, and the report.
  * cost or None — None, always. This node spent nothing it can count, and
    what the agent spent is not this node's to price. What the agent SAYS it
    spent is kept beside the run, marked as its own word, and never reaches
    the budget breaker.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from hookprobe import audit
from hookprobe.engine import EngineResult
from hookprobe.settings import Settings

logger = logging.getLogger("hookprobe.engine.external")


class TakenError(RuntimeError):
    """Somebody else has this investigation, or nobody has taken it yet."""


def session_id_for(session_key: str) -> str:
    """Derived, never random: a resume after a restart must land on the same id."""
    return "external-" + hashlib.sha256(session_key.encode("utf-8")).hexdigest()[:16]


@dataclass
class _Offer:
    message: str
    since: float
    taken: asyncio.Event = field(default_factory=asyncio.Event)
    by: str = ""
    taken_at: float = 0.0
    # What came back: the report, and why there is none when there is none.
    text: str = ""
    failure: str = ""
    answered: asyncio.Event = field(default_factory=asyncio.Event)


class ExternalEngine:
    """A turn offered to whoever takes it, driven to satisfy the Runtime Contract."""

    def __init__(self, settings: Settings, *, offer_seconds: float | None = None) -> None:
        self._settings = settings
        self._workdir = settings.workdir
        self._offer_seconds = float(settings.external_offer_seconds if offer_seconds is None else offer_seconds)
        self._offers: dict[str, _Offer] = {}

    def describe_inputs(self, *, resume: str | None = None) -> dict[str, Any]:
        """What this turn puts in front of nobody here: the offer, and how long it stands."""
        return {
            "model": "",
            "runtime": "external",
            "unaudited": True,
            "offer_seconds": self._offer_seconds,
            "resumed": bool(resume),
        }

    async def stop(self) -> bool:
        """False, always: there is nothing here to wind down, and nothing to bill.

        `stop()` names no turn — the contract's adapters run one at a time and
        it means "the one that is running". Here many offers stand at once, each
        with somebody else behind it, so an engine-wide stop would end every
        other investigator's turn because one run's clock ran out. Answering
        False makes the service cancel the one run it meant, which is the whole
        of what a stop is on this adapter: the offer goes, and the record says
        who had taken it.
        """
        return False

    # ── the two things an investigator outside does ───────────────────────

    def offers(self) -> list[dict[str, Any]]:
        """What is on offer now, newest first as every list here is; who took each, where somebody has."""
        return [
            {
                "session": key,
                "since": round(o.since, 3),
                "taken_by": o.by,
                "taken_at": round(o.taken_at, 3) or None,
                # When an offer nobody has taken lapses. A taken one has the run's own clock instead.
                "until": None if o.by else round(o.since + self._offer_seconds, 3),
            }
            for key, o in sorted(self._offers.items(), key=lambda item: item[1].since, reverse=True)
            if not o.answered.is_set()
        ]

    def take(self, session_key: str, by: str) -> dict[str, Any]:
        """Take one offered turn. The answer is the brief: the message a model would have had."""
        offer = self._offers.get(session_key)
        if offer is None or offer.answered.is_set():
            raise LookupError(session_key)
        if offer.by and offer.by != by:
            raise TakenError(offer.by)
        if not offer.by:
            offer.by, offer.taken_at = by, time.time()
            self._record(session_key, "taken by", by)
            offer.taken.set()
        return {"session": session_key, "brief": offer.message, "taken_by": by, "taken_at": round(offer.taken_at, 3)}

    def report(self, session_key: str, by: str, *, text: str = "", failure: str = "") -> None:
        """Hand the report in — or say there is none and why. Only whoever took the turn may."""
        offer = self._offers.get(session_key)
        if offer is None or offer.answered.is_set():
            raise LookupError(session_key)
        if offer.by != by:
            raise TakenError(offer.by)
        offer.text, offer.failure = text, failure
        self._record(session_key, "reported by" if text else "given back by", by)
        offer.answered.set()

    def _record(self, session_key: str, what: str, by: str) -> None:
        # Obligation two, as far as it can be met: who, when, and that it was
        # from outside. `tool` is the adapter's own name — there was no call.
        audit.append(
            self._workdir / "audit",
            {
                "ts": round(time.time(), 3),
                "session": session_key,
                "tool": "external",
                "detail": f"{what} {by}",
                "error": False,
                "external": True,
            },
        )

    # ── the turn ──────────────────────────────────────────────────────────

    async def run(
        self,
        *,
        message: str,
        session_key: str,
        resume: str | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> EngineResult:
        emit = on_event or (lambda event: None)
        started = time.monotonic()
        session_id = resume or session_id_for(session_key)
        # Obligation four: the id is the first thing out.
        emit({"type": "session", "id": session_id})
        offer = self._offers[session_key] = _Offer(message=message, since=time.time())
        emit({"type": "text", "text": "offered to an investigator outside this node"})

        def result(text: str = "", error: str | None = None) -> EngineResult:
            return EngineResult(
                text=text,
                message_count=1 if text else 0,
                # Obligation five: nobody here counted, and a zero would say free.
                cost_usd=None,
                error=error,
                session_id=session_id,
                duration_ms=int((time.monotonic() - started) * 1000),
                unaudited=True,
            )

        try:
            try:
                await asyncio.wait_for(offer.taken.wait(), timeout=self._offer_seconds)
            except TimeoutError:
                logger.info("external offer lapsed session=%s after %ss", session_key, self._offer_seconds)
                return result(error=f"nobody took the investigation in the {self._offer_seconds:g}s it was on offer")
            if offer.by:
                emit({"type": "text", "text": f"taken by {offer.by}"})
            # No clock of its own from here: the run's timeout is the bound. The
            # service ends this turn by cancelling it (see `stop`), which lands
            # in the `finally` below.
            await offer.answered.wait()
            if offer.failure:
                return result(error=f"the investigator gave it back: {offer.failure}"[:300])
            emit({"type": "text", "text": offer.text[:500]})
            logger.info("external report session=%s by=%s chars=%s", session_key, offer.by, len(offer.text))
            return result(text=offer.text)
        finally:
            self._offers.pop(session_key, None)
            if offer.by and not offer.answered.is_set():
                # Cancelled under whoever had it: the run's clock, or a person's
                # Stop. Their report now has nowhere to land, and the audit says
                # whose it would have been.
                self._record(session_key, "ended before a report from", offer.by)
