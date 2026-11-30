"""The leash page: one address a person opens to see who may act and what was done — and to hold it.

What is held here is what the page must never show or send (a token, a hash, a
script, the key itself) and that what it does show is escaped: the words on it
come from alerts, reports and services, none of which are trusted. Its two
forms carry a seal of this process in place of the key.
"""

from __future__ import annotations

import re
from typing import Any

from hookstack.catalogue import GRANTS

TOKEN = re.compile(r"hka_[0-9a-f]{8}")
ADMIN = {"X-Admin-Token": "leash-key"}


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_a_person_with_the_leash_key_sees_every_agent_and_its_grants(rig: Any) -> None:
    await rig.agent("night-shift", role="responder")
    await rig.agent("careful", shadow=True, grants={"approve": "shadow"})
    revoked = await rig.client.post("/v1/agents/night-shift/revoke", headers=ADMIN)
    assert revoked.status_code == 200, revoked.text

    page = await rig.client.get("/", headers=ADMIN)
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    html = page.text
    assert "Agents, and what each may do" in html
    assert "You are <span class=mono>operator:on-call</span>" in html
    assert "<td><span class=mono>night-shift</span> · <span class=bad>revoked</span></td><td>responder</td>" in html
    assert "<td><span class=mono>careful</span></td><td>operator · starts in shadow</td>" in html
    assert '<span class="pill enforce">silence · enforce</span>' in html
    assert '<span class="pill shadow">approve · shadow</span>' in html
    assert '<span class="pill off">memory · off</span>' in html, "a grant that is off is shown, not hidden"
    assert html.count("by operator:on-call") == 2, "who made each one is on the page"
    assert "<h2>The leash</h2>" not in html, "the admin is not told what they are holding"

    # Nobody made yet: the page says how, rather than showing an empty table.
    assert "No agent has been made." in await _empty_page()


async def _empty_page() -> str:
    import tempfile

    import httpx

    from hookstack.app import create_app
    from hookstack.settings import Settings
    from hookstack.stack import Stack
    from hookstack.store import Store

    settings = Settings(db_path=tempfile.mkdtemp() + "/d.db", admin_token="leash-key")
    app = create_app(settings, store=Store(settings.db_path), stack=Stack(settings))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://door") as client,
    ):
        return (await client.get("/", headers=ADMIN)).text


async def test_an_agent_sees_the_queue_and_its_own_record_and_no_agents(rig: Any) -> None:
    token = await rig.agent("night-shift")
    other = await rig.agent("other")
    proposal = rig.node.park_proposal("probe:inbound:12")
    await rig.call(other, "silence", {"source": "nowhere", "reason": "theirs"})

    async def page_of(headers: dict[str, str]) -> str:
        answer = await rig.client.get("/", headers=headers)
        assert answer.status_code == 200, answer.text
        return answer.text

    html = await page_of(_bearer(token))
    assert "You are <span class=mono>agent:night-shift</span>" in html
    assert "Making, revoking and granting agents needs a person with the admin key." in html
    assert "agent:other" not in html and "nowhere" not in html, "one agent's record is not shown to another"
    assert "a procedure is parked, waiting to be approved or refused" in html
    assert f"<span class=mono>proposal_waiting:probe:{proposal}</span>" in html
    assert "Nothing is waiting." not in html

    await rig.call(token, "approve", {"node": "probe", "proposal": proposal, "reason": "mine"})
    html = await page_of(_bearer(token))
    assert f"proposal_waiting:probe:{proposal}" not in html, "settled, so no longer waiting"
    assert (
        '<td><span class="mono who">agent:night-shift</span></td><td>approve</td><td><span class=ok>acted</span></td>'
        in html
    ), "who did it is on the page, on one line, under its own name"
    assert "<th>when · " in html and html.count("<th>when") == html.count("<th>when · "), "a time column names its zone"
    assert token not in html and not TOKEN.search(html), "no token, in any form"

    # A person holding the leash key sees everyone's.
    everyones = (await rig.client.get("/", headers=ADMIN)).text
    assert "agent:other" in everyones and "agent:night-shift" in everyones and "nowhere" in everyones
    assert token not in everyones and other not in everyones


async def test_what_the_page_shows_from_the_stack_is_escaped_and_carries_no_script(rig: Any) -> None:
    token = await rig.agent("night-shift")
    await rig.call(token, "approve", {"node": "probe", "proposal": "<b>x</b>", "reason": "<script>alert(1)</script>"})

    html = (await rig.client.get("/", headers=_bearer(token))).text
    # The node's words and the caller's own, both from outside the page.
    assert "&lt;b&gt;x&lt;/b&gt;" in html, "what a service said is escaped"
    assert "<script>alert(1)</script>" not in html and "<script" not in html
    assert "<form" not in html, "read-only: nothing here can post"
    assert "lang=en><head><meta charset=utf-8>" in html
    assert "<meta name=viewport content='width=device-width,initial-scale=1'>" in html
    assert "class=>" not in html, "no empty attribute"


async def test_the_page_says_when_a_service_was_not_read(rig: Any) -> None:
    token = await rig.agent("night-shift")
    rig.family.hosts.pop("judge")
    try:
        html = (await rig.client.get("/", headers=_bearer(token))).text
    finally:
        rig.family.hosts["judge"] = rig.judge.app
    assert '<p class="bad mono">not read — judge: unreachable' in html
    assert "Nothing is waiting on the services that answered." in html
    assert "Nothing is waiting.</p>" not in html, "an unread queue is not an empty one"


async def test_the_page_asks_for_a_credential_like_every_other_door(tmp_path: Any) -> None:
    import httpx

    from hookstack.app import create_app
    from hookstack.settings import Settings
    from hookstack.stack import Stack
    from hookstack.store import Store

    settings = Settings(db_path=str(tmp_path / "d.db"), read_token="reader", admin_token="leash-key")
    app = create_app(settings, store=Store(settings.db_path), stack=Stack(settings))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://door") as client,
    ):
        assert (await client.get("/")).status_code == 401
        reader = await client.get("/", headers={"X-Read-Token": "reader"})
        assert reader.status_code == 200 and "operator:reader" in reader.text
        assert "Agents, and what each may do" not in reader.text
        nobody = await client.get("/", headers={"Authorization": "Bearer nope"})
        assert nobody.status_code == 401


async def test_the_page_takes_the_key_from_the_browser_prompt_and_from_nothing_else(tmp_path: Any) -> None:
    """A browser cannot put a header on a navigation. Its own prompt is how a
    person's key reaches this one page — and no other route reads that envelope."""
    import httpx

    from hookstack.app import create_app
    from hookstack.settings import Settings
    from hookstack.stack import Stack
    from hookstack.store import Store

    # A read key too, so that a read refused below is refused for want of a
    # credential — not open, as the reads are on a door with no read key.
    settings = Settings(db_path=str(tmp_path / "d.db"), read_token="reader", admin_token="leash-key")
    app = create_app(settings, store=Store(settings.db_path), stack=Stack(settings))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://door") as client,
    ):
        asked = await client.get("/")
        assert asked.status_code == 401, "a browser is shown its prompt, not a page that cannot work"
        assert asked.headers["www-authenticate"] == 'Basic realm="hookstack", charset="UTF-8"'
        assert "any name, and the key as the password" in asked.text
        assert "<form" not in asked.text and "leash-key" not in asked.text, "the key is never on a page"

        typed = await client.get("/", auth=("dana", "leash-key"))
        assert typed.status_code == 200 and "Agents, and what each may do" in typed.text
        assert typed.headers.get("www-authenticate") is None
        assert "operator:on-call" in typed.text

        wrong = await client.get("/", auth=("dana", "nope"))
        assert wrong.status_code == 401 and wrong.headers["www-authenticate"].startswith("Basic"), "asked again"
        malformed = await client.get("/", headers={"Authorization": "Basic not-base64!"})
        assert malformed.status_code == 401

        # The browser's envelope opens the page, and nothing else: an operation
        # wants the key in a header like every client sends it.
        for path, method in (("/v1/agents", "GET"), ("/v1/ops/list_actions", "POST")):
            answer = await client.request(method, path, auth=("dana", "leash-key"), json={"arguments": {}})
            assert answer.status_code == 401, (path, answer.status_code)
        by_header = await client.get("/v1/agents", headers={"X-Admin-Token": "leash-key"})
        assert by_header.status_code == 200

        # A door with no leash key has nothing to ask for.
        bare = Settings(db_path=str(tmp_path / "bare.db"))
        other = create_app(bare, store=Store(bare.db_path), stack=Stack(bare))
        async with (
            other.router.lifespan_context(other),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=other), base_url="http://door") as client2,
        ):
            open_page = await client2.get("/")
            assert (
                open_page.status_code == 200 and "Making, revoking and granting agents needs a person" in open_page.text
            )


async def test_the_page_holds_the_leash_with_a_seal_and_never_the_key(rig: Any) -> None:
    """A person with no terminal — on a phone — reads the record and stops the
    agent on the same page. The forms carry a seal of this process, not the key:
    another site cannot read it, so cannot make a visitor's browser post it."""
    token = await rig.agent("night-shift", shadow=True)
    other = await rig.agent("other", shadow=True)
    html = (await rig.client.get("/", headers=ADMIN)).text
    seal = re.search(r'name=csrf value="([^"]+)"', html)
    assert seal and html.count(f'name=csrf value="{seal.group(1)}"') == 2, "one form to move a grant, one to stop"
    assert "leash-key" not in html and token not in html and "<script" not in html
    assert "<option>rule</option>" in html and "<option>enforce</option>" in html
    assert "Making an agent, and reissuing a lost token, stay on the command line" in html

    def form(move: str, **fields: str) -> dict[str, str]:
        return {"csrf": seal.group(1), "agent": "night-shift", "move": move, **fields}

    # One grant to one rung, from the page: the browser comes back empty-handed,
    # so a refresh posts nothing twice.
    moved = await rig.client.post(
        "/", data=form("grant", grant="rule", mode="enforce"), headers=ADMIN, follow_redirects=False
    )
    assert moved.status_code == 303 and moved.headers["location"] == "/"
    assert (await rig.read(token, "whoami"))["grants"] == {
        grant: "enforce" if grant == "rule" else "off" if grant in ("memory", "route", "hold", "report") else "shadow"
        for grant in GRANTS
    }
    (line, *_) = (await rig.client.get("/v1/agents", headers=ADMIN)).json()["leash"]
    assert (line["action"], line["by"]) == ("grant", "operator:on-call")
    assert line["detail"] == {"grant": "rule", "mode": "enforce"}

    # What the page will not do is said on the page, with the record still around it.
    for body, told in (
        (form("grant", grant="rule", mode="higher"), "no such move"),
        (form("make", name="intruder"), "no such move"),
        (form("revoke", agent="retired"), "no live agent called"),
    ):
        refused = await rig.client.post("/", data=body, headers=ADMIN)
        assert refused.status_code == 400 and f"<p class=bad>{told}" in refused.text, refused.text[-300:]
    assert (await rig.read(other, "whoami"))["actor"] == "agent:other", "another agent was moved"

    # A post without this process's seal moves nothing — from another site, or another door's page.
    for forged in ({"agent": "night-shift", "move": "revoke"}, {**form("revoke"), "csrf": "forged"}):
        assert (await rig.client.post("/", data=forged, headers=ADMIN)).status_code == 400
    assert (await rig.read(token, "whoami"))["actor"] == "agent:night-shift"

    # And only a person holding the leash key may post at all.
    assert (await rig.client.post("/", data=form("revoke"), headers=_bearer(other))).status_code == 403
    # With nothing at all: asked for the key where a read key is set, refused
    # where the reads are open and the caller is the anonymous reader.
    bare = await rig.client.post("/", data=form("grant", grant="rule", mode="off"))
    assert bare.status_code == 403 and "admin key" in bare.text

    # The emergency stop.
    stopped = await rig.client.post("/", data=form("revoke"), headers=ADMIN, follow_redirects=False)
    assert stopped.status_code == 303
    assert (await rig.client.get("/v1/ops/whoami", headers=_bearer(token))).status_code == 401
    after = (await rig.client.get("/", headers=ADMIN)).text
    assert (
        "night-shift</span> · <span class=bad>revoked" in after
        and "<option>other</option><option>night-shift" not in after
    )
