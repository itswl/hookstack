"""What the door is told, and how it talks to the family.

The settings are operational — addresses, tokens, limits — and are read from
the environment once, at start. Held here: that every knob reads, that a value
that is not a number is the default rather than a crash at start, and that the
one piece of wire protocol the door speaks itself (the signature on what it
hands to people through the pipe) is the family's.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route

from hookstack import __version__
from hookstack.settings import Settings
from hookstack.stack import Far, Stack, sign
from tests.standins import Family

EVERY = (
    "HOOKSTACK_HOST",
    "HOOKSTACK_PORT",
    "HOOKSTACK_DB",
    "HOOKSTACK_READ_TOKEN",
    "HOOKSTACK_ADMIN_TOKEN",
    "HOOKSTACK_RELAY_URL",
    "HOOKSTACK_RELAY_READ_TOKEN",
    "HOOKSTACK_RELAY_ADMIN_TOKEN",
    "HOOKSTACK_JUDGE_URL",
    "HOOKSTACK_JUDGE_READ_TOKEN",
    "HOOKSTACK_NODES",
    "HOOKSTACK_NODE_TOKEN",
    "HOOKSTACK_SIGNAL_URL",
    "HOOKSTACK_SIGNAL_SECRET",
    "HOOKSTACK_BOARD_URL",
    "HOOKSTACK_TAKEN_FOR_MINUTES",
    "HOOKSTACK_ACTION_RATE_PER_MINUTE",
    "HOOKSTACK_RETENTION_DAYS",
    "HOOKSTACK_UNRULED_CAP",
    "HOOKSTACK_MAX_WAIT_SECONDS",
    "HOOKSTACK_POLL_SECONDS",
    "HOOKSTACK_TIMEOUT_SECONDS",
)


@pytest.fixture
def clean(monkeypatch: Any) -> Any:
    for name in EVERY:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_with_nothing_set_the_door_is_a_neighbour_with_no_leash(clean: Any) -> None:
    bare = Settings.load()
    assert (bare.host, bare.port, bare.db_path) == ("127.0.0.1", 8400, "hookstack.db")
    assert bare.read_token == "" and bare.admin_token == "", "reads open, no admin surface, until a person sets a key"
    assert (bare.relay_url, bare.judge_url) == ("http://127.0.0.1:8100", "http://127.0.0.1:8200")
    assert bare.nodes == {} and bare.node_tokens == {}
    assert bare.signal_url == "" and bare.signal_secret == "" and bare.board_url == ""
    assert (bare.taken_for_minutes, bare.action_rate_per_minute, bare.retention_days) == (30, 60, 90)
    assert (bare.unruled_cap, bare.max_wait_seconds, bare.poll_seconds, bare.timeout_seconds) == (5, 60, 2.0, 8.0)


def test_every_knob_is_read_from_the_environment(clean: Any) -> None:
    clean.setenv("HOOKSTACK_HOST", "0.0.0.0")
    clean.setenv("HOOKSTACK_PORT", "9400")
    clean.setenv("HOOKSTACK_DB", "/data/door.db")
    clean.setenv("HOOKSTACK_READ_TOKEN", "reader")
    clean.setenv("HOOKSTACK_ADMIN_TOKEN", "leash")
    clean.setenv("HOOKSTACK_RELAY_URL", "http://relay:8100/")
    clean.setenv("HOOKSTACK_RELAY_READ_TOKEN", "pipe-read")
    clean.setenv("HOOKSTACK_RELAY_ADMIN_TOKEN", "pipe-admin")
    clean.setenv("HOOKSTACK_JUDGE_URL", "http://judge:8200/")
    clean.setenv("HOOKSTACK_JUDGE_READ_TOKEN", "judge-read")
    clean.setenv("HOOKSTACK_NODES", "probe=http://probe:8088, west-1=http://west:8088, , =x, broken")
    clean.setenv("HOOKSTACK_NODE_TOKEN_PROBE", "probe-secret")
    clean.setenv("HOOKSTACK_NODE_TOKEN_WEST_1", "west-secret")
    clean.setenv("HOOKSTACK_SIGNAL_URL", "http://relay:8100/hook/operator/")
    clean.setenv("HOOKSTACK_SIGNAL_SECRET", "operator-secret")
    clean.setenv("HOOKSTACK_BOARD_URL", " http://127.0.0.1:8100/ ")
    clean.setenv("HOOKSTACK_TAKEN_FOR_MINUTES", "10")
    clean.setenv("HOOKSTACK_ACTION_RATE_PER_MINUTE", "6")
    clean.setenv("HOOKSTACK_RETENTION_DAYS", "0")
    clean.setenv("HOOKSTACK_UNRULED_CAP", "50")
    clean.setenv("HOOKSTACK_MAX_WAIT_SECONDS", "5")
    clean.setenv("HOOKSTACK_POLL_SECONDS", "0.75")
    clean.setenv("HOOKSTACK_TIMEOUT_SECONDS", "2.5")

    told = Settings.load()
    assert (told.host, told.port, told.db_path) == ("0.0.0.0", 9400, "/data/door.db")
    assert (told.read_token, told.admin_token) == ("reader", "leash")
    assert (told.relay_url, told.relay_read_token, told.relay_admin_token) == (
        "http://relay:8100",
        "pipe-read",
        "pipe-admin",
    )
    assert (told.judge_url, told.judge_read_token) == ("http://judge:8200", "judge-read")
    assert list(told.nodes) == ["probe", "west-1"], "in the order written; a pair without both halves is dropped"
    assert told.nodes["west-1"] == "http://west:8088"
    assert told.node_tokens == {"probe": "probe-secret", "west-1": "west-secret"}
    assert (told.signal_url, told.signal_secret) == ("http://relay:8100/hook/operator", "operator-secret")
    assert told.board_url == "http://127.0.0.1:8100", "trimmed, and without the trailing slash"
    assert (told.taken_for_minutes, told.action_rate_per_minute, told.retention_days) == (10, 6, 0)
    assert (told.unruled_cap, told.max_wait_seconds, told.poll_seconds, told.timeout_seconds) == (50, 5, 0.75, 2.5)


def test_a_judge_address_set_and_empty_means_there_is_no_judge(clean: Any) -> None:
    """Unset is the neighbour on its default port; set and empty is a deployment
    that has none — a compose file can say the second and only the second."""
    assert Settings.load().judge_url == "http://127.0.0.1:8200"
    clean.setenv("HOOKSTACK_JUDGE_URL", "")
    assert Settings.load().judge_url == ""


def test_one_token_for_every_node_and_ones_own_wins(clean: Any) -> None:
    clean.setenv("HOOKSTACK_NODES", "probe=http://probe, west=http://west")
    clean.setenv("HOOKSTACK_NODE_TOKEN", "shared")
    clean.setenv("HOOKSTACK_NODE_TOKEN_WEST", "wests-own")
    told = Settings.load()
    assert told.node_tokens == {"probe": "shared", "west": "wests-own"}


def test_a_number_that_is_not_one_is_the_default_not_a_crash_at_start(clean: Any) -> None:
    clean.setenv("HOOKSTACK_PORT", "eighty")
    clean.setenv("HOOKSTACK_TAKEN_FOR_MINUTES", "")
    clean.setenv("HOOKSTACK_RETENTION_DAYS", "forever")
    clean.setenv("HOOKSTACK_POLL_SECONDS", "soon")
    clean.setenv("HOOKSTACK_TIMEOUT_SECONDS", "")
    told = Settings.load()
    assert (told.port, told.taken_for_minutes, told.retention_days) == (8400, 30, 90)
    assert (told.poll_seconds, told.timeout_seconds) == (2.0, 8.0)
    # And a poll faster than the door will go is raised to the floor, not honoured.
    clean.setenv("HOOKSTACK_POLL_SECONDS", "0.01")
    assert Settings.load().poll_seconds == 0.5


def test_a_signal_is_signed_the_way_the_pipe_verifies_it(clean: Any) -> None:
    body = b'{"title": "hand-over", "correlation_id": "hr-7"}'
    headers = sign("operator-secret", body, now=1790000000)
    expected = hmac.new(b"operator-secret", b"1790000000." + body, hashlib.sha256).hexdigest()
    assert headers == {"X-Hook-Timestamp": "1790000000", "X-Hook-Signature": expected}
    assert sign("", body) == {}, "an empty secret is the pipe's own convention: unsigned, private network only"
    assert sign("s", b"a", now=5.9) == sign("s", b"a", now=5.1), "the stamp is whole seconds, as the pipe reads it"


async def test_the_door_holds_each_services_own_credential(clean: Any) -> None:
    clean.setenv("HOOKSTACK_RELAY_URL", "http://relay:8100")
    clean.setenv("HOOKSTACK_JUDGE_URL", "http://judge:8200")
    clean.setenv("HOOKSTACK_RELAY_READ_TOKEN", "pipe-read")
    clean.setenv("HOOKSTACK_RELAY_ADMIN_TOKEN", "pipe-admin")
    clean.setenv("HOOKSTACK_JUDGE_READ_TOKEN", "judge-read")
    clean.setenv("HOOKSTACK_NODES", "probe=http://probe, open=http://open")
    clean.setenv("HOOKSTACK_NODE_TOKEN_PROBE", "probe-secret")
    told = Settings.load()
    seen: list[tuple[str, str, dict[str, str]]] = []

    def note(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.host, dict(request.headers)))
        return httpx.Response(200, json={"ok": True})

    stack = Stack(told, transport=_Via(note))
    try:
        assert stack.services() == ["relay", "judge", "probe", "open"]
        assert stack.knows("probe") and not stack.knows("stranger")
        assert stack.base("relay") == "http://relay:8100" and stack.base("probe") == "http://probe"
        assert stack.headers("relay") == {"X-Read-Token": "pipe-read"}
        assert stack.headers("relay", level="admin") == {"X-Admin-Token": "pipe-admin"}
        assert stack.headers("judge") == {"X-Read-Token": "judge-read"}
        assert stack.headers("probe") == {"Authorization": "Bearer probe-secret"}
        assert stack.headers("open") == {}, "a node with no console token is asked for none"
        with pytest.raises(Far) as stranger:
            stack.base("stranger")
        assert "not told about that service" in str(stranger.value)

        await stack.get("probe", "/v1/work")
        await stack.get_admin("relay", "/topology")
        await stack.post("judge", "/judgements/1/label", {"importance": "low"})
        await stack.post("relay", "/actions", {"kind": "silence"}, admin=True)
        await stack.put("probe", "/v1/skills/x", {"content": "#"})
        await stack.delete("relay", "/silences/1")
    finally:
        await stack.aclose()
    assert [(method, host) for method, host, _ in seen] == [
        ("GET", "probe"),
        ("GET", "relay"),
        ("POST", "judge"),
        ("POST", "relay"),
        ("PUT", "probe"),
        ("DELETE", "relay"),
    ]
    assert seen[0][2]["authorization"] == "Bearer probe-secret"
    assert seen[1][2]["x-admin-token"] == "pipe-admin" and "x-read-token" not in seen[1][2]
    assert seen[2][2]["x-read-token"] == "judge-read"
    assert seen[3][2]["x-admin-token"] == "pipe-admin", (
        "the pipe's write doors want its own word for the privileged key"
    )
    assert seen[4][2]["authorization"] == "Bearer probe-secret"
    assert seen[5][2]["x-admin-token"] == "pipe-admin"


async def test_what_a_service_answers_that_is_not_an_answer(clean: Any) -> None:
    told = Settings.load()

    def answering(status: int, content: bytes, content_type: str = "application/json") -> _Via:
        return _Via(lambda request: httpx.Response(status, content=content, headers={"Content-Type": content_type}))

    stack = Stack(told, transport=answering(204, b""))
    assert await stack.get("relay", "/status") == {}, "no body is an empty answer"
    await stack.aclose()

    stack = Stack(told, transport=answering(200, b"not json at all", "text/plain"))
    assert await stack.get("relay", "/status") == {"text": "not json at all"}
    await stack.aclose()

    stack = Stack(told, transport=answering(409, b'{"detail": "already handed off"}'))
    with pytest.raises(Far) as refused:
        await stack.post("relay", "/actions", {})
    assert (refused.value.status, refused.value.detail) == (409, "already handed off")
    assert str(refused.value) == "relay answered 409: already handed off"
    await stack.aclose()

    # The service's own words when it gave none, and capped when it gave too many.
    stack = Stack(told, transport=answering(503, b"", "text/plain"))
    with pytest.raises(Far) as silent:
        await stack.get("relay", "/status")
    assert silent.value.detail == "Service Unavailable"
    await stack.aclose()
    stack = Stack(told, transport=answering(500, b"x" * 900, "text/plain"))
    with pytest.raises(Far) as loud:
        await stack.get("relay", "/status")
    assert len(loud.value.detail) == 400
    await stack.aclose()

    def gone(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    stack = Stack(told, transport=_Via(gone))
    with pytest.raises(Far) as unreachable:
        await stack.get("relay", "/status")
    assert (unreachable.value.status, unreachable.value.detail) == (0, "unreachable (ReadTimeout)")
    assert str(unreachable.value) == "relay: unreachable (ReadTimeout)"
    await stack.aclose()


async def test_what_an_agent_hands_to_people_enters_by_the_pipes_front_door(clean: Any) -> None:
    family = Family()
    told = Settings.load()
    stack = Stack(told, transport=family.transport())
    try:
        with pytest.raises(Far) as unconfigured:
            await stack.signal({"title": "over to you"})
        assert "HOOKSTACK_SIGNAL_URL" in unconfigured.value.detail

        stack._settings = Settings(signal_url="http://relay/hook/operator", signal_secret="operator-secret")
        answered = await stack.signal({"title": "over to you", "correlation_id": "hr-7"})
        assert answered == {"event_id": 901, "outcome": "routed"}
        assert family.relay.signals == [{"title": "over to you", "correlation_id": "hr-7"}]

        # A secret that is not the pipe's: the pipe's own refusal, in its words.
        stack._settings = Settings(signal_url="http://relay/hook/operator", signal_secret="wrong")
        with pytest.raises(Far) as refused:
            await stack.signal({"title": "over to you"})
        assert (refused.value.service, refused.value.status, refused.value.detail) == ("relay", 401, "bad signature")
        assert len(family.relay.signals) == 1, "the pipe let nothing through"

        # A pipe that takes the signal and says nothing at all.
        stack._settings = Settings(signal_url="http://quiet/hook/operator", signal_secret="")

        async def say_nothing(request: Any) -> Response:
            return Response(status_code=202)

        family.hosts["quiet"] = Starlette(routes=[Route("/hook/operator", say_nothing, methods=["POST"])])
        assert await stack.signal({"title": "over to you"}) == {}
    finally:
        await stack.aclose()


class _Via(httpx.AsyncBaseTransport):
    """One plain function as a transport."""

    def __init__(self, answer: Callable[[httpx.Request], httpx.Response]) -> None:
        self._answer = answer

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return self._answer(request)


def test_the_version_is_one_that_names_a_pre_release_of_the_door() -> None:
    assert __version__ == "0.1.0"
