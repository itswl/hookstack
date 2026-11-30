"""A change to the routing, proposed by an agent and applied only by a person's press.

`PUT /config` takes the whole file from whoever holds the admin key, and the
operator's door (hookstack/) deliberately does not offer it: it can rewrite
where every alert goes. What the door offers instead is ONE replacement, filed
here, shown to people as a card, and applied by the press of a button this
pipe signed — bound to the digest of the config with exactly that change in
it, the way an approval is bound to the procedure that was read.

The card is the door's own (`hookstack/signals.py`, loaded by path: standard
library only, so nothing of the door is installed here), pushed through the
real pipeline to a real delivery, and the press is the token that delivery
carried. Each half alone would prove only that it agrees with itself.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from hookrelay import actions
from hookrelay.app import create_app
from hookrelay.delivery import process_due

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("door_signals_for_routing", ROOT / "hookstack/hookstack/signals.py")
signals = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(signals)

ADMIN = {"X-Admin-Token": "admin-t"}
# A door no route matches: the fault an agent working the queue finds, and the
# one a proposal is for. `ops` is where people read; `inbound` reaches nobody.
CONFIG = """# where every alert goes
sources:
  - name: inbound
    secret: ""
    title: "{title}"
  - name: operator
    secret: ""
    title: "{meta.alert_name}"
    body: "{analysis.summary}"
channels:
  - name: ops
    type: bridge
    url: https://chat.example/hook
    options: {payload: processed}
routes:
  - name: operator-out
    source: operator
    send_to: [ops]
    stop: true
card_actions:
  config: {}
"""
FIND = "    stop: true\n"
ROUTE = "    stop: true\n  - name: inbound-out\n    source: inbound\n    send_to: [ops]\n"
SAMPLE = {"source": "inbound", "payload": {"title": "disk 94%"}}


@pytest.fixture
async def pipe(settings: Any, tmp_path: Path) -> Any:
    """A pipe that loads its config from a file it can write, and signs buttons."""
    config = tmp_path / "config.yaml"
    config.write_text(CONFIG, encoding="utf-8")
    served = dataclasses.replace(settings, config_path=str(config), action_secret="card-s3cret", read_token="")
    app = create_app(settings=served)
    async with (
        httpx.ASGITransport(app=app) as transport,
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://t") as client,
    ):
        client.app, client.config, client.settings = app, config, served  # type: ignore[attr-defined]
        yield client


async def _propose(pipe: Any, **changes: Any) -> httpx.Response:
    body = {"find": FIND, "replace": ROUTE, "by": "agent:night-shift", "reason": "inbound reaches nobody", **changes}
    return await pipe.post("/config/proposals", json=body, headers=ADMIN)


async def _card_buttons(pipe: Any, filed: dict[str, Any]) -> dict[str, str]:
    """The door's card for a filed proposal, through the real pipeline: handed in
    at the `operator` door, delivered to the chat, and read as the chat got it."""
    card = signals.route_proposal("agent:night-shift", filed=filed, why="inbound reaches nobody")
    handed = await pipe.post("/hook/operator", json=card)
    assert handed.status_code == 200 and handed.json()["outcome"] == "routed", handed.text
    sent: list[dict[str, Any]] = []

    def chat(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(chat)) as outbound:
        app = pipe.app
        assert await process_due(app.state.store, app.state.config, pipe.settings, outbound, time.time()) == 1
    (delivered,) = sent
    assert "disk" not in delivered["card"]["summary"], "the card is about the config, never about an alert"
    assert filed["diff"] in delivered["card"]["summary"], "what a person reads is the pipe's own diff, whole"
    return {button["text"]: button["value"]["hookrelay_action"] for button in delivered["card"].get("actions") or []}


async def _press(pipe: Any, token: str, who: str = "ou_dana") -> dict[str, Any]:
    pressed = await pipe.post("/card-action", json={"action": {"value": {"hookrelay_action": token}}, "open_id": who})
    assert pressed.status_code == 200, pressed.text
    return dict(pressed.json())


async def test_a_dry_run_says_what_the_change_would_do_and_keeps_nothing(pipe: Any) -> None:
    answer = (await _propose(pipe, dry_run=True, sample=SAMPLE)).json()
    assert answer["dry_run"] is True and "id" not in answer
    assert answer["changes"] == 3 and "+  - name: inbound-out" in answer["diff"]
    assert answer["sample"] == {
        "source": "inbound",
        "before": {"outcome": "skipped", "skip_code": "no_route"},
        "after": {"outcome": "routed", "channels": ["ops"]},
    }
    assert answer["appliable"] is True and "inbound-out" in answer["summary"]["routes"]
    assert (await pipe.get("/config/proposals", headers=ADMIN)).json() == {"proposals": []}
    assert pipe.config.read_text() == CONFIG, "a dry run reads the file and nothing else"
    # And the argument for a door the config does not have yet is that it has none.
    absent = (await _propose(pipe, dry_run=True, sample={"source": "nope", "payload": {}})).json()
    assert absent["sample"]["before"] == absent["sample"]["after"] == {"outcome": "no such door"}


async def test_a_person_applies_exactly_what_the_card_showed_and_puts_it_back(pipe: Any) -> None:
    filed = (await _propose(pipe, sample=SAMPLE)).json()
    assert filed["id"] == 1 and filed["already"] is False
    assert pipe.config.read_text() == CONFIG, "filing a proposal applies nothing"
    assert "inbound-out" not in [route.name for route in pipe.app.state.config.routes]

    buttons = await _card_buttons(pipe, filed)
    assert list(buttons) == ["Apply", "Put it back"]
    claims = actions.verify("card-s3cret", buttons["Apply"], now=time.time())
    assert claims["k"] == "config" and claims["p"] == {"proposal": 1, "digest": filed["digest"], "move": "apply"}

    # Putting back what was never applied does nothing, says so — and spends
    # nothing: the same button has to work once there is something to put back.
    early = await _press(pipe, buttons["Put it back"])
    assert early["outcome"] == "not done: proposal #1 is proposed"
    assert await pipe.app.state.store.recent_actions() == []

    applied = await _press(pipe, buttons["Apply"])
    assert applied["outcome"] == "applied proposal #1: the pipe is serving it now"
    assert pipe.config.read_text() == CONFIG.replace(FIND, ROUTE), "the file is the config with exactly that change"
    assert "inbound-out" in [route.name for route in pipe.app.state.config.routes], "and it is served at once"
    routed = await pipe.post("/hook/inbound", json={"title": "disk 94%"})
    assert routed.json()["outcome"] == "routed" and routed.json()["channels"] == ["ops"]
    (row,) = (await pipe.get("/config/proposals", headers=ADMIN)).json()["proposals"]
    assert (row["status"], row["decided_by"], row["proposed_by"]) == ("applied", "ou_dana", "agent:night-shift")
    # The press is on the record as a person's, with what it did.
    (pressed,) = await pipe.app.state.store.recent_actions()
    assert (pressed["kind"], pressed["actor"]) == ("config", "ou_dana")
    assert pressed["outcome"].startswith("applied proposal #1")
    assert (await _press(pipe, buttons["Apply"]))["outcome"] == "not done: proposal #1 is applied"

    # One more press, the other button of the same card: the file is back, byte for byte.
    back = await _press(pipe, buttons["Put it back"], "ou_eli")
    assert back["outcome"] == "put back: the config is as it was before proposal #1"
    assert pipe.config.read_text() == CONFIG
    assert "inbound-out" not in [route.name for route in pipe.app.state.config.routes]
    assert (await _press(pipe, buttons["Put it back"]))["outcome"] == "not done: proposal #1 is put back"
    assert len(await pipe.app.state.store.recent_actions()) == 2, "two presses acted, and each button acted once"

    # A person's word on it stands: the same change is not proposed over it,
    # and the same proposal filed twice while it waits is one proposal.
    refused = await _propose(pipe)
    assert refused.status_code == 409 and "put back by ou_eli" in refused.json()["detail"]
    renamed = ROUTE.replace("inbound-out", "inbound-to-ops")
    other = (await _propose(pipe, replace=renamed)).json()
    assert other["id"] == 2 and (await _propose(pipe, replace=renamed)).json() == {**other, "already": True}


async def test_a_config_edited_since_is_left_as_that_edit_made_it(pipe: Any) -> None:
    """The press applies the config AS IT STOOD when the change was read, with the
    change in it — or nothing. A hand edit in between is a person's word, and a
    proposal is never applied over one."""
    filed = (await _propose(pipe)).json()
    buttons = await _card_buttons(pipe, filed)
    edited = CONFIG.replace("# where every alert goes", "# where every alert goes, edited by hand")
    pipe.config.write_text(edited)

    answer = await _press(pipe, buttons["Apply"])
    assert answer["outcome"] == (
        "not done: the config was edited after proposal #1 was made, and is left as that edit made it"
    )
    assert pipe.config.read_text() == edited
    assert (await pipe.get("/config/proposals", headers=ADMIN)).json()["proposals"][0]["status"] == "proposed"

    # Applied, then edited: putting back would undo the edit too, so it does not.
    pipe.config.write_text(CONFIG)
    filed = (await _propose(pipe, replace=ROUTE.replace("inbound-out", "second"))).json()
    buttons = await _card_buttons(pipe, filed)
    assert (await _press(pipe, buttons["Apply"]))["outcome"].startswith("applied proposal #2")
    later = pipe.config.read_text() + "# a note somebody added\n"
    pipe.config.write_text(later)
    assert (await _press(pipe, buttons["Put it back"]))["outcome"] == (
        "not done: the config was edited after proposal #2 was applied, and is left as that edit made it"
    )
    assert pipe.config.read_text() == later


async def test_a_card_that_names_another_digest_applies_nothing(pipe: Any) -> None:
    """The token is the pipe's, so it cannot be forged — but a card minted for
    one text must not apply another, whatever declared it."""
    filed = (await _propose(pipe)).json()
    for params in (
        {"proposal": filed["id"], "digest": "0" * 64, "move": "apply"},
        {"proposal": 99, "digest": filed["digest"], "move": "apply"},
        {"digest": filed["digest"]},
    ):
        token = actions.mint(
            "card-s3cret", kind="config", event_id=1, correlation_id="", params=params, now=time.time()
        )
        assert (await _press(pipe, token))["outcome"] == "not done: this card is about no proposal this pipe holds"
    assert pipe.config.read_text() == CONFIG


async def test_what_a_proposal_may_not_be(pipe: Any) -> None:
    for changes, said in (
        ({"find": "no such line"}, "matches 0"),
        ({"find": '    secret: ""\n'}, "matches 2"),
        ({"find": ""}, "matches 0"),
        ({"by": ""}, "by is required"),
        ({"replace": FIND + "  - name: broken\n    source: inbound\n    send_to: [nowhere]\n"}, "ConfigError"),
        ({"replace": FIND + "".join(f"  # line {n}\n" for n in range(40))}, "too large to read on a card"),
        # A secret written out is masked by this door: a card could not show it.
        ({"find": '    title: "{title}"\n', "replace": '    title: "{title}"\n    secret: hunter2\n'}, "secret"),
        ({"replace": FIND}, "this changes nothing"),
    ):
        refused = await _propose(pipe, **changes)
        assert refused.status_code == 400 and said in refused.json()["detail"], (changes, refused.text)
    assert (await pipe.post("/config/proposals", json={}, headers={"X-Admin-Token": "wrong"})).status_code == 403
    assert (await pipe.get("/config/proposals")).status_code == 403
    assert (await pipe.post("/config/proposals", content=b"[1]", headers=ADMIN)).status_code == 400
    assert (await pipe.get("/config/proposals", headers=ADMIN)).json() == {"proposals": []}


async def test_a_secret_written_out_is_not_something_a_proposal_reaches_into(pipe: Any) -> None:
    """`GET /config` masks an inline secret, so a diff of what this door shows
    would read as no change at all while the press rewrote a credential."""
    inline = CONFIG.replace('secret: ""\n    title: "{title}"', 'secret: hunter2\n    title: "{title}"')
    pipe.config.write_text(inline)
    for find, put in (("hunter2", "hunter3"), ("    secret: hunter2\n", '    secret: ""\n')):
        refused = await _propose(pipe, find=find, replace=put)
        assert refused.status_code == 400 and "secret" in refused.json()["detail"], refused.text
    # The rest of that file is still open to one, and the diff never shows the value.
    filed = (await _propose(pipe)).json()
    assert filed["id"] == 1 and "hunter2" not in filed["diff"]


async def test_a_proposal_does_not_outlive_the_ledger_around_it(pipe: Any) -> None:
    """A proposal holds two pieces of the config file. The retention sweep
    reaches it like every other record class: past the cutoff its buttons have
    long expired, and it is a copy of file contents with nothing to act on it."""
    assert (await _propose(pipe)).json()["id"] == 1
    store = pipe.app.state.store
    now = time.time()
    assert (await store.purge_older_than(now - 3600, now))["proposals"] == 0, "a young proposal was swept"
    assert len((await pipe.get("/config/proposals", headers=ADMIN)).json()["proposals"]) == 1
    assert (await store.purge_older_than(now + 1, now))["proposals"] == 1
    assert (await pipe.get("/config/proposals", headers=ADMIN)).json() == {"proposals": []}


async def test_where_the_pipe_cannot_apply_one_the_card_carries_no_button(pipe: Any, monkeypatch: Any) -> None:
    """Every compose in this family mounts the config read-only. A proposal is
    still worth filing there — the finding arrives as an exact diff — and the
    card says a person edits the file, instead of offering a button that fails."""
    import os

    real = os.access
    monkeypatch.setattr(os, "access", lambda path, mode: False if str(path) == str(pipe.config) else real(path, mode))
    filed = (await _propose(pipe)).json()
    assert filed["appliable"] is False
    card = signals.route_proposal("agent:night-shift", filed=filed, why="inbound reaches nobody")
    assert "actions" not in card and "mounted read-only" in card["analysis"]["summary"]
    monkeypatch.undo()
    # One file bound into a container opens for writing and cannot be renamed
    # over: no button there either, where the press would only find that out.
    mounted = os.path.ismount
    monkeypatch.setattr(os.path, "ismount", lambda path: str(path) == str(pipe.config) or mounted(path))
    assert (await _propose(pipe, dry_run=True)).json()["appliable"] is False
    monkeypatch.undo()
    assert (await _propose(pipe, dry_run=True)).json()["appliable"] is True

    # And a button minted while it could, pressed after the mount changed, says why.
    filed = (await _propose(pipe, replace=ROUTE.replace("inbound-out", "later"))).json()
    buttons = await _card_buttons(pipe, filed)

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise OSError(30, "Read-only file system")

    monkeypatch.setattr("hookrelay.app.tempfile.mkstemp", refuse)
    answer = await _press(pipe, buttons["Apply"])
    assert answer["outcome"].startswith("not done: the config file cannot be written here (Read-only file system)")
    assert pipe.config.read_text() == CONFIG
    (row,) = [r for r in (await pipe.get("/config/proposals", headers=ADMIN)).json()["proposals"] if r["id"] == 2]
    assert row["status"] == "proposed", "a press that wrote nothing decided nothing"


async def test_a_deployment_that_does_not_offer_the_kind_gets_no_button_and_takes_no_press(
    settings: Any, tmp_path: Path
) -> None:
    """Off unless configured, like every card action: a pipe whose config names
    no `config` kind signs no such button and refuses such a press."""
    config = tmp_path / "config.yaml"
    config.write_text(CONFIG.replace("card_actions:\n  config: {}\n", ""), encoding="utf-8")
    served = dataclasses.replace(settings, config_path=str(config), action_secret="card-s3cret", read_token="")
    app = create_app(settings=served)
    async with (
        httpx.ASGITransport(app=app) as transport,
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://t") as client,
    ):
        filed = (
            await client.post(
                "/config/proposals", json={"find": FIND, "replace": ROUTE, "by": "agent:night-shift"}, headers=ADMIN
            )
        ).json()
        assert filed["id"] == 1 and filed["appliable"] is False
        token = actions.mint(
            "card-s3cret",
            kind="config",
            event_id=1,
            correlation_id="",
            params={"proposal": 1, "digest": filed["digest"], "move": "apply"},
            now=time.time(),
        )
        pressed = await client.post("/card-action", json={"action": {"value": {"hookrelay_action": token}}})
        assert pressed.status_code == 409 and "no longer offered" in pressed.text
        assert config.read_text() == CONFIG.replace("card_actions:\n  config: {}\n", "")
