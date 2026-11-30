"""Who is at the door: an agent with a token of its own, or a person with a key.

Three credentials reach this door and they are not interchangeable.

An AGENT holds `hka_…`, made by a person through the leash, shown once, and
revocable from the same place. Its actor is `agent:<name>` on every service it
touches, and what it may do is its grants at their rungs.

A PERSON holds one of two keys. The read key opens the reads. The admin key —
"the leash key" — opens the leash and lets a person act through the write
operations as themselves, `operator:<name>`: the console's path with a name on
it. A person may NOT give themselves the `agent:` prefix; the door refuses, and
that refusal is what keeps "a person" meaning a person in every ledger.

Where no read key is configured the reads are open — the single-operator mode
the pipe and the judge also have. Writes are never open: they need an agent's
grant or the leash key.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from hookstack import tokens
from hookstack.actors import AGENT_PREFIX, is_agent
from hookstack.catalogue import GRANTS, ROLES
from hookstack.settings import Settings
from hookstack.store import Store

AGENT = "agent"
PERSON = "person"
# How seldom `last_used_at` is rewritten: a read on every call would be a
# write on every call.
_TOUCH_EVERY_SECONDS = 60


@dataclass(frozen=True, slots=True)
class Principal:
    """One caller, settled once per request."""

    kind: str
    name: str
    role: str
    admin: bool = False
    agent_id: int | None = None
    shadow: bool = False
    grants: dict[str, str] = field(default_factory=dict)

    @property
    def actor(self) -> str:
        """How every service is told who acted."""
        if self.kind == AGENT:
            return f"{AGENT_PREFIX}{self.name}"
        return f"operator:{self.name}" if self.name else "console"

    def mode(self, grant: str) -> str:
        """The rung this caller stands at for one grant: off, shadow or enforce.

        A person with the leash key is enforce on everything — that is what
        holding the leash means — and may still ask for a dry run.
        """
        if self.kind == PERSON:
            return "enforce" if self.admin else "off"
        return self.grants.get(grant, "off")

    def ladder(self) -> dict[str, str]:
        """Every grant with its rung, for whoami."""
        from hookstack.catalogue import GRANTS

        return {grant: self.mode(grant) for grant in GRANTS}

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "actor": self.actor, "grants": self.ladder()}
        if self.kind == AGENT:
            out.update({"name": self.name, "role": self.role, "made_shadow": self.shadow})
        else:
            out.update({"name": self.name, "holds": ["leash"] if self.admin else []})
        return out


def ladder_for(role: str, shadow: bool, overrides: dict[str, str]) -> dict[str, str]:
    """A role's grants at their rungs, with the per-grant exceptions written over."""
    out = {grant: "off" for grant in GRANTS}
    for grant in ROLES.get(role, ()):
        out[grant] = "shadow" if shadow else "enforce"
    out.update({grant: mode for grant, mode in overrides.items() if grant in out})
    return out


def offered(headers: Mapping[str, str]) -> str:
    """Whatever credential the headers carry: an agent's bearer, or a person's key."""
    lowered = {str(key).lower(): str(value) for key, value in headers.items()}
    authorization = lowered.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return (lowered.get("x-read-token") or lowered.get("x-admin-token") or "").strip()


async def resolve(settings: Settings, store: Store, headers: Mapping[str, str]) -> Principal | None:
    """The caller behind these headers, or None when the credential is no good.

    None is refused. The one caller this returns who was not credentialed is the
    anonymous reader of a door with no read key — who can look and write nothing.
    """
    key = offered(headers)
    if tokens.well_formed(key):
        agent = await store.agent_by_token(tokens.digest(key))
        if agent is None:
            return None
        now = time.time()
        if not agent.get("last_used_at") or now - float(agent["last_used_at"]) > _TOUCH_EVERY_SECONDS:
            await store.touch(int(agent["id"]), now)
        return Principal(
            AGENT,
            str(agent["name"]),
            str(agent["role"]),
            agent_id=int(agent["id"]),
            shadow=bool(agent["shadow"]),
            grants=ladder_for(str(agent["role"]), bool(agent["shadow"]), await store.grants_of(int(agent["id"]))),
        )
    if settings.admin_token and key and tokens.same(key, settings.admin_token):
        return Principal(PERSON, "on-call", "person", admin=True)
    if settings.read_token:
        if key and tokens.same(key, settings.read_token):
            return Principal(PERSON, "reader", "person")
        return None
    return Principal(PERSON, "", "person") if not key else None


def person_named(who: Principal, given: Any) -> str:
    """The name a person acts under, from `actor` when they gave one.

    Raises ValueError on the one name a person may not take: an agent's. That
    refusal is the whole of the separation — every ledger in this stack tells an
    agent from a person by that prefix, so it cannot be something a person types.
    """
    name = str(given or "").strip()
    if is_agent(name):
        raise ValueError(
            "a person may not act under the agent: prefix; it is what tells an agent's act from a person's"
        )
    return (name or who.name or "console")[:60]
