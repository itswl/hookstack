"""SQLite persistence: events, decisions, deliveries, silences.

One decision row per event — the router's memory of WHY. Deliveries are an
outbox: a row is a promise to send, and every promise ends in exactly one of
sent / dead, with the attempt count and last error kept in the open.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import aiosqlite

from hookrelay.actors import is_agent
from hookrelay.timeline import minted_work_id

logger = logging.getLogger("hookrelay.store")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    received_at REAL NOT NULL,
    fingerprint TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    level TEXT NOT NULL DEFAULT 'info',
    fields_json TEXT NOT NULL DEFAULT '{}',
    payload_json TEXT NOT NULL DEFAULT '{}',
    -- The id this event QUOTED back, when a brain echoed ours. First-class and
    -- indexed rather than buried in the trace, because gathering N brains'
    -- work under one original alert is a query, not a scan.
    correlation_id TEXT,
    -- Tri-state recovery flag: NULL = the source template stated nothing
    -- (receivers fall back to their own detection), 0/1 = the upstream
    -- platform stated the fact. Deliberately NOT a field: fields build
    -- identity, and a flag that flips between firing and recovery would
    -- split the pair.
    is_recovery INTEGER,
    reference TEXT,
    -- When a second delivery was sent because nobody had touched this alert.
    -- NULL = never escalated, which is also what every row says when the
    -- feature is off. Stamped BEFORE the deliveries are enqueued, so it bounds
    -- the escalation to one per event rather than one per worker tick.
    escalated_at REAL
);
CREATE INDEX IF NOT EXISTS ix_events_fp_time ON events (fingerprint, received_at);
-- ix_events_correlation is created in _migrate(), NOT here: this script runs
-- against ledgers written by older builds, and indexing a column that table
-- does not have yet fails the whole open. (It did — on a ledger with 173 real
-- events in it, which is why the migration test exists.)

CREATE TABLE IF NOT EXISTS decisions (
    event_id INTEGER PRIMARY KEY REFERENCES events (id),
    outcome TEXT NOT NULL,               -- routed | skipped
    skip_code TEXT,                      -- duplicate | silenced | no_route
    channels_json TEXT NOT NULL DEFAULT '[]',
    steps_json TEXT NOT NULL DEFAULT '[]'
);

-- One row per door that is currently overdue, claimed by whichever tick noticed
-- first. It is DELETED when the door speaks again rather than updated, so the
-- table's own size is the count of doors currently silent — and so the next
-- silence after a recovery alarms again instead of being suppressed by a stamp
-- from last week.
CREATE TABLE IF NOT EXISTS absences (
    source TEXT PRIMARY KEY,
    claimed_at REAL NOT NULL,
    last_seen_at REAL
);

CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL REFERENCES events (id),
    channel TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',   -- queued | sent | dead | withheld
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at REAL NOT NULL,
    sent_at REAL,
    last_error TEXT,
    -- A card that waits for an agent's first look (Config.hold). While
    -- `held_until` is ahead of the clock the row is `queued` and not due;
    -- `held_by` is who took it, '' while nobody has; `held_note` their reason.
    -- `withheld` is an agent's word that the card need not go: terminal for the
    -- worker, on the board for a person, and sent by a person's retry.
    held_until REAL,
    held_by TEXT NOT NULL DEFAULT '',
    held_note TEXT NOT NULL DEFAULT '',
    -- The exact body of the last attempt, as it left the socket. Body only,
    -- never the headers: headers carry signatures and tokens.
    sent_body TEXT
);
CREATE INDEX IF NOT EXISTS ix_deliveries_due ON deliveries (status, next_attempt_at);
CREATE INDEX IF NOT EXISTS ix_deliveries_channel_sent ON deliveries (channel, sent_at);
-- Every read of this table that is not the worker's queue looks it up BY EVENT:
-- the status page's ledger rows, /trace, and the retention sweep's "is anything
-- still queued for this event". Without an index each of those is a full scan,
-- and /status asks it once per event on the page.
CREATE INDEX IF NOT EXISTS ix_deliveries_event ON deliveries (event_id);

CREATE TABLE IF NOT EXISTS silences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,                -- '*' silences everything
    condition TEXT NOT NULL DEFAULT '',  -- exact title; '' = every condition of that source
    until_ts REAL NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);

-- Every press on a card's offer, whoever pressed. Until 2026-11-30 that was a
-- human on a card; an agent that operates this stack presses the same offers
-- through the operator's door (docs/agents.md), and `actor` says which: a person
-- is an opaque IM user id, an agent is `agent:<name>` (hookrelay/actors.py). Every
-- reader that means "a person" — the cold-alert sweep, /attention — leaves that
-- prefix out, so those numbers still count people.
-- Two jobs in one table:
--   single use — `jti` is UNIQUE, so the second press of a button that spends
--     money (a follow-up turn, an approved command) is refused by identity
--     rather than by guessing. A card forwarded into a group chat is a token in
--     everyone's scrollback; this is what stops it being a reusable key.
--   the human half of the timeline — the ledger recorded what the machine did
--     to an alert and stopped there. /trace can now answer "and what did a
--     person do about it", which is the question a morning review opens with.
CREATE TABLE IF NOT EXISTS card_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    jti TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    event_id INTEGER,
    correlation_id TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT '',       -- opaque IM user id; never a name
    outcome TEXT NOT NULL DEFAULT '',     -- what the pipe did with it
    pressed_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_card_actions_event ON card_actions (event_id);
CREATE INDEX IF NOT EXISTS ix_card_actions_correlation ON card_actions (correlation_id);

-- One row per inbound signature this pipe has already accepted, so a capture
-- replayed inside the skew window is answered like a duplicate instead of being
-- walked through the pipeline a second time. The window is the signature's own
-- (`max_skew_seconds`, the same 300s `verify_signature` bounds a captured
-- request to), and the token carrying the source name keeps two sources that
-- happen to share a secret from spending each other's rows. Rows are pruned to
-- the window on every claim, so the table is bounded by the window rather than
-- by uptime.
--
-- Deliberately a SECOND identity beside the content fingerprint
-- (`recent_duplicate`): that one folds a restatement of the same alert however
-- it was signed, this one folds the same signed BYTES however long ago the
-- content window closed. An alert replayed at t=200s is inside the skew but
-- outside the 120s content window, and without this it would buy a fresh judge
-- call — which is the whole reason a replay cache exists.
CREATE TABLE IF NOT EXISTS spent_signatures (
    token TEXT NOT NULL PRIMARY KEY,
    seen_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_spent_signatures_seen ON spent_signatures (seen_at);
CREATE TABLE IF NOT EXISTS pending_signatures (
    token TEXT NOT NULL PRIMARY KEY,
    owner TEXT NOT NULL,
    expires_at REAL NOT NULL
);

-- A change to this pipe's own routing that somebody PROPOSED and nobody has
-- applied: one exact replacement in the config file, at one place, and never
-- the file itself — the file can carry a credential in a URL, and a ledger is
-- backed up and exported in ways a mounted config is not. `base` and `digest`
-- are the file's sha256 before and after, which is all a press needs to know
-- that what it applies is what was read: the config as it stood when the
-- change was proposed, with exactly this change in it. `put_back` is a
-- person's word that it should not stand, and the same change is not proposed
-- over it.
CREATE TABLE IF NOT EXISTS config_proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    proposed_by TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    at INTEGER NOT NULL,                       -- where in the file `find` begins
    find TEXT NOT NULL,
    put TEXT NOT NULL,
    base TEXT NOT NULL,
    digest TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'proposed',   -- proposed | applied | put_back
    decided_at REAL,
    decided_by TEXT NOT NULL DEFAULT ''
);
"""


# The synthetic source every press is recorded under. app.py names it for the
# card path; the store names it for the path that writes one itself
# (record_press), and one spelling in each would be a press the board draws and
# the sweep cannot find.
_ACTION_SOURCE = "card-action"


def button_labels(sent_body: Any) -> list[str]:
    """The button labels this pipe put on a card, or none.

    From the stored body rather than a new column: `sent_body` is already the
    exact octets that left the socket, kept for exactly this kind of question.
    A card with no buttons told somebody something; a card with buttons asked
    them for something, and only the second kind going unanswered is a problem
    anybody has to fix. The labels are the pipe's own text, never the alert's.
    """
    try:
        actions = (json.loads(sent_body or "{}").get("card") or {}).get("actions") or []
    except (ValueError, AttributeError):
        return []
    return [str(a.get("text") or "")[:80] for a in actions if isinstance(a, dict)]


class Transaction:
    """The write side of one atomic unit — statements only, never a commit.

    Every method here is a plain statement against the shared connection. What
    makes them a unit is Store.transaction(), which holds the write lock around
    them and commits once at the end; a commit in here would defeat the whole
    point by ending the transaction early. That is also why this class is
    handed out rather than exposed: you cannot get one without the lock.

    Reads live here too, so a read taken as part of a decision sees the same
    snapshot as the writes that follow it — which is what closes the dedup race:
    "is this a duplicate" and "insert it" used to be two transactions with a gap
    wide enough for a second copy of the same webhook to pass through.
    """

    def __init__(self, db: aiosqlite.Connection) -> None:
        self._db = db

    async def recent_duplicate(self, fp: str, window_seconds: int, now: float) -> dict[str, Any] | None:
        cursor = await self._db.execute(
            "SELECT id, received_at FROM events WHERE fingerprint = ? AND received_at >= ? ORDER BY id DESC LIMIT 1",
            (fp, now - window_seconds),
        )
        row = await cursor.fetchone()
        return dict(row) if row else None

    async def recent_routed(
        self, source: str, key_field: str, key: str, window_seconds: int, now: float
    ) -> dict[str, Any] | None:
        """The newest event through this door with this condition that was
        actually ROUTED inside the window — what the fold stage anchors on.
        Routed, not merely received: a folded repeat must not extend the
        window, or a flapping condition would surface never instead of once."""
        if key_field == "title":
            where, value = "e.title = ?", key
        else:
            if not key_field.replace("_", "").isalnum():
                return None
            where, value = f"json_extract(e.fields_json, '$.{key_field}') = ?", key
        cursor = await self._db.execute(
            f"SELECT e.id, e.received_at FROM events e JOIN decisions d ON d.event_id = e.id"  # nosec B608
            f" WHERE e.source = ? AND {where} AND d.outcome = 'routed' AND e.received_at >= ?"
            " ORDER BY e.id DESC LIMIT 1",
            (source, value, now - window_seconds),
        )
        row = await cursor.fetchone()
        return dict(row) if row else None

    async def condition_ledger(
        self, source: str, key_field: str, key: str, skip_code: str, since: float
    ) -> list[dict[str, Any]]:
        """Every card this condition cost through this door since `since`, and
        every repeat folded under `skip_code`, oldest first — what the fold
        stage widens its window and writes its digest from."""
        if key_field == "title":
            where, value = "e.title = ?", key
        else:
            if not key_field.replace("_", "").isalnum():
                return []
            where, value = f"json_extract(e.fields_json, '$.{key_field}') = ?", key
        cursor = await self._db.execute(
            "SELECT e.id, e.received_at, e.is_recovery, d.outcome FROM events e JOIN decisions d ON d.event_id = e.id"
            f" WHERE e.source = ? AND {where} AND e.received_at >= ?"  # nosec B608
            " AND (d.outcome = 'routed' OR (d.outcome = 'skipped' AND d.skip_code = ?)) ORDER BY e.id",
            (source, value, since, skip_code),
        )
        return [dict(row) for row in await cursor.fetchall()]

    async def insert_event(
        self,
        source: str,
        fp: str,
        extracted: dict[str, Any],
        payload_json: str,
        now: float,
        correlation_id: str | None = None,
    ) -> int:
        cursor = await self._db.execute(
            "INSERT INTO events (source, received_at, fingerprint, title, body, level, fields_json, payload_json,"
            "                   correlation_id, is_recovery, reference)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                source,
                now,
                fp,
                extracted["title"],
                extracted["body"],
                extracted["level"],
                json.dumps(extracted["fields"], ensure_ascii=False),
                payload_json,
                correlation_id or None,
                # Tri-state: absent key -> NULL (nothing stated), bool -> 0/1.
                (int(bool(extracted["is_recovery"])) if "is_recovery" in extracted else None),
                str(extracted.get("reference") or "") or None,
            ),
        )
        return int(cursor.lastrowid or 0)

    async def insert_decision(
        self, event_id: int, outcome: str, skip_code: str | None, channels: list[str], steps: list[dict[str, Any]]
    ) -> None:
        await self._db.execute(
            "INSERT INTO decisions (event_id, outcome, skip_code, channels_json, steps_json) VALUES (?, ?, ?, ?, ?)",
            (
                event_id,
                outcome,
                skip_code,
                json.dumps(channels, ensure_ascii=False),
                json.dumps(steps, ensure_ascii=False),
            ),
        )

    async def settle_decision(
        self,
        event_id: int,
        held_as: str,
        outcome: str,
        skip_code: str | None,
        channels: list[str],
        steps: list[dict[str, Any]],
        fields: dict[str, Any],
    ) -> bool:
        """Rewrite a folded event's decision once — only while it is still held
        as `held_as` — so two sweeps cannot both send it."""
        cursor = await self._db.execute(
            "UPDATE decisions SET outcome = ?, skip_code = ?, channels_json = ?, steps_json = ?"
            " WHERE event_id = ? AND outcome = 'skipped' AND skip_code = ?",
            (
                outcome,
                skip_code,
                json.dumps(channels, ensure_ascii=False),
                json.dumps(steps, ensure_ascii=False),
                event_id,
                held_as,
            ),
        )
        if cursor.rowcount != 1:
            return False
        await self._db.execute(
            "UPDATE events SET fields_json = ? WHERE id = ?", (json.dumps(fields, ensure_ascii=False), event_id)
        )
        return True

    async def press(
        self,
        jti: str,
        kind: str,
        event_id: int | None,
        correlation_id: str,
        actor: str,
        outcome: str,
        now: float,
    ) -> None:
        """One card_actions row, with its outcome known at the write (see Store.record_press)."""
        await self._db.execute(
            "INSERT INTO card_actions (jti, kind, event_id, correlation_id, actor, outcome, pressed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (jti, kind, event_id, correlation_id, actor[:120], outcome[:200], now),
        )

    async def enqueue_deliveries(
        self, event_id: int, channels: list[str], now: float, held: dict[str, float] | None = None
    ) -> None:
        """Every channel this event routed to, in one statement.

        executemany rather than a loop of inserts: the fan-out is the common case
        and each insert was its own commit and its own board announcement, so a
        four-channel event cost four fsyncs and woke every open board four times.

        A channel in `held` is due when its hold ends and not before: the wait
        is the row's own `next_attempt_at`, so the worker that sends everything
        else is what sends a held card, and nothing has to remember to.
        """
        if not channels:
            return
        waits = held or {}
        await self._db.executemany(
            "INSERT INTO deliveries (event_id, channel, next_attempt_at, held_until) VALUES (?, ?, ?, ?)",
            [(event_id, channel, waits.get(channel, now), waits.get(channel)) for channel in channels],
        )


class Store:
    def __init__(self, path: str) -> None:
        # Set by the app to a Live.changed; None everywhere else, so the store
        # works unchanged with nobody watching.
        self.on_change: Callable[[], None] | None = None
        self._path = path
        self._db: aiosqlite.Connection | None = None
        # A SECOND connection, for reads only. One connection has one
        # transaction, so a page asking /status while the pipeline is halfway
        # through recording an event was reading that transaction's uncommitted
        # rows — and if the pipeline then raised, the board had shown a row that
        # never existed. Serialising writers (below) cannot fix that: the reader
        # never took the lock, because taking it would make every board refresh
        # wait behind the delivery worker.
        #
        # Under WAL this is close to free: a reader gets a consistent snapshot of
        # the last commit and never blocks the writer, which is the property
        # _apply_pragmas asked for and nothing was using. Autocommit reads only —
        # a long-lived read transaction here would hold back WAL checkpointing
        # and grow the -wal file, which is the actual version of a worry that is
        # otherwise unfounded.
        self._read_db: aiosqlite.Connection | None = None
        # EVERY writer holds this — see transaction() for why a single-statement
        # write needs it just as much as a grouped one.
        self._write_lock = asyncio.Lock()

    async def open(self) -> None:
        self._db = await aiosqlite.connect(self._path)
        try:
            self._db.row_factory = aiosqlite.Row
            await self._apply_pragmas()
            await self._db.executescript(_SCHEMA)
            await self._migrate()
            await self._db.commit()
            # After the schema, never before: this one runs no DDL and would
            # otherwise race the writer to create the file.
            self._read_db = await aiosqlite.connect(self._path)
            self._read_db.row_factory = aiosqlite.Row
            await self._apply_pragmas(self._read_db)
        except Exception:
            # The connection runs a thread; leaving it open on a failed start
            # hangs the process at exit and turns a clear schema error into a
            # mysterious timeout (it turned one into a killed CI job).
            if self._read_db is not None:
                await self._read_db.close()
                self._read_db = None
            await self._db.close()
            self._db = None
            raise

    async def _apply_pragmas(self, db: aiosqlite.Connection | None = None) -> None:
        """Three settings that decide how this ledger behaves under real load.

        open() ran the schema and nothing else, which means the ledger inherited
        SQLite's defaults — tuned for one program touching a file now and then,
        not for a webhook door with a delivery worker writing underneath it and a
        status page reading over the top. The first real outage is where that
        gets found out, so say it here instead:

        journal_mode=WAL — a commit appends to a log instead of writing a
          rollback journal and fsyncing the database file, and a reader no longer
          has to take turns with the writer. That second half is what matters the
          moment somebody opens the ledger with the sqlite3 CLI to answer a
          question during an incident: under the default journal that read blocks
          the delivery worker. WAL is a persistent property of the file, so this
          also upgrades a ledger written by an older build.
        synchronous=NORMAL — one fsync per WAL checkpoint rather than one per
          commit. What survives is a process crash, which is exactly the promise
          the outbox makes; what is traded away is durability across an OS or
          power loss, which is not what this ledger defends against.
        busy_timeout=5000 — wait for a held lock instead of raising SQLITE_BUSY
          on contact. Without it, a lock contended for milliseconds surfaces as
          "database is locked" — an inbound event refused, or a delivery whose
          bookkeeping was lost, for a wait nobody would have noticed.
        """
        db = db or self._db
        if db is None:  # only ever called from open(), immediately after connect
            raise RuntimeError("store is not open")
        # foreign_keys=ON, because SQLite's default is OFF and has been since
        # the feature shipped: `REFERENCES events (id)` on decisions and
        # deliveries was decoration for as long as nobody said this. The purge
        # compensated by deleting children by hand, which is right and is also
        # the only writer that ever did — anything else that removed an event
        # would have left orphans nothing would notice.
        for pragma in ("journal_mode=WAL", "synchronous=NORMAL", "busy_timeout=5000", "foreign_keys=ON"):
            await db.execute(f"PRAGMA {pragma}")  # nosec B608 — a constant from the tuple above
        cursor = await db.execute("PRAGMA journal_mode")
        row = await cursor.fetchone()
        mode = str(row[0]).lower() if row else "?"
        if mode != "wal":
            # An in-memory or network-mounted file can refuse WAL. Not fatal —
            # the ledger still works — but it must not look like it was applied.
            logger.warning("ledger journal_mode is %s, not wal (a WAL upgrade was requested and refused)", mode)

    async def _migrate(self) -> None:
        """Additive column migrations for ledgers created by older builds.

        CREATE TABLE IF NOT EXISTS never adds a column to a table that already
        exists, so a running relay would keep its old shape and every query
        touching the new column would fail — the production ledger has 173
        events in it and must survive the upgrade.
        """
        db = self._db
        if db is None:  # open() migrates right after connecting; anything else is a bug
            raise RuntimeError("store is not open")
        cursor = await db.execute("PRAGMA table_info(events)")
        columns = {str(row["name"]) for row in await cursor.fetchall()}
        if "correlation_id" not in columns:
            await db.execute("ALTER TABLE events ADD COLUMN correlation_id TEXT")
        if "is_recovery" not in columns:
            await db.execute("ALTER TABLE events ADD COLUMN is_recovery INTEGER")
        # Always, and only after the column is certain to exist.
        await db.execute("CREATE INDEX IF NOT EXISTS ix_events_correlation ON events (correlation_id)")
        cursor = await db.execute("PRAGMA table_info(deliveries)")
        delivery_columns = {str(row["name"]) for row in await cursor.fetchall()}
        if "sent_body" not in delivery_columns:
            await db.execute("ALTER TABLE deliveries ADD COLUMN sent_body TEXT")
        if "platform_message_id" not in delivery_columns:
            # The id the IM platform gave the card we sent. It is the only handle a
            # person's reply in that card's thread carries, so without it a thread
            # is a string of text and the chain it belongs to is unknowable.
            await db.execute("ALTER TABLE deliveries ADD COLUMN platform_message_id TEXT")
            await db.execute(
                "CREATE INDEX IF NOT EXISTS ix_deliveries_platform_message ON deliveries (platform_message_id)"
            )
        if "held_until" not in delivery_columns:
            await db.execute("ALTER TABLE deliveries ADD COLUMN held_until REAL")
            await db.execute("ALTER TABLE deliveries ADD COLUMN held_by TEXT NOT NULL DEFAULT ''")
            await db.execute("ALTER TABLE deliveries ADD COLUMN held_note TEXT NOT NULL DEFAULT ''")
        if "escalated_at" not in columns:
            await db.execute("ALTER TABLE events ADD COLUMN escalated_at REAL")
        if "reference" not in columns:
            # The sending platform's own id for the event (Source.reference).
            await db.execute("ALTER TABLE events ADD COLUMN reference TEXT")
        cursor = await db.execute("PRAGMA table_info(silences)")
        silence_columns = {str(row["name"]) for row in await cursor.fetchall()}
        if "condition" not in silence_columns:
            # A silence used to mean the whole source. The condition is the
            # title as extracted at the door; '' keeps the old, wider meaning.
            await db.execute("ALTER TABLE silences ADD COLUMN condition TEXT NOT NULL DEFAULT ''")

    async def close(self) -> None:
        if self._read_db is not None:
            await self._read_db.close()
            self._read_db = None
        if self._db is not None:
            await self._db.close()
            self._db = None

    @property
    def db(self) -> aiosqlite.Connection:
        if self._db is None:
            raise RuntimeError("Store.open() was not called")
        return self._db

    @property
    def read(self) -> aiosqlite.Connection:
        """The connection a query that changes nothing should be on.

        Reads that are part of a DECISION do not come here — those live on
        Transaction, deliberately, so "is this a duplicate" and "insert it" see
        one snapshot. This is for everything asked from outside: the boards, the
        traces, the worker's queue sweep.
        """
        if self._read_db is None:
            raise RuntimeError("Store.open() was not called")
        return self._read_db

    # ── the atomic unit ───────────────────────────────────────────────────

    @contextlib.asynccontextmanager
    async def _write(self) -> AsyncIterator[None]:
        """One writer's turn: the lock, the commit, and the announcement.

        Every single-statement writer below used to spell those three out, and
        six of them lost the third. The cause was structural rather than
        careless: a method that RETURNS a value writes `return cursor.rowcount`
        inside the lock, and a `return` leaves the block before any line after
        it runs. So `add_silence` announced and `delete_silence` did not, and
        removing a silence left the boards showing one that was gone.

        An `__aexit__` cannot be returned past, which is the whole reason this
        is a context manager and not a helper somebody must remember to call.
        """
        async with self._write_lock:
            before = self.db.total_changes
            try:
                yield
            except BaseException:
                await self.db.rollback()
                raise
            await self.db.commit()
        # An announcement is a claim that the ledger MOVED, so a commit that
        # changed no row makes none. The absence sweep runs every worker tick and
        # clears a source's absence whether or not one was recorded — a DELETE of
        # zero rows, committed, once per expected door per second. Each one woke
        # every open board: two doors, two refetches a second, and a reader's
        # expanded rows collapsing under them. Measured before this line existed:
        # 13 `changed` in six seconds against a data_version that never moved.
        if self.db.total_changes != before:
            self._announce()

    @contextlib.asynccontextmanager
    async def transaction(self) -> AsyncIterator[Transaction]:
        """Several writes that land together, or not at all.

        The header above promises an outbox: "a row is a promise to send". An
        event, its decision and its delivery rows were three separate
        transactions, so a crash in the gaps left a `routed` event with fewer
        deliveries than it had channels — an alert the ledger says was sent to
        four places and was sent to two, which is worse than a visible failure
        because nothing looks wrong.

        THE LOCK IS NOT OPTIONAL, and it is why every single-statement writer in
        this file takes it too. All of them share ONE aiosqlite connection, and a
        connection has one transaction: a `commit()` from another task landing
        between two of the statements below would commit half of this unit and
        call it done. Serialising writers is what makes "one transaction" mean
        anything here. The critical section is a handful of local inserts — no
        network, no user code — so nothing waits long on it.
        """
        async with self._write_lock:
            before = self.db.total_changes
            try:
                yield Transaction(self.db)
            except BaseException:
                # Nothing partial survives. Safe to roll back the whole
                # connection precisely BECAUSE the lock means this transaction is
                # the only uncommitted work on it.
                await self.db.rollback()
                raise
            await self.db.commit()
        # One announcement for the unit, not one per row: the boards want to know
        # the ledger moved, not how many statements it took — and none at all
        # when it did not move (see _write).
        if self.db.total_changes != before:
            self._announce()

    # ── events & decisions ────────────────────────────────────────────────

    async def insert_event(
        self,
        source: str,
        fp: str,
        extracted: dict[str, Any],
        payload_json: str,
        now: float,
        correlation_id: str | None = None,
    ) -> int:
        async with self.transaction() as tx:
            return await tx.insert_event(source, fp, extracted, payload_json, now, correlation_id)

    async def record_event(
        self,
        source: str,
        fp: str,
        extracted: dict[str, Any],
        payload_json: str,
        now: float,
        *,
        outcome: str,
        skip_code: str | None,
        channels: list[str],
        steps: list[dict[str, Any]],
        correlation_id: str | None = None,
        held: dict[str, float] | None = None,
    ) -> int:
        """The event, its one decision, and every delivery row — or nothing.

        The three were separate transactions, so a crash in the gaps left a
        `routed` event the ledger said went to four places with two delivery
        rows and no retry path. Transaction() exists for this unit; this is the
        call site that uses it, for the front door and for card actions alike.
        """
        async with self.transaction() as tx:
            event_id = await tx.insert_event(source, fp, extracted, payload_json, now, correlation_id)
            await tx.insert_decision(event_id, outcome, skip_code, channels, steps)
            await tx.enqueue_deliveries(event_id, channels, now, held)
            return event_id

    def _announce(self) -> None:
        """Say that the ledger moved; the boards decide what to refetch."""
        if self.on_change is not None:
            self.on_change()

    async def recent_duplicate(self, fp: str, window_seconds: int, now: float) -> dict[str, Any] | None:
        return await Transaction(self.db).recent_duplicate(fp, window_seconds, now)

    async def recent_routed(
        self, source: str, key_field: str, key: str, window_seconds: int, now: float
    ) -> dict[str, Any] | None:
        return await Transaction(self.db).recent_routed(source, key_field, key, window_seconds, now)

    async def condition_ledger(
        self, source: str, key_field: str, key: str, skip_code: str, since: float
    ) -> list[dict[str, Any]]:
        return await Transaction(self.db).condition_ledger(source, key_field, key, skip_code, since)

    async def fold_candidates(self, key_field: str, skip_code: str, since: float, until: float) -> list[dict[str, Any]]:
        """Firings held under `skip_code` between `since` and `until` with no
        recovery of their condition after them, oldest first — what a fold
        settle reads. A later firing does not count against one: it says the
        condition is still there."""
        if key_field == "title":
            same = "x.title = e.title"
        elif key_field.replace("_", "").isalnum():
            same = f"json_extract(x.fields_json, '$.{key_field}') = json_extract(e.fields_json, '$.{key_field}')"
        else:
            return []
        cursor = await self.read.execute(
            "SELECT e.*, d.steps_json FROM events e JOIN decisions d ON d.event_id = e.id"
            " WHERE d.outcome = 'skipped' AND d.skip_code = ? AND e.is_recovery IS NOT 1"
            " AND e.received_at >= ? AND e.received_at <= ? AND NOT EXISTS (SELECT 1 FROM events x"
            f" WHERE x.source = e.source AND x.id > e.id AND x.is_recovery = 1 AND {same}) ORDER BY e.id",  # nosec B608
            (skip_code, since, until),
        )
        return [dict(row) for row in await cursor.fetchall()]

    async def settle_folded(
        self,
        event_id: int,
        held_as: str,
        outcome: str,
        skip_code: str | None,
        channels: list[str],
        steps: list[dict[str, Any]],
        fields: dict[str, Any],
        now: float,
    ) -> bool:
        """The decision rewritten and the deliveries queued together, or neither."""
        async with self.transaction() as tx:
            if not await tx.settle_decision(event_id, held_as, outcome, skip_code, channels, steps, fields):
                return False
            await tx.enqueue_deliveries(event_id, channels, now)
            return True

    async def insert_decision(
        self, event_id: int, outcome: str, skip_code: str | None, channels: list[str], steps: list[dict[str, Any]]
    ) -> None:
        async with self.transaction() as tx:
            await tx.insert_decision(event_id, outcome, skip_code, channels, steps)

    # ── deliveries ────────────────────────────────────────────────────────

    async def enqueue_delivery(self, event_id: int, channel: str, now: float) -> None:
        async with self.transaction() as tx:
            await tx.enqueue_deliveries(event_id, [channel], now)

    async def due_deliveries(self, now: float, limit: int = 50) -> list[dict[str, Any]]:
        cursor = await self.read.execute(
            "SELECT d.*, e.source, e.title, e.body, e.level, e.fields_json, e.payload_json, e.received_at,"
            " e.is_recovery, e.reference"
            " FROM deliveries d JOIN events e ON e.id = d.event_id"
            " WHERE d.status = 'queued' AND d.next_attempt_at <= ? ORDER BY d.id LIMIT ?",
            (now, limit),
        )
        return [dict(row) for row in await cursor.fetchall()]

    async def sent_count_since(self, channel: str, since: float) -> int:
        cursor = await self.read.execute(
            "SELECT count(*) AS n FROM deliveries WHERE channel = ? AND sent_at >= ?", (channel, since)
        )
        row = await cursor.fetchone()
        return int(row["n"]) if row else 0

    async def defer_delivery(self, delivery_id: int, until: float) -> None:
        """Rate-limit pushback: not an attempt, not an error — just later."""
        async with self._write():
            await self.db.execute("UPDATE deliveries SET next_attempt_at = ? WHERE id = ?", (until, delivery_id))

    async def mark_sent(
        self, delivery_id: int, now: float, sent_body: str | None = None, platform_message_id: str | None = None
    ) -> None:
        async with self._write():
            await self.db.execute(
                "UPDATE deliveries SET status = 'sent', sent_at = ?, last_error = NULL, sent_body = ?,"
                " platform_message_id = COALESCE(?, platform_message_id) WHERE id = ?",
                (now, sent_body, platform_message_id or None, delivery_id),
            )

    async def delivered_cards(self, since: float, limit: int = 200) -> list[dict[str, Any]]:
        """Cards this pipe sent recently that the platform gave an id for.

        The id is the only handle anything can ask a read question about, so a
        delivery without one is not a card nobody read — it is a card nothing
        can be asked about, and it is left out here rather than counted as
        unseen.
        """
        cursor = await self.read.execute(
            "SELECT d.id, d.channel, d.sent_at, d.platform_message_id, d.event_id, d.sent_body,"
            " e.title, e.source FROM deliveries d JOIN events e ON e.id = d.event_id"
            " WHERE d.status = 'sent' AND d.sent_at >= ?"
            " AND d.platform_message_id IS NOT NULL AND d.platform_message_id != ''"
            " ORDER BY d.sent_at DESC LIMIT ?",
            (since, max(1, limit)),
        )
        return [dict(row) for row in await cursor.fetchall()]

    async def sent_since(self, since: float) -> list[dict[str, Any]]:
        """Every delivery that went out since `since`: which channel, and when."""
        cursor = await self.read.execute(
            "SELECT channel, sent_at FROM deliveries WHERE status = 'sent' AND sent_at >= ?", (since,)
        )
        return [dict(row) for row in await cursor.fetchall()]

    async def event_source(self, event_id: int) -> str:
        cursor = await self.read.execute("SELECT source FROM events WHERE id = ?", (event_id,))
        row = await cursor.fetchone()
        return str(row["source"] or "") if row is not None else ""

    async def event_reference(self, event_id: int) -> str:
        cursor = await self.read.execute("SELECT reference FROM events WHERE id = ?", (event_id,))
        row = await cursor.fetchone()
        return str(row["reference"] or "") if row is not None else ""

    async def event_origin(self, event_id: int) -> dict[str, Any] | None:
        """The front-door event a card's event descends from.

        A card is usually a RETURN: the judge's verdict quotes the alert, and
        the investigator's report quotes the verdict. Silencing "this alert"
        has to land on the alert's own source and title, not on the return
        door's synthetic `judge-notify` row. Walk the same `hr-<id>` /
        `<id>` quote chain `/trace` walks, bounded like it is.
        """
        row = await self._event_row(event_id)
        for _ in range(8):
            if row is None:
                return None
            quoted = str(row.get("correlation_id") or "")
            quoted_id = quoted[3:] if quoted.startswith("hr-") else quoted
            if not quoted_id.isdigit() or int(quoted_id) == int(row["id"]):
                break
            parent = await self._event_row(int(quoted_id))
            if parent is None:
                break
            row = parent
        return row

    async def thread_context(self, platform_message_id: str) -> dict[str, Any] | None:
        """What a reply under a card we sent is about: the chain, and the
        investigation session in it, if any.

        The card's platform id names one delivery; the delivery names the event
        it carried; that event sits somewhere in an operation's chain — it may be
        the verdict card or the report card, a person replies under whichever
        they are looking at. Walk to the chain's origin the way /trace does, then
        find the newest return that carried a session: that is the investigation
        a follow-up continues. `quote` is what the follow-up event must carry as
        its correlation to land in the same chain.
        """
        if not platform_message_id:
            return None
        cursor = await self.read.execute(
            "SELECT event_id, channel FROM deliveries WHERE platform_message_id = ? ORDER BY id DESC LIMIT 1",
            (platform_message_id,),
        )
        row = await cursor.fetchone()
        if row is not None:
            card_event_id, channel = int(row["event_id"]), str(row["channel"])
        else:
            # Not a card we sent — but a topic a person opened has the person's
            # message as its root, and the report we posted INTO that topic
            # carries the root as `fields.thread_root`. Find the newest such
            # report with a session and read the chain from there.
            cursor = await self.read.execute(
                "SELECT id FROM events"
                " WHERE json_extract(fields_json, '$.thread_root') = ?"
                "   AND COALESCE(json_extract(fields_json, '$.session'), '') != ''"
                " ORDER BY id DESC LIMIT 1",
                (platform_message_id,),
            )
            topic_row = await cursor.fetchone()
            if topic_row is None:
                return None
            card_event_id, channel = int(topic_row["id"]), "(topic)"
        # By quote only. A handoff carries the plan's work item into a new
        # conversation: gathered by work id, a reply under the PLAN card would
        # find the work run as the newest session and go to the node holding a
        # write credential, the hop no chat message takes without a press.
        trip = await self.round_trip(card_event_id, by_work=False)
        if trip is None:
            return None
        session = return_source = ""
        for item in sorted(trip["returns"], key=lambda r: float(r.get("received_at") or 0.0), reverse=True):
            candidate = str((item.get("fields") or {}).get("session") or "")
            if candidate:
                # The door the session's report came through names the node that
                # owns it — on a deployment with several investigators, that is
                # what a route needs to hand the follow-up back to the right one.
                session, return_source = candidate, str(item.get("source") or "")
                break
        return {
            "card_event_id": card_event_id,
            "channel": channel,
            "origin_event_id": int(trip["origin"]["id"]),
            "quote": f"hr-{card_event_id}",
            "session": session,
            "return_source": return_source,
            "title": str(trip["origin"].get("title") or ""),
            # The body too: a card's title says what happened, its body says
            # what to. See the `about` field in processors.thread_lookup.
            "body": str(trip["origin"].get("body") or ""),
            "reference": str(trip["origin"].get("reference") or ""),
        }

    async def mark_failed(
        self, delivery_id: int, attempts: int, error: str, next_at: float | None, sent_body: str | None = None
    ) -> None:
        """next_at None = out of attempts → dead letter, visible forever.

        A None sent_body means "this attempt produced no bytes" — the builder
        refused, or the channel vanished from config — and that must not erase
        what an earlier attempt actually posted. COALESCE keeps the last real
        bytes: overwriting them with NULL destroyed the only record of what the
        receiver was sent, on the exact rows an operator opens to find out.
        """
        async with self._write():
            if next_at is None:
                await self.db.execute(
                    "UPDATE deliveries SET status = 'dead', attempts = ?, last_error = ?, "
                    "sent_body = COALESCE(?, sent_body) WHERE id = ?",
                    (attempts, error[:500], sent_body, delivery_id),
                )
            else:
                await self.db.execute(
                    "UPDATE deliveries SET attempts = ?, last_error = ?, next_attempt_at = ?, "
                    "sent_body = COALESCE(?, sent_body) WHERE id = ?",
                    (attempts, error[:500], next_at, sent_body, delivery_id),
                )

    async def retry_delivery(self, delivery_id: int, now: float) -> bool:
        """Operator second chance: a dead delivery back to queued, due now.
        Attempts reset — the operator's judgement outranks the backoff ledger.

        The same press sends a card that is waiting on a hold, or that an agent
        withheld: a person saying "send it" outranks both, and it is the way
        out of `withheld` this ledger has."""
        async with self._write():
            cursor = await self.db.execute(
                "UPDATE deliveries SET status = 'queued', next_attempt_at = ?, held_until = NULL,"
                " attempts = CASE WHEN status = 'dead' THEN 0 ELSE attempts END"
                " WHERE id = ? AND (status IN ('dead', 'withheld') OR (status = 'queued' AND held_until > ?))",
                (now, delivery_id, now),
            )
            return cursor.rowcount > 0

    # ── cards waiting on a hold ───────────────────────────────────────────

    async def held_cards(self, event_id: int, now: float) -> list[dict[str, Any]]:
        """The deliveries of one event still waiting on a hold, with when the event arrived."""
        cursor = await self.read.execute(
            "SELECT d.id, d.channel, d.held_until, d.held_by, e.received_at FROM deliveries d"
            " JOIN events e ON e.id = d.event_id WHERE d.event_id = ? AND d.status = 'queued' AND d.held_until > ?",
            (event_id, now),
        )
        return [dict(row) for row in await cursor.fetchall()]

    async def move_hold(
        self, move: str, *, by: str, now: float, event_id: int | None = None, until: float = 0.0, note: str = ""
    ) -> int:
        """Take, release or withhold cards that are waiting on a hold; how many moved.

        Only a row still waiting moves: a card that has left cannot be called
        back. An agent moves what nobody has taken and what it took itself —
        never another agent's, and never a person's; a person moves any. With
        no event named, `release` lets go of everything `by` holds, which is
        what the cards of a revoked agent need.
        """
        changes: dict[str, tuple[str, list[Any]]] = {
            "take": ("held_until = ?, next_attempt_at = ?, held_by = ?, held_note = ?", [until, until, by, note]),
            "release": ("held_until = NULL, next_attempt_at = ?", [now]),
            "withhold": ("status = 'withheld', held_until = NULL, held_by = ?, held_note = ?", [by, note]),
        }
        change, params = changes[move]
        where = "status = 'queued' AND held_until > ?"
        params.append(now)
        if event_id is not None:
            where += " AND event_id = ?"
            params.append(event_id)
        if event_id is None:
            where += " AND held_by = ?"
            params.append(by)
        elif is_agent(by):
            where += " AND held_by IN ('', ?)"
            params.append(by)
        async with self._write():
            # Both fragments are chosen from the constants above; every value is a parameter.
            cursor = await self.db.execute(f"UPDATE deliveries SET {change} WHERE {where}", params)  # nosec B608
            return max(0, cursor.rowcount)

    async def cold_events(self, *, before: float, levels: tuple[str, ...], limit: int = 50) -> list[dict[str, Any]]:
        """Alerts that were delivered, no PERSON touched, and have gone cold.

        Three conditions, and each one is load-bearing:

          delivered — an event whose deliveries never left is not unacknowledged,
            it is undelivered, and the dead-letter alarm already owns that story.
          untouched — no row in card_actions for it, by a person. That ledger is
            the only evidence this service has that a person was there, which is
            why this question could not be asked before the buttons existed. A
            press by an agent (`actor` under `agent:`, since 2026-11-30) does not
            count: the sweep exists for the alert that lands at 3am and nobody
            wakes for, and an agent ruling on it says nothing about whether a
            person heard. People are escalated to exactly as they were before an
            agent could press.
          not escalated — `escalated_at` is stamped when the second delivery is
            enqueued, so a cold alert escalates once and not once per tick.

        Returns the ORIGINAL front-door events, never the verdict returns that
        quote them: escalating a return would send the same card twice under two
        names. A return carries correlation_id; a front-door event does not.
        """
        clause = ""
        params: list[Any] = [before]
        if levels:
            clause = f" AND lower(e.level) IN ({','.join('?' for _ in levels)})"
            params.extend(level.lower() for level in levels)
        params.append(max(1, min(limit, 200)))
        cursor = await self.read.execute(
            "SELECT e.id, e.source, e.title, e.level, e.received_at FROM events e"
            " WHERE e.received_at <= ?"
            "   AND e.correlation_id IS NULL"
            "   AND e.escalated_at IS NULL"
            "   AND EXISTS (SELECT 1 FROM deliveries d WHERE d.event_id = e.id AND d.status = 'sent')"
            "   AND NOT EXISTS (SELECT 1 FROM card_actions a WHERE (a.event_id = e.id"
            "                     OR a.correlation_id = 'hr-' || e.id) AND a.actor NOT LIKE 'agent:%')"
            f"{clause}"  # nosec B608 — placeholders only; the fragment is built from the tuple's length
            " ORDER BY e.id LIMIT ?",
            tuple(params),
        )
        return [dict(row) for row in await cursor.fetchall()]

    async def mark_escalated(self, event_id: int, now: float) -> bool:
        """Stamp it before the deliveries are enqueued, so a crash mid-enqueue
        cannot turn one cold alert into an escalation every tick forever."""
        async with self._write():
            cursor = await self.db.execute(
                "UPDATE events SET escalated_at = ? WHERE id = ? AND escalated_at IS NULL", (now, event_id)
            )
            return cursor.rowcount > 0

    # ── absence ───────────────────────────────────────────────────────────

    async def last_event_at(self, source: str) -> float | None:
        """When this door last said anything, or None if it never has.

        A door that has never spoken is deliberately not the same as one that
        has gone quiet: a deployment that just came up should not alarm about
        every timer that has not had its first tick yet.
        """
        async with self.read.execute("SELECT MAX(received_at) FROM events WHERE source = ?", (source,)) as cursor:
            row = await cursor.fetchone()
        return float(row[0]) if row and row[0] is not None else None

    async def claim_absence(self, source: str, now: float, last_seen: float | None) -> bool:
        """True for the first tick to notice this door is overdue.

        Claimed before the alarm is raised, like mark_escalated, so a crash
        between the two costs one missed alarm rather than one per tick forever.
        """
        async with self._write():
            cursor = await self.db.execute(
                "INSERT OR IGNORE INTO absences (source, claimed_at, last_seen_at) VALUES (?, ?, ?)",
                (source, now, last_seen),
            )
            return cursor.rowcount > 0

    async def clear_absence(self, source: str) -> None:
        """The door spoke. Forget it was ever quiet, so the NEXT silence alarms."""
        async with self._write():
            await self.db.execute("DELETE FROM absences WHERE source = ?", (source,))

    # ── card actions ──────────────────────────────────────────────────────

    async def spend_action(
        self,
        jti: str,
        *,
        kind: str,
        event_id: int | None,
        correlation_id: str,
        actor: str,
        now: float,
    ) -> bool:
        """Claim a token, or False if it was already spent.

        The UNIQUE constraint on jti is the whole mechanism, and claiming BEFORE
        acting is the whole point: two presses arriving together must not both
        get through to something that spends money or restarts a service. The
        row is written first and annotated with its outcome afterwards.
        """
        async with self._write():
            try:
                await self.db.execute(
                    "INSERT INTO card_actions (jti, kind, event_id, correlation_id, actor, pressed_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (jti, kind, event_id, correlation_id, actor[:120], now),
                )
            except aiosqlite.IntegrityError:
                return False
        return True

    async def record_action_outcome(self, jti: str, outcome: str) -> None:
        """What the press achieved, for the timeline and for a dispute later."""
        async with self._write():
            await self.db.execute("UPDATE card_actions SET outcome = ? WHERE jti = ?", (outcome[:200], jti))

    async def record_press(
        self,
        *,
        kind: str,
        actor: str,
        outcome: str,
        now: float,
        event_id: int | None = None,
        correlation_id: str = "",
        extracted: dict[str, Any],
        payload_json: str = "{}",
    ) -> dict[str, Any]:
        """A press that happened somewhere other than a card, written down whole.

        The card path (`app.card_action`) claims a token and then FORWARDS the
        press as a delivery, so the node that owns the action does it and the
        outbox carries the retry. This is the other half: an operator who acted at
        the node directly — a person at a console, an agent through the operator's
        door (docs/agents.md) — and the pipe is told what was done. Nothing is
        forwarded and nothing is delivered; what is written is the two rows a card
        press leaves behind once it has landed: the `card_actions` row, which is
        what "did anybody touch this" reads, and the hop in the alert's chain,
        which is what the board's person stage reads.

        One transaction for both, for the reason `record_event` is one: a press
        the sweep can see and the board cannot is two readers disagreeing about
        one fact. `jti` is fresh on every call, so nothing here is single-use —
        the node's own state is what refuses a second approve, not this ledger.

        A press about no event this ledger knows (`event_id` None) is still the
        press-ledger row and no hop: a hop that quotes nothing is a row on
        everybody's board that opens onto nothing. Returns the press's `jti` and
        the id of the hop it became, or None.
        """
        jti = uuid.uuid4().hex[:16]
        hop: int | None = None
        async with self.transaction() as tx:
            await tx.press(jti, kind, event_id, correlation_id, actor, outcome, now)
            if event_id is not None:
                hop = await tx.insert_event(
                    _ACTION_SOURCE, f"card-action:{jti}", extracted, payload_json, now, correlation_id or None
                )
                await tx.insert_decision(
                    hop, "routed", None, [], [{"gate": "card-action", "kind": kind, "recorded": True}]
                )
        return {"jti": jti, "event_id": event_id, "hop_id": hop}

    # ── inbound signatures ────────────────────────────────────────────────

    async def acquire_signature(self, token: str, owner: str, window: int, now: float, lease: int) -> str:
        """`acquired`, `busy` (another request holds the lease) or `completed`
        (spent inside the window). One write, so two identical requests cannot
        both acquire; a crashed owner's lease simply expires. Spent rows are
        pruned in `complete_signature`, so the table is the size of the window.
        A replay of a handled request is answered from a read, no write lock.
        """
        cursor = await self.read.execute(
            "SELECT 1 FROM spent_signatures WHERE token = ? AND seen_at >= ? LIMIT 1", (token, now - window)
        )
        if await cursor.fetchone():
            return "completed"
        async with self._write():
            await self.db.execute("DELETE FROM pending_signatures WHERE expires_at <= ?", (now,))
            cursor = await self.db.execute(
                "INSERT OR IGNORE INTO pending_signatures (token, owner, expires_at) "
                "SELECT ?, ?, ? WHERE NOT EXISTS "
                "(SELECT 1 FROM spent_signatures WHERE token = ? AND seen_at >= ?)",
                (token, owner, now + lease, token, now - window),
            )
            if cursor.rowcount:
                return "acquired"
            cursor = await self.db.execute(
                "SELECT 1 FROM spent_signatures WHERE token = ? AND seen_at >= ?", (token, now - window)
            )
            return "completed" if await cursor.fetchone() else "busy"

    async def renew_signature(self, token: str, owner: str, now: float, lease: int) -> bool:
        async with self._write():
            cursor = await self.db.execute(
                "UPDATE pending_signatures SET expires_at = ? WHERE token = ? AND owner = ? AND expires_at > ?",
                (now + lease, token, owner, now),
            )
            return cursor.rowcount == 1

    async def release_signature(self, token: str, owner: str) -> None:
        async with self._write():
            await self.db.execute("DELETE FROM pending_signatures WHERE token = ? AND owner = ?", (token, owner))

    async def complete_signature(self, token: str, owner: str, window: int, now: float) -> bool:
        async with self._write():
            cursor = await self.db.execute(
                "SELECT 1 FROM pending_signatures WHERE token = ? AND owner = ? AND expires_at > ?",
                (token, owner, now),
            )
            if not await cursor.fetchone():
                return False
            await self.db.execute("DELETE FROM spent_signatures WHERE seen_at < ?", (now - window,))
            await self.db.execute("INSERT OR REPLACE INTO spent_signatures(token,seen_at) VALUES (?,?)", (token, now))
            await self.db.execute("DELETE FROM pending_signatures WHERE token = ? AND owner = ?", (token, owner))
            return True

    async def recent_actions(self, limit: int = 50) -> list[dict[str, Any]]:
        cursor = await self.read.execute(
            "SELECT kind, event_id, correlation_id, actor, outcome, pressed_at "
            "FROM card_actions ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, 500)),),
        )
        return [dict(row) for row in await cursor.fetchall()]

    # ── silences ──────────────────────────────────────────────────────────

    async def active_silence(self, source: str, now: float, condition: str = "") -> dict[str, Any] | None:
        """The narrowest live silence covering this event, or none.

        A condition-specific row wins over a source-wide one, so "quiet this
        alert" is not swallowed by an older maintenance window. `condition=""`
        asks only for the source-wide rows, which is what a caller that has no
        title (the admin API's `active_silence` assertions, a synthetic door)
        means.
        """
        cursor = await self.read.execute(
            "SELECT * FROM silences WHERE (source = ? OR source = '*') AND until_ts > ?"
            " AND (condition = '' OR condition = ?)"
            " ORDER BY (condition = '') ASC, id DESC LIMIT 1",
            (source, now, condition),
        )
        row = await cursor.fetchone()
        return dict(row) if row else None

    async def add_silence(self, source: str, until_ts: float, note: str, now: float, condition: str = "") -> int:
        async with self._write():
            cursor = await self.db.execute(
                "INSERT INTO silences (source, condition, until_ts, note, created_at) VALUES (?, ?, ?, ?, ?)",
                (source, condition[:200], until_ts, note, now),
            )
            row_id = int(cursor.lastrowid or 0)
        return row_id

    async def delete_silence(self, silence_id: int) -> bool:
        async with self._write():
            cursor = await self.db.execute("DELETE FROM silences WHERE id = ?", (silence_id,))
            return cursor.rowcount > 0

    async def list_silences(self, now: float) -> list[dict[str, Any]]:
        cursor = await self.read.execute("SELECT * FROM silences WHERE until_ts > ? ORDER BY id DESC", (now,))
        return [dict(row) for row in await cursor.fetchall()]

    # ── proposed changes to the pipe's own config ─────────────────────────

    async def add_config_proposal(
        self, *, by: str, reason: str, at: int, find: str, put: str, base: str, digest: str, now: float
    ) -> int:
        async with self._write():
            cursor = await self.db.execute(
                "INSERT INTO config_proposals (created_at, proposed_by, reason, at, find, put, base, digest)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (now, by[:120], reason[:600], at, find, put, base, digest),
            )
            row_id = int(cursor.lastrowid or 0)
        return row_id

    async def config_proposals(self, *, ident: int | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """Proposals, newest first; the one with that id when one is named."""
        cursor = await self.read.execute(
            "SELECT * FROM config_proposals WHERE (? IS NULL OR id = ?) ORDER BY id DESC LIMIT ?",
            (ident, ident, max(1, min(200, limit))),
        )
        return [dict(row) for row in await cursor.fetchall()]

    async def settle_config_proposal(self, ident: int, *, was: str, now_is: str, by: str, now: float) -> bool:
        """Move a proposal from one state to the next; False when it was not in the first.

        Compare-and-set, because two presses of two cards about one proposal
        arrive as two requests and only one of them may write the file.
        """
        async with self._write():
            cursor = await self.db.execute(
                "UPDATE config_proposals SET status = ?, decided_at = ?, decided_by = ? WHERE id = ? AND status = ?",
                (now_is, now, by[:120], ident, was),
            )
            return cursor.rowcount > 0

    async def resolve_ref(self, ref: str) -> int | None:
        """The event a person means, from any handle the journey left behind.

        Every handle here is one the pipe minted or copied, so each is
        answerable from its own ledger without reading a byte of content: an
        event id; the `hr-<id>` stamped on egress; a session key or a work id
        a return door extracted into `fields.session` / `fields.session_key` /
        `fields.work_id`; the platform id of a card the pipe sent, or the root
        of a topic a person opened (the same two handles thread_context reads);
        and, last, the event id the investigator embeds in its own
        `probe:<door>:<id>` key — so a run whose report never came home still
        finds its alert. Newest first where a handle could name several rows,
        because the freshest is the one a person is looking at.

        None means "nothing in this ledger answers to that", which the caller
        turns into a 404 rather than into the newest event.
        """
        text = str(ref or "").strip()[:200]
        if not text:
            return None
        if text.isdigit():
            return int(text)
        if text.startswith("hr-") and text[3:].isdigit():
            return int(text[3:])
        cursor = await self.read.execute(
            "SELECT id FROM events WHERE json_extract(fields_json, '$.session') = ?"
            " OR json_extract(fields_json, '$.session_key') = ? OR json_extract(fields_json, '$.work_id') = ?"
            " ORDER BY id DESC LIMIT 1",
            (text, text, text),
        )
        row = await cursor.fetchone()
        if row is not None:
            return int(row["id"])
        cursor = await self.read.execute(
            "SELECT event_id AS id FROM deliveries WHERE platform_message_id = ?"
            " UNION ALL SELECT id FROM events WHERE json_extract(fields_json, '$.thread_root') = ?"
            " ORDER BY id DESC LIMIT 1",
            (text, text),
        )
        row = await cursor.fetchone()
        if row is not None:
            return int(row["id"])
        tail = text.rsplit(":", 1)[-1]
        return int(tail) if text.count(":") >= 2 and tail.isdigit() else None

    async def round_trip(self, event_id: int, *, by_work: bool = True) -> dict[str, Any] | None:
        """Assemble one alert's whole journey: the original, where it fanned
        out to, what each brain sent back, what a person pressed, and what the
        condition did afterwards.

        This is the view that makes several processing systems COMPARABLE — the
        same payload went to each of them, so the differences in what came back
        are differences in their judgement, not in their input.

        `by_work` also gathers the hops that quoted nothing but carry this
        chain's own handle as their work item (timeline.minted_work_id): a plan
        handed off, and the work run it started.
        """
        origin = await self._event_row(event_id)
        if origin is None:
            return None
        # Returns quote the id we stamped on egress. If this event is itself a
        # return, gather around its origin instead so the view is the same from
        # either end.
        anchor_id = event_id
        # Two brains, two spellings of the same id — see timeline._chain_key.
        # hookjudge echoes the `hr-<n>` the pipe stamped on egress; hookprobe
        # never sees that and returns the bare `<n>` it was handed. And the
        # trail can be more than one hop long: on the alert deployment the
        # investigator is fed by the judge's return, so its report quotes the
        # judge-notify event, which quotes the alert. Walk up until an event
        # that quoted nothing — that is the operation's origin from either end.
        for _ in range(8):
            quoted = str(origin.get("correlation_id") or "")
            if not quoted and by_work:
                quoted = minted_work_id(origin.get("fields"))
            quoted_id = quoted[3:] if quoted.startswith("hr-") else quoted
            if not quoted_id.isdigit() or int(quoted_id) == anchor_id:
                break
            anchor = await self._event_row(int(quoted_id))
            if anchor is None:
                break
            origin, anchor_id = anchor, int(quoted_id)

        # Returns, transitively: what quoted the origin, then what quoted THOSE.
        # A verdict that is itself investigated has a return of its own, and a
        # view that stopped one level down showed the alert's judge and never
        # its investigation.
        group_ids: list[int] = [anchor_id]
        frontier = [anchor_id]
        for _ in range(5):
            if not frontier:
                break
            marks = ", ".join("?" for _ in frontier)
            sql = f"SELECT id FROM events WHERE correlation_id IN ({marks}, {marks})"  # nosec B608 — placeholders only
            params: list[Any] = [f"hr-{i}" for i in frontier] + [str(i) for i in frontier]
            if by_work:
                # Always later than the event it names, which minted the handle
                # on egress; the bound keeps the scan to that tail of the ledger.
                sql += " OR (id > ? AND correlation_id IS NULL"
                sql += f" AND json_extract(fields_json, '$.work_id') IN ({marks}))"  # nosec B608
                params += [min(frontier)] + [f"hr-{i}" for i in frontier]
            cursor = await self.read.execute(sql + " ORDER BY id", params)
            found = [int(row["id"]) for row in await cursor.fetchall() if int(row["id"]) not in group_ids]
            group_ids.extend(found)
            frontier = found
        returns = [await self._event_row(i) for i in group_ids[1:]]
        for item in returns:
            if item is not None:
                item["latency_seconds"] = round(float(item["received_at"]) - float(origin["received_at"]), 3)
        # And what a PERSON did about it, anywhere in the group. The machine
        # half of this timeline was always here; a morning review opens with
        # the other half. What an AGENT did is the other list: the same rows of
        # the same ledger, apart because `human_actions` is a contract every
        # reader of it has relied on to mean people — the worth figures, the
        # morning card, the audit record.
        marks = ", ".join("?" for _ in group_ids)
        cursor = await self.read.execute(
            "SELECT kind, actor, outcome, pressed_at FROM card_actions "
            f"WHERE correlation_id IN ({marks}, {marks}) OR event_id IN ({marks}) ORDER BY pressed_at",  # nosec B608
            [f"hr-{i}" for i in group_ids] + [str(i) for i in group_ids] + group_ids,
        )
        presses = [dict(row) for row in await cursor.fetchall()]
        for act in presses:
            act["latency_seconds"] = round(float(act["pressed_at"]) - float(origin["received_at"]), 3)
        human = [act for act in presses if not is_agent(act.get("actor"))]
        operated = [act for act in presses if is_agent(act.get("actor"))]
        # And what the condition did AFTERWARDS, which is what every verdict on
        # a fix is measured against: a recovery the source stated (the
        # investigator's "held", the judge's pair) and a re-fire of the same
        # source and title (its "did not hold"). Keyed the way the fold stage
        # keys a repeat, bounded to a day and a dozen rows, because a tick that
        # repeats its title every twenty minutes would otherwise list its whole
        # future here. Identifiers and outcomes only — the pipe still reads no
        # content to say "it fired again".
        recoveries: list[dict[str, Any]] = []
        refires: list[dict[str, Any]] = []
        since = float(origin["received_at"])
        cursor = await self.read.execute(
            "SELECT e.id, e.received_at, e.level, e.is_recovery, d.outcome, d.skip_code, d.channels_json"
            " FROM events e LEFT JOIN decisions d ON d.event_id = e.id"
            " WHERE e.source = ? AND e.title = ? AND e.id != ? AND e.received_at > ? AND e.received_at <= ?"
            " ORDER BY e.received_at LIMIT 12",
            (origin["source"], origin["title"], anchor_id, since, since + 86400),
        )
        for row in await cursor.fetchall():
            later = {
                "id": int(row["id"]),
                "received_at": row["received_at"],
                "level": row["level"],
                "outcome": row["outcome"],
                "skip_code": row["skip_code"],
                "channels": json.loads(row["channels_json"] or "[]"),
                "latency_seconds": round(float(row["received_at"]) - since, 3),
            }
            (recoveries if row["is_recovery"] else refires).append(later)
        return {
            "origin": origin,
            "returns": [r for r in returns if r is not None],
            "human_actions": human,
            # What agents pressed, oldest first. Beside `human_actions`, never in it.
            "agent_actions": operated,
            "recoveries": recoveries,
            "refires": refires,
        }

    async def audit_record(self, event_id: int) -> dict[str, Any] | None:
        """One operation as a record somebody can be held to: every hop, every
        delivery, every return with its cost, every human press — with the
        bytes replaced by their digests and sizes.

        /trace is the forensic view and carries the payloads; this is the
        accountability view and deliberately does not. An auditor needs to know
        that the body which left the socket is the body on file (the digest
        says so, and /trace holds the bytes), not to read alert payloads in a
        compliance document. Built on the same transitive group as /trace, so
        it is the same operation from either end.
        """
        trip = await self.round_trip(event_id)
        if trip is None:
            return None
        origin = trip["origin"]

        def digest(text: Any) -> dict[str, Any] | None:
            if text is None:
                return None
            raw = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False, sort_keys=True)
            data = raw.encode("utf-8")
            return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}

        def hop(ev: dict[str, Any]) -> dict[str, Any]:
            return {
                "id": ev["id"],
                "source": ev["source"],
                "received_at": ev["received_at"],
                "title": ev.get("title"),
                "level": ev.get("level"),
                "outcome": ev.get("outcome"),
                "skip_code": ev.get("skip_code"),
                "quotes": ev.get("correlation_id") or None,
                "payload": digest(ev.get("payload")),
                "decision": ev.get("steps") or [],
                "fields": {
                    k: v
                    for k, v in (ev.get("fields") or {}).items()
                    if k
                    in (
                        "brain",
                        "cost_usd",
                        "status",
                        "session_key",
                        "verdict",
                        "importance",
                        "wake_someone",
                        "burst_id",
                        "kind",
                    )
                },
                "deliveries": [
                    {
                        "channel": d["channel"],
                        "status": d["status"],
                        "attempts": d["attempts"],
                        "sent_at": d.get("sent_at"),
                        "sent": digest(d.get("sent_body")),
                    }
                    for d in ev.get("deliveries") or []
                ],
                "latency_seconds": ev.get("latency_seconds", 0.0),
            }

        hops = [hop(origin)] + [hop(r) for r in trip["returns"]]
        cost = 0.0
        for h in hops:
            with contextlib.suppress(TypeError, ValueError):
                cost += float(h["fields"].get("cost_usd") or 0)
        pressed_at = [float(a["pressed_at"]) for a in trip["human_actions"] + trip["agent_actions"]]
        last_at = max([float(h["received_at"]) for h in hops] + pressed_at)
        return {
            "operation": origin["id"],
            "generated_at": round(time.time(), 3),
            "hops": hops,
            "human_actions": trip["human_actions"],
            # Kept apart for the reason `round_trip` splits them: an auditor
            # asking "which person" and one asking "which agent" are asking two
            # questions of one press ledger.
            "agent_actions": trip["agent_actions"],
            "totals": {
                "hops": len(hops),
                "cost_usd": round(cost, 6),
                "human_actions": len(trip["human_actions"]),
                "agent_actions": len(trip["agent_actions"]),
                "span_seconds": round(last_at - float(origin["received_at"]), 3),
            },
        }

    async def _event_row(self, event_id: int) -> dict[str, Any] | None:
        cursor = await self.read.execute(
            "SELECT e.id, e.source, e.received_at, e.title, e.body, e.level, e.fields_json, e.correlation_id,"
            " e.reference, e.is_recovery,"
            "       e.payload_json, d.outcome, d.skip_code, d.channels_json, d.steps_json"
            " FROM events e LEFT JOIN decisions d ON d.event_id = e.id WHERE e.id = ?",
            (event_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        event = dict(row)
        event["fields"] = json.loads(event.pop("fields_json") or "{}")
        event["channels"] = json.loads(event.pop("channels_json") or "[]")
        event["steps"] = json.loads(event.pop("steps_json") or "[]")
        # Both halves of the forensic record: the payload exactly as received…
        event["payload"] = json.loads(event.pop("payload_json") or "null")
        cursor = await self.read.execute(
            # …and per delivery, the exact body that left the socket.
            "SELECT id, channel, status, attempts, last_error, sent_at, sent_body, platform_message_id,"
            " held_until, held_by, held_note FROM deliveries WHERE event_id = ? ORDER BY id",
            (event_id,),
        )
        event["deliveries"] = [dict(r) for r in await cursor.fetchall()]
        return event

    # ── retention ─────────────────────────────────────────────────────────

    async def purge_older_than(self, cutoff: float, now: float) -> dict[str, int]:
        """Retention: this ledger must not grow forever once ALL traffic rides
        through it. An event is purgeable when it is older than the cutoff AND
        none of its deliveries is still queued — a promise in flight is never
        deleted out from under the worker. Expired silences go with them, the
        card presses of events that are gone, and config proposals that old."""
        # A batch at a time, each taking the write lock for itself and giving it
        # back. The old shape selected every purgeable id, then deleted in
        # chunks WITHOUT releasing — so chunking bought nothing but SQLite's
        # variable limit, and the first sweep of a long retention held the lock
        # against every inbound event for the whole of it.
        #
        # Re-selecting per batch is not just tidiness: with the lock released
        # between them, an operator can retry a dead delivery on an old event,
        # and a list taken up front would delete an event with a promise queued
        # against it. The guard has to be re-evaluated, so it may as well be the
        # thing that drives the loop.
        events = 0
        while True:
            async with self._write():
                cursor = await self.db.execute(
                    "SELECT id FROM events e WHERE e.received_at < ?"
                    " AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.event_id = e.id AND d.status = 'queued')"
                    " LIMIT 500",
                    (cutoff,),
                )
                batch = [int(row["id"]) for row in await cursor.fetchall()]
                if batch:
                    marks = ",".join("?" for _ in batch)
                    # `marks` is only "?" placeholders; the values are parametrized.
                    # Children first: the foreign keys are enforced now, so a parent
                    # deleted ahead of its rows is a constraint failure, not a leak.
                    await self.db.execute(f"DELETE FROM deliveries WHERE event_id IN ({marks})", batch)  # nosec B608
                    await self.db.execute(f"DELETE FROM decisions WHERE event_id IN ({marks})", batch)  # nosec B608
                    await self.db.execute(f"DELETE FROM events WHERE id IN ({marks})", batch)  # nosec B608
                    events += len(batch)
            if not batch:
                break
        async with self._write():
            cursor = await self.db.execute("DELETE FROM silences WHERE until_ts < ?", (now,))
            silences = cursor.rowcount
            # card_actions has no foreign key, so the batches above left every
            # press of a purged event in place, and nothing else deletes one:
            # the one table this sweep never reached (found 2026-11-09 by asking
            # which it did). A press stays while its event does — an event kept
            # for a queued promise keeps its presses — and while it is young.
            cursor = await self.db.execute(
                "DELETE FROM card_actions WHERE pressed_at < ?"
                " AND NOT EXISTS (SELECT 1 FROM events e WHERE e.id = card_actions.event_id)",
                (cutoff,),
            )
            presses = cursor.rowcount
            # And a proposed change to the config, with the pieces of the file
            # it holds: its buttons expired within a day of its card, so past
            # the retention nothing can act on it and it is only a copy.
            cursor = await self.db.execute("DELETE FROM config_proposals WHERE created_at < ?", (cutoff,))
            proposals = cursor.rowcount
        return {
            "events": events,
            "silences": max(0, silences),
            "presses": max(0, presses),
            "proposals": max(0, proposals),
        }

    # ── status view ───────────────────────────────────────────────────────

    async def queue_counts(self) -> dict[str, int]:
        cursor = await self.read.execute("SELECT status, count(*) AS n FROM deliveries GROUP BY status")
        counts = {row["status"]: int(row["n"]) for row in await cursor.fetchall()}
        return {name: counts.get(name, 0) for name in ("queued", "sent", "dead", "withheld")}

    async def recent_events(
        self,
        limit: int = 50,
        *,
        source: str | None = None,
        outcome: str | None = None,
        skip_code: str | None = None,
        query: str | None = None,
        before_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Latest events, newest first, with optional filters.

        Once a whole estate rides through one relay, "did alert X arrive?" is
        the question the ledger exists to answer — a fixed window of 50 cannot.
        Filters compose (AND) and paginate with before_id.
        """
        clauses: list[str] = []
        params: list[Any] = []
        if source:
            clauses.append("e.source = ?")
            params.append(source)
        if outcome:
            clauses.append("d.outcome = ?")
            params.append(outcome)
        if skip_code:
            clauses.append("d.skip_code = ?")
            params.append(skip_code)
        if query:
            # The operator's text is a SUBSTRING, not a pattern. Unescaped, a
            # search for "50%" is `LIKE '%50%%'` — which matches every row and
            # scans the whole table to prove it, so the one query guaranteed to
            # look broken is the one that reads like a filter and returns
            # everything. `_` is the quieter half: it matches any character.
            needle = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            clauses.append("(e.title LIKE ? ESCAPE '\\' OR e.body LIKE ? ESCAPE '\\')")
            params += [f"%{needle}%", f"%{needle}%"]
        if before_id:
            clauses.append("e.id < ?")
            params.append(int(before_id))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(max(1, min(500, int(limit))))
        # `where` is built from constant clause fragments; values are parametrized.
        # `fields` and `correlation_id` are here because both readers of this
        # query were silently blind without them, and blind looked healthy:
        # /timeline (groups by correlation, sums `fields.cost_usd`) reported a
        # live deployment as 39 chains across 39 hops at $0.00, all unpriced;
        # the watch checker of the day (finds a signal's subject in
        # `fields.origin`) read every round as "posted 0 signals" and passed.
        # Both are what a quiet week looks like. The checker's own fixture
        # carries fields, written from what the code needs rather than from what
        # this returns — how a golden sample comes to pin the wrong thing.
        #
        # `body` and `payload_json` stay out: the forensic record belongs to
        # /trace/{id}, one event at a time. These two are small per-event
        # metadata that /trace already serves behind this same read token.
        cursor = await self.read.execute(
            "SELECT e.id, e.source, e.received_at, e.title, e.level, e.is_recovery,"  # nosec B608
            "       e.fields_json, e.correlation_id,"
            "       d.outcome, d.skip_code, d.channels_json, d.steps_json"
            " FROM events e LEFT JOIN decisions d ON d.event_id = e.id"
            f"{where}"
            " ORDER BY e.id DESC LIMIT ?",
            tuple(params),
        )
        events = [dict(row) for row in await cursor.fetchall()]
        for event in events:
            # Parsed, not raw: the status page (and any client) gets the
            # decision trace as data, because WHY is the product.
            event["fields"] = json.loads(event.pop("fields_json") or "{}")
            event["channels"] = json.loads(event.pop("channels_json") or "[]")
            event["steps"] = json.loads(event.pop("steps_json") or "[]")
            cursor = await self.read.execute(
                "SELECT id, channel, status, attempts, last_error, platform_message_id, sent_at, sent_body,"
                " held_until, held_by, held_note FROM deliveries WHERE event_id = ? ORDER BY id",
                (event["id"],),
            )
            # The labels a card asked with, never its body: the board reads "did
            # somebody answer what this card asked", and the bytes stay on /trace.
            # `sent_at` is when it went out, which is when a person could first
            # have seen it — the board's per-channel "last delivered" reads it.
            #
            # Only a card that ARRIVED asked anybody. Every attempt keeps the
            # body it tried (mark_failed writes it too, for the dispute), so a
            # card that died with the downstream still carried its buttons here
            # — and the board and the morning card both listed it as waiting on
            # a person who never received it.
            event["deliveries"] = [
                {
                    **dict(row),
                    "sent_body": None,
                    "asked": button_labels(row["sent_body"]) if row["status"] == "sent" else [],
                }
                for row in await cursor.fetchall()
            ]
        return events


def now_ts() -> float:
    return time.time()
