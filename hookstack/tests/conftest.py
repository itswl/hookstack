"""The door with the three services behind it, and callers at each credential."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from hookstack.app import create_app
from hookstack.settings import Settings
from hookstack.stack import Stack
from hookstack.store import Store
from tests.standins import Family

LEASH = "leash-key"


@dataclass
class Rig:
    family: Family
    settings: Settings
    store: Store
    client: httpx.AsyncClient

    @property
    def node(self) -> Any:
        return self.family.node

    @property
    def judge(self) -> Any:
        return self.family.judge

    @property
    def relay(self) -> Any:
        return self.family.relay

    async def agent(
        self,
        name: str = "night-shift",
        *,
        role: str = "operator",
        shadow: bool = False,
        grants: dict[str, str] | None = None,
    ) -> str:
        """Make an agent through the leash and return its token."""
        made = await self.client.post(
            "/v1/agents",
            json={"name": name, "role": role, "shadow": shadow, "grants": grants or {}},
            headers={"X-Admin-Token": LEASH},
        )
        assert made.status_code == 201, made.text
        return str(made.json()["token"])

    async def call(
        self,
        token: str,
        op: str,
        arguments: dict[str, Any] | None = None,
        *,
        dry_run: bool = False,
        actor: str = "",
    ) -> dict[str, Any]:
        """One operation through the HTTP route, as an agent's client would."""
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        if actor:
            headers["X-Actor"] = actor
        answer = await self.client.post(
            f"/v1/ops/{op}", json={"arguments": arguments or {}, "dry_run": dry_run}, headers=headers
        )
        assert answer.status_code == 200, answer.text
        return dict(answer.json())

    async def read(self, token: str, op: str, arguments: dict[str, Any] | None = None) -> Any:
        return (await self.call(token, op, arguments))["result"]

    def settings_for(self, **changes: Any) -> Settings:
        from dataclasses import replace

        return replace(self.settings, **changes)


@pytest.fixture
async def rig(tmp_path: Any) -> Any:
    family = Family()
    settings = Settings(
        host="127.0.0.1",
        port=0,
        db_path=str(tmp_path / "door.db"),
        read_token="",
        admin_token=LEASH,
        relay_url="http://relay",
        relay_read_token=family.relay.read,
        relay_admin_token=family.relay.admin,
        judge_url="http://judge",
        judge_read_token=family.judge.token,
        nodes={"probe": "http://probe"},
        node_tokens={"probe": family.node.token},
        signal_url="http://relay/hook/operator",
        signal_secret=family.relay.secret,
        board_url="http://127.0.0.1:8100/",
        taken_for_minutes=30,
        action_rate_per_minute=60,
        retention_days=90,
        unruled_cap=5,
        max_wait_seconds=60,
        poll_seconds=0.02,
        timeout_seconds=5.0,
    )
    store = Store(settings.db_path)
    stack = Stack(settings, transport=family.transport())
    app = create_app(settings, store=store, stack=stack)
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://door")
    async with app.router.lifespan_context(app), http as client:
        yield Rig(family, settings, store, client)
