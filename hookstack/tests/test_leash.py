"""The leash: an agent is made by a person, shown once, and stops when revoked.

And who is at the door. Everything an agent is allowed to do rests on three
facts these hold: that its token is stored as a digest and answered nowhere,
that revoking it is immediate, and that the `agent:` prefix — which every
ledger in this stack reads a person by the absence of — cannot be typed by a
person.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

import pytest

from hookstack import tokens
from hookstack.catalogue import ROLES
from hookstack.principal import AGENT, PERSON, Principal, ladder_for, resolve
from hookstack.settings import Settings
from tests.conftest import LEASH

TOKEN = re.compile(r"hka_[0-9a-f]{48}")
ADMIN = {"X-Admin-Token": LEASH}


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_an_agent_is_made_by_a_person_its_token_shown_once_and_kept_as_a_digest(rig: Any) -> None:
    made = await rig.client.post("/v1/agents", json={"name": "Night-Shift", "role": "responder"}, headers=ADMIN)
    assert made.status_code == 201, made.text
    body = made.json()
    token = body["token"]
    assert TOKEN.fullmatch(token) and "shown once" in body["note"]
    assert body["agent"]["name"] == "night-shift", "a name is lowercased: it lives inside an actor string"
    assert body["agent"]["grants"] == {
        "silence": "enforce",
        "deliver": "enforce",
        "rule": "enforce",
        "approve": "off",
        "handoff": "off",
        "investigate": "enforce",
        "memory": "off",
        "escalate": "enforce",
        "route": "off",
        "hold": "off",
        "report": "off",
    }
    assert "token_hash" not in body["agent"]

    # Never again: not in the listing, not on disk as plain text.
    listed = await rig.client.get("/v1/agents", headers=ADMIN)
    assert [a["name"] for a in listed.json()["agents"]] == ["night-shift"]
    assert token not in listed.text
    on_disk = Path(rig.settings.db_path).read_bytes()
    assert token.encode() not in on_disk and tokens.digest(token).encode() in on_disk
    assert listed.json()["leash"][0]["action"] == "make"
    assert listed.json()["leash"][0]["by"] == "operator:on-call", "who gave it is written down"

    # And it opens the door as that agent and nobody else.
    who = await rig.read(token, "whoami")
    assert (who["kind"], who["actor"], who["role"]) == (AGENT, "agent:night-shift", "responder")


async def test_making_refuses_what_it_should_and_changes_nothing(rig: Any) -> None:
    await rig.agent("night-shift")
    for payload, status in (
        ({"name": "night-shift"}, 409),
        ({"name": "A Team"}, 400),
        ({"name": "agent:x"}, 400),
        ({"name": "x"}, 400),
        ({"name": "ok-name", "role": "admin"}, 400),
        ({"name": "ok-name", "grants": {"approve": "maybe"}}, 400),
        ({"name": "ok-name", "grants": {"fly": "enforce"}}, 400),
        ({"name": "ok-name", "grants": ["approve"]}, 400),
    ):
        answer = await rig.client.post("/v1/agents", json=payload, headers=ADMIN)
        assert answer.status_code == status, (payload, answer.text)
    listed = await rig.client.get("/v1/agents", headers=ADMIN)
    assert [a["name"] for a in listed.json()["agents"]] == ["night-shift"]
    assert [row["action"] for row in listed.json()["leash"]] == ["make"], "a refused make is not on the leash"


async def test_revoking_stops_the_token_at_once_and_keeps_the_record(rig: Any) -> None:
    token = await rig.agent("night-shift")
    await rig.call(token, "silence", {"source": "nowhere", "reason": "x"})
    assert (await rig.client.get("/v1/ops/whoami", headers=_bearer(token))).status_code == 200

    revoked = await rig.client.post("/v1/agents/night-shift/revoke", headers=ADMIN)
    assert revoked.status_code == 200 and revoked.json()["agent"]["live"] is False

    refused = await rig.client.get("/v1/ops/whoami", headers=_bearer(token))
    assert refused.status_code == 401, "a revoked token answers to nobody, on every door"
    assert (await rig.client.post("/v1/agents/night-shift/revoke", headers=ADMIN)).status_code == 404
    assert (await rig.client.post("/v1/agents/nobody/revoke", headers=ADMIN)).status_code == 404
    # What it did is still there, and the listing still shows it — revoked.
    record = await rig.read(LEASH, "list_actions")
    assert [row["actor"] for row in record["rows"]] == ["agent:night-shift"]
    shown = await rig.client.get("/v1/agents", headers=ADMIN)
    assert shown.json()["agents"][0]["revoked_at"] is not None
    assert [row["action"] for row in shown.json()["leash"]] == ["revoke", "make"]

    # The name is that agent's for good. Every ledger reads an act by it, so a
    # second agent under it would make the first one's acts look like its own.
    again = await rig.client.post("/v1/agents", json={"name": "night-shift"}, headers=ADMIN)
    assert again.status_code == 409 and "names are not reused" in again.text
    assert (await rig.client.post("/v1/agents/night-shift/token", headers=ADMIN)).status_code == 404


async def test_a_grant_is_put_at_a_rung_by_a_person_and_the_leash_says_who(rig: Any) -> None:
    token = await rig.agent("review", role="reviewer")
    assert (await rig.read(token, "whoami"))["grants"]["memory"] == "enforce"

    granted = await rig.client.put("/v1/agents/review/grants/approve", json={"mode": "shadow"}, headers=ADMIN)
    assert granted.status_code == 200 and granted.json()["agent"]["grants"]["approve"] == "shadow"
    lowered = await rig.client.put("/v1/agents/review/grants/memory", json={"mode": "off"}, headers=ADMIN)
    assert lowered.json()["agent"]["grants"]["memory"] == "off"
    who = await rig.read(token, "whoami")
    catalogue = await rig.client.get("/v1/ops", headers=_bearer(token))
    offered = {op["name"]: op["mode"] for op in catalogue.json()["operations"] if op["kind"] == "write"}
    assert who["operations"] == {name: mode for name, mode in offered.items() if mode != "off"}, (
        "whoami and the catalogue agree, live"
    )
    assert offered["write_skill"] == "off" and offered["approve"] == "shadow" and offered["label"] == "enforce"

    # Back at the role's own rung, the exception is gone rather than stored as a no-op.
    back = await rig.client.put("/v1/agents/review/grants/memory", json={"mode": "enforce"}, headers=ADMIN)
    assert back.json()["agent"]["grants"]["memory"] == "enforce"
    overrides = await rig.store.grants_of(int(back.json()["agent"]["id"]))
    assert overrides == {"approve": "shadow"}

    leash = (await rig.client.get("/v1/agents", headers=ADMIN)).json()["leash"]
    assert [(row["action"], row["detail"]) for row in leash] == [
        ("grant", {"grant": "memory", "mode": "enforce"}),
        ("grant", {"grant": "memory", "mode": "off"}),
        ("grant", {"grant": "approve", "mode": "shadow"}),
        ("make", {"role": "reviewer", "shadow": False}),
    ]
    for bad, status in (({"mode": "maybe"}, 400), ({"mode": ""}, 400)):
        assert (await rig.client.put("/v1/agents/review/grants/rule", json=bad, headers=ADMIN)).status_code == status
    assert (
        await rig.client.put("/v1/agents/review/grants/fly", json={"mode": "off"}, headers=ADMIN)
    ).status_code == 404
    assert (
        await rig.client.put("/v1/agents/nobody/grants/rule", json={"mode": "off"}, headers=ADMIN)
    ).status_code == 404


async def test_the_leash_is_a_persons_and_no_agent_reaches_it(rig: Any) -> None:
    token = await rig.agent("night-shift")
    for path, method, body in (
        ("/v1/agents", "GET", None),
        ("/v1/agents", "POST", {"name": "intruder"}),
        ("/v1/agents/night-shift/revoke", "POST", {}),
        ("/v1/agents/night-shift/grants/approve", "PUT", {"mode": "enforce"}),
    ):
        for headers, status in ((_bearer(token), 403), ({}, 401), ({"Authorization": "Bearer hka_" + "0" * 48}, 401)):
            answer = await rig.client.request(method, path, json=body, headers=headers)
            assert answer.status_code == status, (path, headers, answer.text)
    assert [a["name"] for a in (await rig.client.get("/v1/agents", headers=ADMIN)).json()["agents"]] == ["night-shift"]
    # Not through an operation either: there is none that mints or grants.
    ops = (await rig.client.get("/v1/ops", headers=_bearer(token))).json()["operations"]
    assert not {op["name"] for op in ops} & {"make_agent", "grant", "revoke", "leash"}


async def test_an_agent_started_in_shadow_may_try_every_grant_and_do_none(rig: Any) -> None:
    token = await rig.agent("careful", shadow=True)
    who = await rig.read(token, "whoami")
    assert who["made_shadow"] is True and set(who["operations"].values()) == {"shadow"}
    rig.node.park_proposal("probe:inbound:1")
    answer = await rig.call(
        token,
        "approve",
        {"node": "probe", "proposal": "x" * 0 + next(iter(rig.node.proposals)), "reason": "looks right"},
    )
    assert answer["outcome"] == "would_have" and answer["applied"] is False
    assert rig.node.writes == [], "nothing reached the node"

    # And only a person moves it to enforce.
    assert (
        await rig.client.put("/v1/agents/careful/grants/approve", json={"mode": "enforce"}, headers=ADMIN)
    ).status_code == 200
    acted = await rig.call(
        token, "reject", {"node": "probe", "proposal": next(iter(rig.node.proposals)), "reason": "wrong target"}
    )
    assert acted["outcome"] == "acted" and rig.node.writes, "now the node heard"


async def test_a_person_may_not_act_under_the_agent_prefix(rig: Any) -> None:
    """The one name a person cannot take. Every service tells an agent's act
    from a person's by that prefix; a person wearing it would be counted as an
    agent forever, and an agent's worth figures are not a person's."""
    token = await rig.agent("night-shift")

    async def call(headers: dict[str, str], **kw: Any) -> Any:
        return await rig.client.post(
            "/v1/ops/silence",
            json={"arguments": {"source": "inbound", "reason": "flapping"}},
            headers={**headers, **kw},
        )

    prefixed = await rig.client.post(
        "/v1/ops/silence",
        json={"arguments": {"source": "inbound", "reason": "flapping"}},
        headers={**ADMIN, "X-Actor": "agent:night-shift"},
    )
    assert prefixed.status_code == 400 and "may not act under the agent: prefix" in prefixed.text
    assert rig.relay.silences == []

    # Their own name is fine, and is written the way the node writes a person's.
    own = await rig.client.post(
        "/v1/ops/silence",
        json={"arguments": {"source": "inbound", "reason": "flapping"}},
        headers={**ADMIN, "X-Actor": "Dana"},
    )
    assert own.status_code == 200 and own.json()["outcome"] == "acted"
    assert rig.relay.silences[-1]["note"] == "by operator:Dana — flapping"
    assert rig.relay.presses[-1]["actor"] == "operator:Dana"
    # With no name given, the leash key alone is "who was at the console".
    assert (await call(ADMIN)).json()["outcome"] == "acted" and rig.relay.presses[-1]["actor"] == "operator:on-call"
    # An agent's X-Actor header is not a person's: ignored, the agent's own actor stands.
    assert (await call(_bearer(token), **{"X-Actor": "Dana"})).json()["outcome"] == "acted"
    assert rig.relay.presses[-1]["actor"] == "agent:night-shift"


async def test_who_is_at_the_door_is_settled_from_the_credential_alone(rig: Any) -> None:
    token = await rig.agent("night-shift")
    assert (await rig.client.get("/healthz")).status_code == 200, "liveness asks nobody"
    open_read = await rig.client.get("/v1/ops")
    assert open_read.status_code == 200 and open_read.json()["you"]["holds"] == [], "no read key: anyone may LOOK"
    anonymous_write = await rig.client.post("/v1/ops/silence", json={"arguments": {"source": "inbound", "reason": "x"}})
    assert anonymous_write.status_code == 401, "a write with no credential is refused at the door"
    assert rig.store is not None and (await rig.store.actions()) == [], "and leaves no row behind"
    anonymous = await resolve(rig.settings, rig.store, {})
    assert anonymous is not None and anonymous.kind == PERSON and anonymous.admin is False
    assert anonymous.mode("approve") == "off", "and an anonymous reader is offered no write"
    assert (await resolve(rig.settings, rig.store, {"Authorization": "Bearer anything-else"})) is None, (
        "a bearer that is nobody's is refused, open reads or not"
    )
    agent = await resolve(rig.settings, rig.store, _bearer(token))
    assert agent is not None and agent.actor == "agent:night-shift" and agent.admin is False
    holder = await resolve(rig.settings, rig.store, {"X-Read-Token": LEASH})
    assert holder is not None and holder.admin is True, "the leash key travels in either header"
    assert (await resolve(rig.settings, rig.store, {"X-Admin-Token": "wrong"})) is None
    assert (await resolve(rig.settings, rig.store, _bearer("hka_" + "f" * 48))) is None, (
        "well-formed is not the same as made"
    )
    assert await resolve(rig.settings, rig.store, {"Authorization": "Bearer hka_short"}) is None


async def test_a_read_key_closes_the_reads_and_leaves_the_leash_to_the_admin_key(tmp_path: Any) -> None:
    import httpx

    from hookstack.app import create_app
    from hookstack.stack import Stack
    from hookstack.store import Store
    from tests.standins import Family

    family = Family()
    settings = Settings(db_path=str(tmp_path / "d.db"), read_token="reader", admin_token=LEASH)
    store = Store(settings.db_path)
    app = create_app(settings, store=store, stack=Stack(settings, transport=family.transport()))
    running = app.router.lifespan_context(app)
    client_factory = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://door")
    async with running, client_factory as client:
        assert (await client.get("/v1/ops")).status_code == 401, "no credential, and the reads are closed"
        only_read = await client.get("/v1/ops", headers={"X-Read-Token": "reader"})
        assert only_read.status_code == 200 and only_read.json()["you"]["holds"] == []
        assert (await client.get("/v1/agents", headers={"X-Read-Token": "reader"})).status_code == 403
        assert (await client.get("/v1/agents", headers={"Authorization": f"Bearer {LEASH}"})).status_code == 200
        token = (
            await client.post("/v1/agents", json={"name": "abe"}, headers={"Authorization": f"Bearer {LEASH}"})
        ).json()["token"]
        assert (await client.get("/v1/ops", headers={"Authorization": f"Bearer {token}"})).status_code == 200


def test_the_ladder_is_the_role_plus_its_exceptions() -> None:
    full = ladder_for("operator", False, {})
    assert set(full.values()) == {"enforce", "off"} and full["memory"] == "off"
    careful = ladder_for("operator", True, {"approve": "enforce", "memory": "off"})
    assert careful == {
        **{g: "shadow" for g in full if full[g] == "enforce"},
        "approve": "enforce",
        "memory": "off",
        "handoff": "shadow",
        "route": "off",
        "hold": "off",
        "report": "off",
    }
    for kept in ("route", "hold", "report"):
        assert all(ladder_for(role, False, {})[kept] == "off" for role in ROLES), f"a role came with {kept}"
    assert ladder_for("observer", False, {"rule": "shadow"})["rule"] == "shadow"
    person = Principal(PERSON, "dana", "person", admin=True)
    assert person.actor == "operator:dana" and person.mode("approve") == "enforce"
    assert (
        Principal(PERSON, "", "person").actor == "console" and Principal(PERSON, "", "person").mode("approve") == "off"
    )


def test_a_token_is_192_bits_with_a_prefix_that_says_what_it_opens() -> None:
    seen = {tokens.mint() for _ in range(200)}
    assert len(seen) == 200 and all(TOKEN.fullmatch(one) for one in seen)
    assert tokens.well_formed("hka_" + "a" * 48) and not tokens.well_formed("hka_" + "a" * 47)
    assert not tokens.well_formed("sk-abc") and not tokens.well_formed("") and not tokens.well_formed(None)
    assert tokens.digest("hka_x") == tokens.digest("hka_x") and len(tokens.digest("hka_x")) == 64
    assert tokens.same(LEASH, LEASH) and not tokens.same(LEASH, LEASH + " ")


@pytest.mark.parametrize("name", ["ok", "a" * 42, "With Space", "agent:x", "dash-name-2", "9lives"])
def test_an_agents_name_fits_an_actor_string_or_is_refused(name: str) -> None:
    from hookstack.door import NAME

    assert bool(NAME.fullmatch(name)) == (name in ("ok", "dash-name-2", "9lives"))


async def test_last_used_is_rewritten_at_most_once_a_minute(rig: Any) -> None:
    token = await rig.agent("night-shift")
    await rig.call(token, "whoami")
    row = await rig.store.agent_by_name("night-shift")
    assert row is not None and row["last_used_at"]
    first = float(row["last_used_at"])
    await rig.store.touch(int(row["id"]), first - 120)
    await rig.call(token, "whoami")
    row = await rig.store.agent_by_name("night-shift")
    assert row is not None and float(row["last_used_at"]) > first - 120
    time.sleep(0.01)
    stale = float((await rig.store.agent_by_name("night-shift"))["last_used_at"]) - 61
    await rig.store.touch(int(row["id"]), stale)
    await rig.call(token, "whoami")
    assert float((await rig.store.agent_by_name("night-shift"))["last_used_at"]) > stale
