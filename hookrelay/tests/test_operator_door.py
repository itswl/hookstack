"""The operator's door: what an agent hands to people is a card they read.

The door (`hookstack/`, a fourth service) ends a hand-over by posting ONE event
to the pipe's `operator` source. The door's own suite stands the pipe in; this
is the other half — the REAL pipe, with the config the stack ships, receiving
what the door really builds. Each suite alone proves only that one component
agrees with itself; a card that arrives undressed, or lands in front of the
brain to be judged as a new alert, is what neither would notice.

The card is loaded from the door's file by path and nothing of the door is
installed here: the door's module is standard library only on purpose, and
this file would otherwise need a second package's dependencies to run.
"""

from __future__ import annotations

import dataclasses
import hashlib
import hmac
import importlib.util
import json
import re
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from hookrelay.app import create_app
from hookrelay.channels import card_model_for
from hookrelay.config import Config

ROOT = Path(__file__).resolve().parents[2]
STACK_CONFIG = ROOT / "hookrelay" / "examples" / "stack.yaml"
COMPOSE = ROOT / "docker-compose.yml"
SECRET = "operator-demo"

_spec = importlib.util.spec_from_file_location("door_signals", ROOT / "hookstack" / "hookstack" / "signals.py")
signals = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(signals)

NOW = 1_800_000_000.0


def _signed(body: bytes, secret: str = SECRET, *, at: int | None = None) -> dict[str, str]:
    stamp = str(int(time.time()) if at is None else at)
    return {
        "Content-Type": "application/json",
        "X-Hook-Timestamp": stamp,
        "X-Hook-Signature": hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest(),
    }


@pytest.fixture(scope="module", autouse=True)
def shipped_plugins() -> None:
    """The stack's config names a plugin's channel type (`dingtalk`). Plugins are
    registered once per process; the app below is told it has none left to load."""
    from hookrelay import registry

    if "dingtalk" not in registry.CHANNEL_BUILDERS:
        registry.load_plugins(ROOT / "hookrelay" / "examples" / "plugins")


def _stack_env(monkeypatch: Any) -> None:
    """The variables the shipped config resolves, as compose resolves them."""
    for name, value in (
        ("HOOKPROBE_EVENT_URL", "http://hookprobe:8088/hooks/event"),
        ("HOOKPROBE_ACTION_URL", "http://hookprobe:8088/hooks/action"),
        ("HOOKPROBE_ACTION_SECRET", "demo-card-secret"),
        ("HOOKSTACK_SIGNAL_SECRET", SECRET),
    ):
        monkeypatch.setenv(name, value)


@pytest.fixture
def stack(monkeypatch: Any) -> Config:
    _stack_env(monkeypatch)
    return Config.from_file(str(STACK_CONFIG))


@pytest.fixture
async def pipe(settings: Any, monkeypatch: Any) -> Any:
    """The pipe as the stack ships it: its config, its demo secrets, its doors."""
    _stack_env(monkeypatch)
    served = dataclasses.replace(settings, config_path=str(STACK_CONFIG), plugins_dir="none", read_token="")
    app = create_app(settings=served)
    async with (
        httpx.ASGITransport(app=app) as transport,
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://t") as client,
    ):
        yield client


async def _alert(pipe: Any) -> str:
    """One alert through the front door. What a brain is handed is its handle,
    `hr-<id>` — the only thing a card carries back."""
    posted = await pipe.post(
        "/hook/inbound", json={"title": "disk 94%", "message": "x", "state": "alerting", "env": "prod"}
    )
    assert posted.status_code == 200, posted.text
    return f"hr-{posted.json()['event_id']}"


def _hand_over(**changes: Any) -> dict[str, Any]:
    card: dict[str, Any] = signals.hand_over(
        "agent:night-shift",
        title="disk 94%",
        what="a procedure is parked, waiting to be approved or refused",
        why="the step deletes logs on a prod host",
        since=NOW - 900,
        key="proposal_waiting:probe:8f2a1c3b9d",
        board="http://127.0.0.1:8100/",
        now=NOW,
    )
    card["meta"].update(changes)
    assert set(card) == {"meta", "analysis", "identity", "links"}
    return card


async def _hand_in(pipe: Any, card: dict[str, Any]) -> int:
    body = json.dumps(card).encode()
    posted = await pipe.post("/hook/operator", content=body, headers=_signed(body))
    assert posted.status_code == 200, posted.text
    return int(posted.json()["event_id"])


async def _as_kept(pipe: Any, event_id: int) -> dict[str, Any]:
    """The hand-over as the pipe keeps it. Asked for by its own id, the pipe
    answers with the WHOLE chain the event belongs to — which is the point of
    quoting the alert's handle: the card is already under its alert."""
    chain = (await pipe.get(f"/trace/{event_id}")).json()
    if chain["origin"]["id"] == event_id:
        return chain["origin"]
    return next(row for row in chain["returns"] if row["id"] == event_id)


def _config(pipe: Any) -> Config:
    return pipe._transport.app.state.config  # type: ignore[attr-defined,no-any-return]


async def test_a_hand_over_is_a_card_on_the_channels_people_read_and_nowhere_else(pipe: Any) -> None:
    alert = await _alert(pipe)
    card = _hand_over(correlation_id=alert)
    wrong_bytes = await pipe.post("/hook/operator", content=json.dumps(card).encode(), headers=_signed(b""))
    assert wrong_bytes.status_code == 401, "the signature covers the bytes, and these are not they"
    event_id = await _hand_in(pipe, card)
    kept = await _as_kept(pipe, event_id)

    assert kept["title"] == "Handed to you · disk 94%" and kept["level"] == "high"
    assert kept["source"] == "operator" and kept["outcome"] == "routed"
    assert kept["correlation_id"] == alert, "the handle the door quoted, as the pipe's own field"
    assert kept["fields"] == {"correlation_id": alert, "actor": "agent:night-shift", "kind": "hand-over"}
    assert {"gate": "correlate", "with": alert} in kept["steps"]
    assert sorted(delivery["channel"] for delivery in kept["deliveries"]) == [
        "ops-dingtalk",
        "ops-feishu",
    ], "dressed for people, and for nobody else: not the brain, not the investigator"

    # Joined to the chain of the alert it is about: the board shows it under that alert.
    chain = (await pipe.get(f"/trace/{alert}")).json()
    assert chain["origin"]["title"] == "disk 94%" and [row["id"] for row in chain["returns"]] == [event_id]


async def test_the_card_is_dressed_as_a_person_reads_it(pipe: Any) -> None:
    event = await _as_kept(pipe, await _hand_in(pipe, _hand_over()))
    config = _config(pipe)

    model = card_model_for(config.channels["ops-feishu"], event)
    assert model["title"] == "📡 Handed to you · disk 94%"
    assert (model["tone"], model["lead"]) == ("high", "🔴 HIGH")
    assert model["summary"].splitlines()[:4] == [
        "agent:night-shift handed this over.",
        "",
        "Why: the step deletes logs on a prod host",
        "What it is: a procedure is parked, waiting to be approved or refused.",
    ]
    assert "Since" in model["summary"] and "key proposal_waiting:probe:8f2a1c3b9d" in model["summary"]
    assert model["crumb"] == "agent:night-shift · proposal_waiting:probe:8f2a1c3b9d"
    assert model["links"] == [{"text": "the board", "url": "http://127.0.0.1:8100/"}]
    assert model["footer"].startswith("operator-door · hand-over · ")
    assert model.get("actions", []) == [], "the door signs no button: it is not the pipe's to mint one"
    # And the markdown dialect, a shipped plugin, reads the same model.
    from hookrelay import registry

    _url, payload, _headers = registry.CHANNEL_BUILDERS["dingtalk"](config.channels["ops-dingtalk"], event, NOW)
    flat = json.dumps(payload, ensure_ascii=False)
    assert "Handed to you · disk 94%" in flat and "agent:night-shift handed this over." in flat
    assert "the board" in flat, "the link survives into a dialect that carries links"


async def test_a_wake_is_a_card_at_the_level_the_agent_named(pipe: Any) -> None:
    alert = await _alert(pipe)
    for level, lead in (("critical", "🔴 CRITICAL"), ("low", "🔵 LOW")):
        card = signals.wake(
            "agent:night-shift",
            title="Dead letters on the way to people",
            body="The chat bridge is refusing cards.",
            level=level,
            correlation_id=alert,
            board="http://127.0.0.1:8100/",
            now=NOW,
        )
        event = await _as_kept(pipe, await _hand_in(pipe, card))
        assert event["title"] == "Dead letters on the way to people" and event["level"] == level
        assert event["correlation_id"] == alert and event["fields"]["kind"] == "wake"
        model = card_model_for(_config(pipe).channels["ops-feishu"], event)
        assert model["lead"] == lead
        assert model["summary"] == (
            "The chat bridge is refusing cards.\n\n— agent:night-shift, through the operator's door"
        )
        assert model["footer"].startswith("operator-door · wake · ")
    chain = (await pipe.get(f"/trace/{alert}")).json()
    assert [row["fields"]["kind"] for row in chain["returns"]] == ["wake", "wake"], "both under their alert"


async def test_the_operator_door_is_signed_and_says_so_when_it_is_not(pipe: Any) -> None:
    body = json.dumps(_hand_over()).encode()
    unsigned = await pipe.post("/hook/operator", content=body, headers={"Content-Type": "application/json"})
    assert unsigned.status_code == 401, "a door a credential outside the pipe opens is not left open"
    wrong = await pipe.post("/hook/operator", content=body, headers=_signed(body, "another-secret"))
    assert wrong.status_code == 401
    stale = await pipe.post("/hook/operator", content=body, headers=_signed(body, at=int(time.time()) - 3600))
    assert stale.status_code == 401, "a captured hand-over is not replayed an hour later"
    recent = (await pipe.get("/status?limit=50")).json()
    assert recent["recent"] == [], "nothing reached the ledger"


def test_the_stack_shares_the_operator_secret_and_the_pipes_keys_between_the_two_services() -> None:
    """Signed on one side and verified on the other with a different value is a
    401 on every hand-over, from a stack where every container looks healthy."""
    text = COMPOSE.read_text(encoding="utf-8")
    compose = yaml.safe_load(text)["services"]
    relay_env, door_env = compose["hookrelay"]["environment"], compose["hookstack"]["environment"]

    def resolved(env: dict[str, Any], name: str) -> str:
        match = re.fullmatch(r"\$\{(\w+):-([^}]*)\}", str(env.get(name) or ""))
        return match.group(2) if match else str(env.get(name) or "")

    signed = resolved(door_env, "HOOKSTACK_SIGNAL_SECRET")
    assert signed and signed == resolved(relay_env, "HOOKSTACK_SIGNAL_SECRET")
    config = STACK_CONFIG.read_text(encoding="utf-8")
    block = config.split("name: operator", 1)[1].split("- name:", 1)[0]
    assert "secret: ${HOOKSTACK_SIGNAL_SECRET}" in block, (
        "the operator door verifies with the value the door signs with"
    )
    assert 'correlation_id: "{meta.correlation_id}"' in block and 'title: "{meta.alert_name}"' in block

    # The pipe's own keys: without an admin key the pipe has no write-down door,
    # and every press the door writes down for the board is lost.
    assert resolved(door_env, "HOOKSTACK_RELAY_ADMIN_TOKEN") == resolved(relay_env, "HOOKRELAY_ADMIN_TOKEN")
    assert resolved(relay_env, "HOOKRELAY_ADMIN_TOKEN"), "a default, so the demo stack has the door at all"
    assert resolved(door_env, "HOOKSTACK_RELAY_READ_TOKEN") == resolved(relay_env, "HOOKRELAY_READ_TOKEN")
    routes = yaml.safe_load(config)["routes"]
    out = next(route for route in routes if route["source"] == "operator")
    assert out["stop"] is True and out["send_to"] == ["ops-feishu", "ops-dingtalk"]
    assert out["priority"] > 0, "above to-brain, whose source is everything"
