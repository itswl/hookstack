"""Where every alert goes: read with a grant, proposed with a reason, applied by a person.

The pipe's routing is the one thing on this stack an agent could change that
changes what every person is told afterwards. So the door offers two things and
stops: `get_routing` reads it — the one read behind a grant, because the pipe
itself opens its config to its admin key only — and `propose_route` files one
replacement at the pipe and sends people a card with the diff. What applies the
change is a person's press on that card, verified by the pipe (its own suite
holds that half, `hookrelay/tests/test_config_proposals.py`). There is no
operation that applies one, at any rung, for anyone.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx

from hookstack.app import create_app
from hookstack.catalogue import BY_NAME, GRANTS, OPS, RELAY_PATHS, ROLES
from hookstack.door import SHADOW_TOLD
from hookstack.stack import Stack
from hookstack.store import Store
from tests.conftest import LEASH

HERE = Path(__file__).resolve().parent.parent
CHANGE = {"find": "send_to: [ops]", "replace": "send_to: [ops, pager]", "reason": "the pager was left out"}
SAMPLE = {"source": "inbound", "payload": '{"alertname": "DiskFull"}'}


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_the_routing_is_read_with_its_grant_and_by_nobody_without_it(rig: Any) -> None:
    """No role is handed `route`. An operator-role agent — every other grant at
    enforce — is told it has none, and the door asks the pipe nothing."""
    assert "route" in GRANTS and not any("route" in grants for grants in ROLES.values())
    operator = await rig.agent("night-shift")
    refused = await rig.call(operator, "get_routing")
    assert refused == {
        "op": "get_routing",
        "grant": "route",
        "outcome": "refused",
        "applied": False,
        "mode": "off",
        "told": "not granted: this caller has no route grant",
    }
    who = await rig.read(operator, "whoami")
    assert "get_routing" not in who["reads"] and "list_work" in who["reads"]
    assert "propose_route" not in who["operations"] and who["grants"]["route"] == "off"
    # The graph is not one of the open read paths either: the pipe opens it to
    # its admin key only, and the door answered that as a 502 while it was listed.
    assert "/topology" not in RELAY_PATHS
    walked = await rig.client.post(
        "/v1/ops/read", json={"arguments": {"service": "relay", "path": "/topology"}}, headers=_bearer(operator)
    )
    assert walked.status_code == 400 and "read paths" in walked.json()["detail"], walked.text
    # A person holding only the door's read key is a reader, and no more.
    reader = await rig.call("", "get_routing")
    assert (reader["outcome"], reader["mode"]) == ("refused", "off"), reader

    # Granted — at shadow is enough: a read is not a write, and shadow is not off.
    router = await rig.agent("router", role="observer", grants={"route": "shadow"})
    routing = await rig.read(router, "get_routing")
    assert routing["config"] == rig.relay.config_yaml and routing["path"] == "/etc/hookrelay/config.yaml"
    assert routing["topology"]["doors"] == [{"name": "inbound"}, {"name": "alertmanager"}]
    assert routing["proposals"] == [] and routing["problems"] == []
    assert "get_routing" in (await rig.read(router, "whoami"))["reads"]
    # A person holding the leash key reads it as themselves.
    assert (await rig.read(LEASH, "get_routing"))["config"] == rig.relay.config_yaml

    # In the catalogue a caller is shown, the read says which grant it takes and where that stands.
    listed = {op["name"]: op for op in (await rig.client.get("/v1/ops", headers=_bearer(router))).json()["operations"]}
    assert (listed["get_routing"]["kind"], listed["get_routing"]["grant"], listed["get_routing"]["mode"]) == (
        "read",
        "route",
        "shadow",
    )
    assert "grant" not in listed["list_work"], "an open read grew a grant"


async def test_a_sample_is_run_through_the_routing_as_it_stands(rig: Any) -> None:
    router = await rig.agent("router", role="observer", grants={"route": "shadow"})
    routing = await rig.read(router, "get_routing", SAMPLE)
    assert routing["sample"] == {"dry_run": True, "outcome": "skipped", "skip_code": "no_route", "steps": []}
    assert rig.relay.explained == [("inbound", {"alertname": "DiskFull"})], "the payload reached the pipe as it was"
    # A payload that is not JSON is the caller's mistake, said before any call.
    bad = await rig.client.post(
        "/v1/ops/get_routing",
        json={"arguments": {"source": "inbound", "payload": "alertname=DiskFull"}},
        headers=_bearer(router),
    )
    assert bad.status_code == 400 and "payload must be JSON" in bad.json()["detail"], bad.text
    # And a door's name is a name. This call carries the pipe's ADMIN key: a
    # source called `../config/reload` would have been that door.
    walked = await rig.client.post(
        "/v1/ops/get_routing",
        json={"arguments": {"source": "../config/reload", "payload": "{}"}},
        headers=_bearer(router),
    )
    assert walked.status_code == 400 and "not sent" in walked.json()["detail"], walked.text
    assert len(rig.relay.explained) == 1


async def test_a_pipe_that_does_not_open_its_routing_is_a_problem_in_the_answer(rig: Any) -> None:
    """The door reads routing through the pipe's admin key. Where that key is
    wrong the answer is not an empty routing: it says what was not read."""
    router = await rig.agent("router", role="observer", grants={"route": "shadow"})
    rig.relay.admin = "rotated"
    routing = await rig.read(router, "get_routing")
    assert routing["config"] is None and routing["topology"] is None and routing["proposals"] == []
    assert [(p["service"], p["status"], p["detail"]) for p in routing["problems"]] == [
        ("relay", 403, "admin token required")
    ] * 3


async def test_a_proposal_at_shadow_is_validated_by_the_pipe_and_reaches_nobody(rig: Any) -> None:
    router = await rig.agent("router", role="observer", grants={"route": "shadow"})
    answer = await rig.call(router, "propose_route", {**CHANGE, **SAMPLE})
    assert (answer["outcome"], answer["mode"], answer["applied"]) == ("would_have", "shadow", False), answer
    assert answer["told"] == SHADOW_TOLD and answer["checked"] == BY_NAME["propose_route"].shadow
    would = answer["would"]
    assert would["diff"] == "--- the config\n+++ proposed\n-send_to: [ops]+send_to: [ops, pager]"
    assert would["appliable"] is True and re.fullmatch(r"[0-9a-f]{64}", would["digest"])
    assert would["sample"] == {
        "source": "inbound",
        "before": {"outcome": "skipped", "skip_code": "no_route"},
        "after": {"outcome": "routed", "channels": ["ops"]},
    }
    # The pipe was ASKED — once, as a dry run, with the sample as the caller
    # gave it and the agent's own name — and kept nothing; nobody was sent a card.
    assert rig.relay.proposing == [
        {
            "find": CHANGE["find"],
            "replace": CHANGE["replace"],
            "by": "agent:router",
            "reason": CHANGE["reason"],
            "dry_run": True,
            "sample": {"source": "inbound", "payload": {"alertname": "DiskFull"}},
        }
    ]
    assert rig.relay.proposals == [] and rig.relay.signals == [] and rig.relay.presses == []
    (row, *_) = (await rig.read(router, "list_actions"))["rows"]
    assert (row["operation"], row["outcome"], row["reason"]) == ("propose_route", "would_have", CHANGE["reason"])


async def test_a_proposal_is_filed_at_the_pipe_and_sent_to_people_with_the_buttons_only_a_person_presses(
    rig: Any,
) -> None:
    router = await rig.agent("router", role="observer", grants={"route": "enforce"})
    answer = await rig.call(router, "propose_route", {**CHANGE, **SAMPLE})
    assert (answer["outcome"], answer["mode"], answer["applied"]) == ("acted", "enforce", True), answer
    (filed,) = rig.relay.proposals
    assert (filed["proposed_by"], filed["reason"], filed["status"]) == (
        "agent:router",
        CHANGE["reason"],
        "proposed",
    )
    assert answer["result"] == {"proposal": 1, "digest": filed["digest"], "event_id": 901}
    # Checked first as a dry run, then filed: the same body twice, but for that flag.
    assert [body["dry_run"] for body in rig.relay.proposing] == [True, False]
    assert rig.relay.proposing[0] == {**rig.relay.proposing[1], "dry_run": True}
    assert answer["told"] == (
        "proposed as #1 and sent to people as event 901: "
        "the card carries Apply and Put it back, and a person presses them"
    )
    # Proposing is all that happened: the routing is what it was.
    assert rig.relay.config_yaml.count("send_to: [ops]\n") == 1 and "pager" not in rig.relay.config_yaml

    (card,) = rig.relay.signals
    assert card["meta"]["alert_name"] == "Routing change proposed · #1" and card["meta"]["source"] == "operator-door"
    assert card["meta"]["actor"] == "agent:router" and card["analysis"]["event_type"] == "route-proposal"
    assert card["meta"]["importance"] == "medium", "a proposal waits for a person; it does not page one"
    assert card["identity"] == {"by": "agent:router", "proposal": "#1"}
    text = card["analysis"]["summary"]
    assert text.startswith("agent:router proposes a change to the pipe's routing. Nothing has changed.")
    assert f"Why: {CHANGE['reason']}" in text and "-send_to: [ops]+send_to: [ops, pager]" in text
    assert "A sample through inbound: now skipped (no route); with this change routed to ops." in text
    assert "no agent can press either" in text
    # Declared here, signed by the pipe: each names the proposal AND the digest
    # of the config with the change in it, so a press applies what was read.
    ref = {"kind": "config", "proposal": 1, "digest": filed["digest"]}
    assert card["actions"] == [
        {**ref, "text": "Apply", "style": "primary", "move": "apply"},
        {**ref, "text": "Put it back", "move": "revert"},
    ]
    # And the proposal is on the next read of the routing, with who made it.
    (listed,) = (await rig.read(router, "get_routing"))["proposals"]
    assert listed == {
        "id": 1,
        "status": "proposed",
        "proposed_by": "agent:router",
        "reason": CHANGE["reason"],
        "created_at": filed["created_at"],
        "decided_by": "",
    }


async def test_where_the_pipe_applies_none_the_card_says_a_person_edits_the_file(rig: Any) -> None:
    """A config mounted read-only, or a deployment that does not offer the
    `config` card action: the proposal is still worth a person's reading, and a
    button that could do nothing is not drawn."""
    rig.relay.appliable = False
    router = await rig.agent("router", role="observer", grants={"route": "enforce"})
    answer = await rig.call(router, "propose_route", CHANGE)
    assert answer["outcome"] == "acted" and answer["told"].endswith(
        "this pipe applies none from a card, so the card tells a person to edit the file"
    )
    (card,) = rig.relay.signals
    text = card["analysis"]["summary"]
    assert "actions" not in card and "A person edits the file where it is mounted from" in text
    assert "A sample through" not in text, "no sample was given, and the card invented one"


async def test_the_pipes_refusal_is_the_answer_in_its_own_words(rig: Any) -> None:
    router = await rig.agent("router", role="observer", grants={"route": "enforce"})
    nowhere = await rig.call(router, "propose_route", {**CHANGE, "find": "send_to: [nobody]"})
    assert (nowhere["outcome"], nowhere["applied"]) == ("refused", False)
    assert nowhere["told"] == "`find` must name exactly one place in the config; it matches 0"

    # A person applied this exact change and put it back: their word on it stands.
    digest = (await rig.call(router, "propose_route", CHANGE, dry_run=True))["would"]["digest"]
    rig.relay.proposals.append(
        {
            "id": 7,
            "status": "put_back",
            "proposed_by": "agent:router",
            "reason": "the pager was left out",
            "created_at": 1.0,
            "decided_by": "operator:dana",
            "digest": digest,
        }
    )
    again = await rig.call(router, "propose_route", CHANGE)
    assert again["outcome"] == "moot" and again["told"] == (
        "proposal #7, this exact change, was applied and put back by operator:dana: their word on it stands"
    )
    assert len(rig.relay.proposals) == 1 and rig.relay.signals == [], "a refused proposal was filed or sent"


async def test_a_piece_of_config_is_taken_exactly_as_it_was_written(rig: Any) -> None:
    """Indentation and line ends are what a config file is made of. Every other
    argument is trimmed; these two are not — and an empty `replace` is how a
    line is taken out."""
    rig.relay.config_yaml = "routes:\n  - name: a\n    send_to: [ops]\n  - name: b\n    send_to: [pager]\n"
    router = await rig.agent("router", role="observer", grants={"route": "enforce"})
    removed = await rig.call(
        router, "propose_route", {"find": "  - name: b\n    send_to: [pager]\n", "reason": "route b is dead"}
    )
    assert removed["outcome"] == "acted", removed
    (filed,) = rig.relay.proposals
    assert (filed["find"], filed["put"]) == ("  - name: b\n    send_to: [pager]\n", "")
    kept = await rig.call(
        router, "propose_route", {"find": "    send_to: [ops]\n", "replace": "    send_to: [ops]  \n", "reason": "x"}
    )
    assert kept["outcome"] == "acted" and rig.relay.proposals[-1]["put"] == "    send_to: [ops]  \n"
    # Nothing at all is still nothing.
    empty = await rig.client.post(
        "/v1/ops/propose_route", json={"arguments": {"find": "", "reason": "x"}}, headers=_bearer(router)
    )
    assert empty.status_code == 400 and "propose_route needs find" in empty.json()["detail"]


async def test_a_door_that_could_not_reach_a_person_or_the_pipe_proposes_nothing(rig: Any, tmp_path: Any) -> None:
    """A proposal nobody is told about is a row in a table. And a door with no
    admin key for the pipe has no way to file one: each says which knob."""
    for name, change, said in (
        ("no-signal", {"signal_url": ""}, "this door has no signal door (HOOKSTACK_SIGNAL_URL)"),
        ("no-admin", {"relay_admin_token": ""}, "this door holds no HOOKSTACK_RELAY_ADMIN_TOKEN"),
    ):
        settings = replace(rig.settings, db_path=str(tmp_path / f"{name}.db"), **change)
        app = create_app(settings, store=Store(settings.db_path), stack=Stack(settings, rig.family.transport()))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://door") as client,
        ):
            made = await client.post(
                "/v1/agents",
                json={"name": "router", "role": "observer", "grants": {"route": "enforce"}},
                headers={"X-Admin-Token": LEASH},
            )
            answer = (
                await client.post(
                    "/v1/ops/propose_route", json={"arguments": CHANGE}, headers=_bearer(made.json()["token"])
                )
            ).json()
            assert answer["outcome"] == "refused" and said in answer["told"], (name, answer)
    assert rig.relay.proposals == [] and rig.relay.signals == []


def test_no_operation_applies_a_routing_change() -> None:
    """Structural, because the claim is an absence. The doors of the pipe that
    change its routing are `PUT /config`, `/config/reload` and a card's press;
    the door's source names none of them, and reaches `/config` only to read."""
    source = "\n".join(path.read_text() for path in sorted((HERE / "hookstack").glob("*.py")))
    assert "/card-action" not in source and "/config/reload" not in source
    assert not re.search(r"\.put\(\s*\"relay\"", source), "the door writes the pipe's config"
    assert set(re.findall(r'"(/config[^"{]*)"', source)) == {"/config", "/config/proposals"}
    posted = re.findall(r'\.post\(\s*"relay",\s*"(/config[^"]*)"', source)
    assert posted and set(posted) == {"/config/proposals"}, "a write to the pipe's config that is not a proposal"
    assert not any("apply" in op.name or "revert" in op.name for op in OPS)
    assert "a person's press applies it, and no operation does" in BY_NAME["propose_route"].summary
