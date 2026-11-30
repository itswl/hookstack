"""Run state: an in-memory map plus one JSON file per run.

Finished results are persisted because they are the part somebody is still
waiting to read. In-flight runs are checkpointed at spawn for a different
reason: their live state (task, events) dies with the process, but the FACT
that an investigation was running must not — a relay-born run has no poller
on the other side, only a pipe waiting for a report. After a restart the
service sweeps these orphans into failed runs that report themselves.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from hookprobe.actors import is_agent
from hookprobe.files import atomic_write

# A ruled_by that starts with this marks a verdict a PATROL inferred from a run's
# own evidence rather than one a person filed. Prefix rather than an exact value
# so a future patrol can say which one it was without breaking the count.
INFERRED_BY_PREFIX = "patrol:"

RUNNING = "running"
COMPLETED = "completed"
FAILED = "failed"

_UNSAFE = re.compile(r"[^A-Za-z0-9._:-]")
# Long enough for any key an operator will ever read, short enough to leave
# room for the digest below inside a filesystem's 255-byte name limit.
_MAX_STEM = 200


def _filename(session_key: str) -> str:
    """One file per session key — and only ever one key per file.

    Truncation used to be the whole rule, so two keys longer than the limit that
    differed only past it named the same file: each finish() overwrote the
    other's report, and after a restart a lookup for one answered with the
    other's. The event door builds keys from an unbounded source and event id,
    which is exactly where that happens. A key that fits is still named
    literally — the case files on the volume predate this and must stay
    readable — and a longer one carries a digest of the WHOLE key, which is the
    part truncation threw away.
    """
    safe = _UNSAFE.sub("_", session_key)
    if len(safe) <= _MAX_STEM:
        return safe + ".json"
    digest = hashlib.sha256(session_key.encode("utf-8")).hexdigest()[:12]
    return f"{safe[: _MAX_STEM - len(digest) - 1]}-{digest}.json"


@dataclass(slots=True)
class Run:
    session_key: str
    run_id: str
    status: str = RUNNING
    text: str = ""
    message_count: int = 0
    error: str | None = None
    cost_usd: float | None = None
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    # Which model this session's turns are requested on — REQUESTED, not served.
    model: str = ""
    # And where that name was sent. Recorded per run, not read from config at
    # display time, because the destination moves: every run on this deployment
    # says `claude-opus-5`, and they were served by Anthropic, then DeepSeek,
    # then BigModel. A board that resolved it live would relabel history.
    model_endpoint: str = ""
    # Where the run came from: "" (API/UI) or "relay" (the pipe's event door —
    # these report back to the pipe when they finish).
    origin: str = ""
    # Outcome of the return delivery for relay-born runs: "", "sent", "failed: …".
    return_status: str = ""
    # What the event door knew about the alert (title/level/source/event_id) —
    # echoed back to the pipe so its probe-notify source can dress the report.
    meta: dict = field(default_factory=dict)
    # Set once the engine reports back; the handle for follow-up turns.
    engine_session_id: str | None = None
    # What auto-distill did at the end of this run: {"installed": name} or
    # {"skipped": reason}, empty when the loop is off. Recorded rather than
    # only logged — "it silently did nothing again" is the failure the feature
    # exists to end, and a log line nobody greps is how that hides.
    distilled: dict = field(default_factory=dict)
    # A human's ruling on whether this investigation earned its bill:
    # "useful", "useless", or empty until somebody says. The cost side has been
    # measured to the cent since the ledger existed — per model, per turn, cache
    # reads and all — and the worth side was measured nowhere, so the first
    # question anyone asks about adopting this ("you want me to pay a model per
    # alert?") had no number on this side to answer with. ruled_by is the opaque
    # IM user id the channel gave the pipe, when it gave one.
    #
    # ruled_by also says WHAT KIND of ruling this is, and that distinction is
    # load-bearing: a patrol can infer a verdict from a run's own evidence, and
    # a column that mixed a model's inference with a person's judgement would
    # answer the adoption question with the model's own opinion of itself. The
    # judge side settled this the same way — infer, and say it is an inference.
    # An inferred ruling therefore carries a reason; a person clicking a list
    # does not have to.
    ruling: str = ""
    ruled_at: float | None = None
    ruled_by: str = ""
    ruled_why: str = ""
    # The message of the turn currently in flight (or the last one asked).
    current_message: str = ""
    # Finished turns, oldest first: {"message", "text", "error", "run_id",
    # "cost_usd", "finished_at", "usage", "model_usage", "duration_ms",
    # "events"}. A failed follow-up appends a turn instead of erasing the
    # answer somebody already read.
    turns: list[dict] = field(default_factory=list)
    # The in-flight turn's process feed (tool calls + narration), reset at
    # each spawn; moved onto the turn record when it finishes.
    events: list[dict] = field(default_factory=list)
    # What the engine resolved to put in front of the model for the current
    # turn — model, skill layers, subagent roles, prompt/memory digests, MCP
    # servers. Recorded because those files live on a mutable volume: without
    # it, a report cannot be explained once the volume has moved on.
    inputs: dict = field(default_factory=dict)

    @property
    def finished(self) -> bool:
        return self.status in (COMPLETED, FAILED)


def turn_cost(turn: dict[str, Any], price: Callable[[Any], float | None] | None = None) -> float | None:
    """One recorded turn's cost, the way every reader in this service reads it.

    Priced from the tokens the turn recorded when the node declares its rates
    (`price` is then the node's pricer), otherwise the dollar figure recorded
    with it. ONE function because the same turn is counted in five places —
    the budget window, the run list and its spend bars, the run page, the work
    board — and on 2026-09-23 lowering a ceiling showed what happens when they
    disagree: a breaker that refuses at a number no page shows. A turn with no
    usage keeps its recorded figure, so a runtime that reports dollars and no
    tokens is still counted.
    """
    priced = price(turn.get("usage")) if price is not None else None
    if priced is not None:
        return priced
    cost = turn.get("cost_usd")
    return float(cost) if cost is not None else None


class RunStore:
    def __init__(self, results_dir: Path) -> None:
        self._results_dir = results_dir
        self._runs: dict[str, Run] = {}
        self._scanned = False
        results_dir.mkdir(parents=True, exist_ok=True)

    def create(self, run: Run) -> None:
        self._runs[run.session_key] = run

    def get(self, session_key: str) -> Run | None:
        run = self._runs.get(session_key)
        if run is not None:
            return run
        return self._load(session_key)

    def finish(self, run: Run) -> None:
        run.finished_at = time.time()
        self._write(run)

    def checkpoint(self, run: Run) -> None:
        """Persist an in-flight run, so a restart can settle it instead of losing it."""
        self._write(run)

    def annotate(self, run: Run) -> None:
        """Persist something recorded ABOUT a run, without moving its clock.

        finish() stamps finished_at, which is right for a turn that just settled
        and wrong for everything that happens after one. An operator ruling on a
        week-old investigation is the case: through finish() it would restamp
        that run as having just landed, sorting it to the top of the board and
        into the middle of the spend window it never belonged to.
        """
        self._write(run)

    def _write(self, run: Run) -> None:
        self._runs[run.session_key] = run
        path = self._results_dir / _filename(run.session_key)
        # Persistence is best-effort; the in-memory copy still serves.
        with contextlib.suppress(OSError):
            atomic_write(path, json.dumps(asdict(run), ensure_ascii=False).encode("utf-8"))

    def active_count(self) -> int:
        return sum(1 for run in self._runs.values() if not run.finished)

    def spend_since(self, cutoff: float, reprice: Callable[[Any], float | None] | None = None) -> float:
        """Model spend across all origins from turns finished after `cutoff`.

        In-flight turns have no recorded cost yet, so the figure trails reality
        by at most max_concurrent unfinished runs — the breaker reading it is
        a brake, not an invoice.

        `reprice`, when the node declares its rates, prices each turn from the
        TOKENS it recorded instead of adding up the dollar figure stored beside
        them. The stored figure is whatever priced the turn at the time, and on
        a node that had no rates that was the runtime's own table: the work
        stack ran for weeks on the CLI's list prices for a model it was not the
        one billing, 30 to 60 times the gateway's rate. Declaring the rates
        fixed the NEXT turn and left the breaker adding up the old ones — so
        lowering a ceiling to its real-dollar size on the same day tripped it
        on money that was never spent, and the watcher would have been refused
        for most of the following day (2026-09-23). Tokens are measured; the
        stored dollars were an opinion. The records themselves are not
        rewritten: what a run was priced at when it ran stays on the run.

        A turn with no usage keeps its stored cost, so a runtime that reports
        dollars and no tokens is still counted.
        """
        self._scan_disk_once()
        total = 0.0
        for run in self._runs.values():
            for turn in run.turns:
                finished = turn.get("finished_at")
                if not finished or finished < cutoff:
                    continue
                cost = turn_cost(turn, reprice)
                if cost:
                    total += cost
        return total

    def unpriced_since(self, cutoff: float) -> int:
        """Turns after `cutoff` that never reported a cost — the breaker's blind spot.

        A turn the wall clock cut off spent real money the engine never got to
        report, and spend_since can only add up what was reported, so the most
        expensive failures land in the window as $0. This is the count that
        keeps that undercount from being silent: a refusal records 0.0 and is
        genuinely free, while an unreported turn records None and is not.
        """
        self._scan_disk_once()
        count = 0
        for run in self._runs.values():
            for turn in run.turns:
                finished = turn.get("finished_at")
                if finished and finished >= cutoff and turn.get("cost_usd") is None:
                    count += 1
        return count

    def rulings_since(self, cutoff: float) -> tuple[int, int, int, int, int]:
        """(investigations, ruled useful, ruled useless, of those inferred, of those an agent ruled).

        Counted off the same turn timestamps spend_since reads, so "N
        investigations, $X, M found the cause" is one sentence about one set of
        runs rather than three numbers from three different periods. A ruling
        arriving late still lands on its own run's window: the ruling is not what
        puts a run in the count, the turn it billed for is.

        The fourth and fifth numbers are the same argument twice: a worth figure
        quoted at somebody deciding whether to pay must not be a model's opinion
        of itself presented as a person's. The fourth is a patrol's inference; the
        fifth, since 2026-11-30, is an operator AGENT's ruling (docs/agents.md) —
        an operator's answer, by a non-person, and so apart from the rest.
        Subtract both from the ruled total to read how many PEOPLE answered.
        """
        self._scan_disk_once()
        investigations = useful = useless = inferred = by_agents = 0
        for run in self._runs.values():
            if not any((turn.get("finished_at") or 0) >= cutoff for turn in run.turns):
                continue
            investigations += 1
            if run.ruling == "useful":
                useful += 1
            elif run.ruling == "useless":
                useless += 1
            else:
                continue
            if run.ruled_by.startswith(INFERRED_BY_PREFIX):
                inferred += 1
            elif is_agent(run.ruled_by):
                by_agents += 1
        return investigations, useful, useless, inferred, by_agents

    def cache_since(self, cutoff: float) -> tuple[int, int, int]:
        """(fresh_input_tokens, cache_read_tokens, cache_written_tokens) across
        turns after `cutoff`.

        Worth watching rather than assuming. Measured on this deployment: the
        prompt an investigation carries before its alert is even mentioned is
        ~29k tokens of the harness's own system prompt and tool schemas — not
        ours to trim, since neither the prompt preset nor the allowed-tools list
        moves it. What is left is whether that fixed prefix gets reused, and
        these are the numbers that say so.

        Writes are returned on purpose. This used to be a pair, on the argument
        that the provider cached implicitly and writes were always zero — true
        of one provider, and then a GPT-class model behind an Anthropic-dialect
        gateway reported 123k tokens WRITTEN against 69k read on a single turn.
        Reads over reads-plus-fresh then said "98% cached" of a turn that had
        paid for more context than it reused. The ratio the callers compute is
        reads over everything the prompt was made of: fresh, read, written.
        """
        self._scan_disk_once()
        fresh = cached = written = 0
        for run in self._runs.values():
            for turn in run.turns:
                finished = turn.get("finished_at")
                if not finished or finished < cutoff:
                    continue
                usage = turn.get("usage") or {}
                fresh += int(usage.get("input_tokens") or 0)
                cached += int(usage.get("cache_read_input_tokens") or 0)
                written += int(usage.get("cache_creation_input_tokens") or 0)
        return fresh, cached, written

    def list_runs(self, limit: int = 100) -> list[Run]:
        """Newest first, including finished runs persisted by earlier processes."""
        self._scan_disk_once()
        runs = sorted(self._runs.values(), key=lambda run: run.created_at, reverse=True)
        return runs[: max(1, limit)]

    def _scan_disk_once(self) -> None:
        # New files only ever appear through finish(), which also populates
        # the in-memory map — one scan at first listing covers restarts.
        if self._scanned:
            return
        self._scanned = True
        for path in self._results_dir.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                key = str(data.get("session_key") or "")
                if key and key not in self._runs:
                    self._runs[key] = Run(**data)
            except (OSError, TypeError, ValueError):
                continue

    def _load(self, session_key: str) -> Run | None:
        wanted = _filename(session_key)
        try:
            path = next((p for p in self._results_dir.iterdir() if p.name == wanted), None)
        except OSError:
            path = None
        if path is None:
            # A case file written before _filename learned to keep long keys
            # apart sits under the old truncated name. The disk scan finds it
            # by the key recorded inside it, and runs once per process, so a
            # miss on a key that was never a run stays cheap.
            self._scan_disk_once()
            return self._runs.get(session_key)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            run = Run(**data)
        except (OSError, TypeError, ValueError):
            return None
        self._runs[session_key] = run
        return run
