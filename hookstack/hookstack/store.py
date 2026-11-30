"""The door's own ledger: who may act, what was done, what was handed over.

Four small things and one rule. The agents and their grants are the LEASH —
written only by a person holding the admin key, and every write to them is a
line in `leash` besides, so "who gave this agent the right to approve" is a
question the ledger answers. `actions` is the record of every write operation
that came through the door, by agents and by people alike: what was tried, at
which rung, and how the service answered. `claims` is coordination between
agents and expires on its own. `hand_overs` is what an agent gave back.

The rule: nothing here is a second copy of a service's state. A press an agent
made is recorded where presses live — the pipe's ledger, by its own door — and
this ledger says only what the door did about it. When the two disagree the
service is right, because the service is the thing that acted.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

import aiosqlite

from hookstack.catalogue import GRANTS, MODES, ROLES

# A name is never reused — live or revoked — for the reason `reissue` gives.
_NAME_TAKEN = "that name already belongs to an agent, live or revoked: names are not reused"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    token_hash TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL,
    shadow INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL DEFAULT '',
    revoked_at REAL,
    last_used_at REAL
);
CREATE TABLE IF NOT EXISTS grants (
    agent_id INTEGER NOT NULL REFERENCES agents(id),
    grant TEXT NOT NULL,
    mode TEXT NOT NULL,
    by TEXT NOT NULL DEFAULT '',
    at REAL NOT NULL,
    PRIMARY KEY (agent_id, grant)
);
CREATE TABLE IF NOT EXISTS leash (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    by TEXT NOT NULL,
    agent TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    actor TEXT NOT NULL,
    kind TEXT NOT NULL,
    grant TEXT NOT NULL DEFAULT '',
    operation TEXT NOT NULL,
    target TEXT NOT NULL,
    mode TEXT NOT NULL,
    outcome TEXT NOT NULL,
    reason TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS actions_actor ON actions(actor, at);
CREATE TABLE IF NOT EXISTS claims (
    key TEXT PRIMARY KEY,
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    until REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS hand_overs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    actor TEXT NOT NULL,
    key TEXT NOT NULL,
    reason TEXT NOT NULL,
    event_id INTEGER,
    outcome TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS hand_overs_key ON hand_overs(key, at);
"""


def _decode(row: sqlite3.Row | None) -> dict[str, Any] | None:
    """A row as a dict, with the one JSON column parsed."""
    if row is None:
        return None
    out: dict[str, Any] = dict(row)
    if isinstance(out.get("detail"), str):
        try:
            out["detail"] = json.loads(out["detail"])
        except ValueError:
            out["detail"] = {}
    return out


class Store:
    """Every query the door makes, in one place. One writer, one file."""

    def __init__(self, path: str) -> None:
        self._path = Path(path)
        self.db: aiosqlite.Connection | None = None
        # aiosqlite serializes single statements; this holds the few that must
        # read and then write as one step (a claim, a grant, a revocation).
        self._lock = asyncio.Lock()

    async def open(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self.db = await aiosqlite.connect(str(self._path))
        self.db.row_factory = aiosqlite.Row
        await self.db.executescript(_SCHEMA)
        await self.db.commit()

    async def close(self) -> None:
        if self.db is not None:
            await self.db.close()
            self.db = None

    def _live(self) -> aiosqlite.Connection:
        if self.db is None:
            raise RuntimeError("the store is not open")
        return self.db

    async def _all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        cursor = await self._live().execute(sql, params)
        return [row for row in (_decode(item) for item in await cursor.fetchall()) if row is not None]

    async def _one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        cursor = await self._live().execute(sql, params)
        return _decode(await cursor.fetchone())

    # ── the leash ─────────────────────────────────────────────────────────

    async def make_agent(
        self, *, name: str, token_hash: str, role: str, shadow: bool, by: str, at: float
    ) -> dict[str, Any]:
        """An agent and its first line in the leash, or ValueError on a name taken."""
        if role not in ROLES:
            raise ValueError(f"role must be one of {', '.join(ROLES)}")
        async with self._lock:
            db = self._live()
            try:
                cursor = await db.execute(
                    "INSERT INTO agents (name, token_hash, role, shadow, created_at, created_by)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (name, token_hash, role, int(shadow), at, by),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError(_NAME_TAKEN) from exc
            await self._leash(db, by, name, "make", {"role": role, "shadow": shadow}, at)
            await db.commit()
            made = await self._one("SELECT * FROM agents WHERE id = ?", (int(cursor.lastrowid or 0),))
        if made is None:  # pragma: no cover — the row was inserted three lines above
            raise RuntimeError(f"agent {name!r} is not there after it was made")
        return made

    async def agent_by_token(self, token_hash: str) -> dict[str, Any] | None:
        """The agent a token belongs to. A revoked one answers to nobody."""
        return await self._one("SELECT * FROM agents WHERE token_hash = ? AND revoked_at IS NULL", (token_hash,))

    async def agent_by_name(self, name: str) -> dict[str, Any] | None:
        return await self._one("SELECT * FROM agents WHERE name = ?", (name,))

    async def agents(self) -> list[dict[str, Any]]:
        return await self._all("SELECT * FROM agents ORDER BY id")

    async def revoke_agent(self, name: str, *, by: str, at: float) -> dict[str, Any] | None:
        """Revoke; None when there is no live agent of that name to revoke."""
        async with self._lock:
            db = self._live()
            cursor = await db.execute(
                "UPDATE agents SET revoked_at = ? WHERE name = ? AND revoked_at IS NULL", (at, name)
            )
            if not cursor.rowcount:
                return None
            await self._leash(db, by, name, "revoke", {}, at)
            await db.commit()
        return await self.agent_by_name(name)

    async def reissue(self, name: str, *, token_hash: str, by: str, at: float) -> dict[str, Any] | None:
        """A new token for the SAME agent: its identity, its grants and its record
        stay. For a token that was lost — the alternative, revoking and remaking,
        would need a second agent under one name, and every ledger reads an act
        by that name. None when there is no live agent of that name."""
        async with self._lock:
            db = self._live()
            cursor = await db.execute(
                "UPDATE agents SET token_hash = ? WHERE name = ? AND revoked_at IS NULL", (token_hash, name)
            )
            if not cursor.rowcount:
                return None
            await self._leash(db, by, name, "reissue", {}, at)
            await db.commit()
        return await self.agent_by_name(name)

    async def touch(self, agent_id: int, at: float) -> None:
        await self._live().execute("UPDATE agents SET last_used_at = ? WHERE id = ?", (at, agent_id))
        await self._live().commit()

    async def set_grant(self, name: str, grant: str, mode: str, *, by: str, at: float) -> dict[str, Any] | None:
        """Put one grant at one rung. At the role's own rung the row is dropped,
        so the ladder reads as the role plus exactly its exceptions. None when
        there is no live agent of that name."""
        if grant not in GRANTS or mode not in MODES:
            raise ValueError(f"grant must be one of {', '.join(GRANTS)} at {', '.join(MODES)}")
        async with self._lock:
            db = self._live()
            agent = await self._one("SELECT * FROM agents WHERE name = ?", (name,))
            if agent is None or agent.get("revoked_at") is not None:
                return None
            agent_id = int(agent["id"])
            default = ("shadow" if agent["shadow"] else "enforce") if grant in ROLES[str(agent["role"])] else "off"
            if mode == default:
                await db.execute("DELETE FROM grants WHERE agent_id = ? AND grant = ?", (agent_id, grant))
            else:
                await db.execute(
                    "INSERT INTO grants (agent_id, grant, mode, by, at) VALUES (?, ?, ?, ?, ?)"
                    " ON CONFLICT (agent_id, grant) DO UPDATE SET mode = excluded.mode, by = excluded.by,"
                    " at = excluded.at",
                    (agent_id, grant, mode, by, at),
                )
            await self._leash(db, by, name, "grant", {"grant": grant, "mode": mode}, at)
            await db.commit()
        return await self.agent_by_name(name)

    async def grants_of(self, agent_id: int) -> dict[str, str]:
        rows = await self._all("SELECT grant, mode FROM grants WHERE agent_id = ?", (agent_id,))
        return {str(row["grant"]): str(row["mode"]) for row in rows}

    async def leash(self, agent: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        """The person's hand, newest first: every agent made, revoked, re-rung."""
        if agent is None:
            return await self._all("SELECT * FROM leash ORDER BY id DESC LIMIT ?", (max(1, limit),))
        return await self._all("SELECT * FROM leash WHERE agent = ? ORDER BY id DESC LIMIT ?", (agent, max(1, limit)))

    async def _leash(
        self, db: aiosqlite.Connection, by: str, agent: str, action: str, detail: dict[str, Any], at: float
    ) -> None:
        await db.execute(
            "INSERT INTO leash (at, by, agent, action, detail) VALUES (?, ?, ?, ?, ?)",
            (at, by, agent, action, json.dumps(detail, ensure_ascii=False)),
        )

    # ── the record ────────────────────────────────────────────────────────

    async def record(
        self,
        *,
        actor: str,
        kind: str,
        grant: str,
        operation: str,
        target: str,
        mode: str,
        outcome: str,
        reason: str,
        detail: dict[str, Any] | None = None,
        at: float | None = None,
    ) -> int:
        """One line in the record of what came through the door."""
        async with self._lock:
            db = self._live()
            cursor = await db.execute(
                "INSERT INTO actions (at, actor, kind, grant, operation, target, mode, outcome, reason, detail)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    time.time() if at is None else at,
                    actor,
                    kind,
                    grant,
                    operation,
                    target[:300],
                    mode,
                    outcome,
                    reason[:600],
                    json.dumps(detail or {}, ensure_ascii=False, default=str)[:4000],
                ),
            )
            await db.commit()
            return int(cursor.lastrowid or 0)

    async def actions(
        self, actor: str | None = None, *, limit: int = 100, since: float | None = None
    ) -> list[dict[str, Any]]:
        """The record, newest first; one actor's when one is named."""
        clauses: list[str] = []
        params: list[Any] = []
        if actor is not None:
            clauses.append("actor = ?")
            params.append(actor)
        if since is not None:
            clauses.append("at >= ?")
            params.append(since)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""  # constants only, values bound
        params.append(max(1, min(1000, limit)))
        query = f"SELECT * FROM actions{where} ORDER BY id DESC LIMIT ?"  # nosec B608 — the WHERE is constants
        return await self._all(query, tuple(params))

    async def counted(self, actor: str, since: float) -> int:
        """How many write operations this actor has attempted since `since`."""
        row = await self._one(
            "SELECT count(*) AS n FROM actions WHERE actor = ? AND kind = ? AND grant != '' AND at >= ?",
            (actor, "agent", since),
        )
        return int((row or {}).get("n") or 0)

    # ── coordination and hand-overs ───────────────────────────────────────

    async def take(self, key: str, actor: str, *, at: float, until: float) -> dict[str, Any] | None:
        """Take an item. None when it is now this actor's; else who holds it and
        until when — the moment it becomes free again."""
        async with self._lock:
            db = self._live()
            held = await self._one("SELECT actor, until FROM claims WHERE key = ?", (key,))
            if held is not None and str(held["actor"]) != actor and float(held["until"]) > at:
                return {"by": str(held["actor"]), "until": float(held["until"])}
            await db.execute(
                "INSERT INTO claims (key, actor, at, until) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (key) DO UPDATE SET actor = excluded.actor, at = excluded.at, until = excluded.until",
                (key, actor, at, until),
            )
            await db.commit()
        return None

    async def release(self, key: str, actor: str) -> bool:
        """Let an item go. False when this actor did not hold it."""
        async with self._lock:
            db = self._live()
            cursor = await db.execute("DELETE FROM claims WHERE key = ? AND actor = ?", (key, actor))
            await db.commit()
        return bool(cursor.rowcount)

    async def claims(self, now: float) -> dict[str, dict[str, Any]]:
        """Live claims by item key. An expired claim is not a claim."""
        rows = await self._all("SELECT * FROM claims WHERE until > ?", (now,))
        return {str(row["key"]): row for row in rows}

    async def hand_over(
        self, *, actor: str, key: str, reason: str, event_id: int | None, outcome: str, at: float
    ) -> int:
        """Write down that an item was given to people, and unclaim it."""
        async with self._lock:
            db = self._live()
            cursor = await db.execute(
                "INSERT INTO hand_overs (at, actor, key, reason, event_id, outcome) VALUES (?, ?, ?, ?, ?, ?)",
                (at, actor, key, reason[:600], event_id, outcome),
            )
            await db.execute("DELETE FROM claims WHERE key = ?", (key,))
            await db.commit()
        return int(cursor.lastrowid or 0)

    async def hand_overs(self, since: float) -> dict[str, list[dict[str, Any]]]:
        """What was handed over since `since`, by item key, oldest first."""
        rows = await self._all("SELECT * FROM hand_overs WHERE at >= ? ORDER BY at", (since,))
        out: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            out.setdefault(str(row["key"]), []).append(row)
        return out

    async def prune(self, before: float, now: float) -> int:
        """Drop the record older than `before` and every expired claim."""
        async with self._lock:
            db = self._live()
            cursor = await db.execute("DELETE FROM actions WHERE at < ?", (before,))
            gone = int(cursor.rowcount or 0)
            await db.execute("DELETE FROM hand_overs WHERE at < ?", (before,))
            await db.execute("DELETE FROM claims WHERE until <= ?", (now,))
            await db.commit()
        return gone
