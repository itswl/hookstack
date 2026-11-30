"""Calls to the three services, in one place.

The door holds what each service would otherwise ask its caller for — the
pipe's admin key, the judge's token, each node's console token — and makes
every call itself. That is the whole of the federation: an agent never sees a
service's token, and a service never sees an agent.

Two things this does not do. It does not retry: the services are neighbours on
one network and a call either answers or something is broken that a retry
would hide. And it does not trust the environment's proxy settings: a
HTTP_PROXY handed to this container would route the door's own calls to its
own services through an allowlist that has no reason to name them.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from typing import Any

import httpx

from hookstack.settings import Settings

READ = "read"
ADMIN = "admin"

# What changes WHICH door a path opens. The HTTP client resolves a `..` step and
# cuts a path at `?` or `#` before it sends, so a name carrying one arrives at
# another route with this door's key: `../agents/reviewer`, given as a runbook
# to delete, was the node's role of that name. Nothing this door writes into a
# path needs any of them — a query travels as `params` — so such a path is not
# sent. `%` and the backslash are a step some server would decode into one.
_STEERS = re.compile(r"[?#%\\\x00-\x1f\x7f]|(?:^|/)\.{1,2}(?=/|$)")


class Far(Exception):
    """A service answered, and not with what was hoped for.

    `status` 0 means it did not answer at all. `detail` is the service's own
    reason wherever it gave one, because that sentence is what an operator — or
    an agent deciding whether to hand the item over — needs to read.
    """

    def __init__(self, service: str, status: int, detail: str) -> None:
        super().__init__(f"{service}: {detail}" if status == 0 else f"{service} answered {status}: {detail}")
        self.service = service
        self.status = status
        self.detail = detail


def sign(secret: str, body: bytes, *, now: float | None = None) -> dict[str, str]:
    """The family's wire signature: HMAC-SHA256 over "{timestamp}.{body}".
    Empty when unsigned — the pipe's own convention for a private network."""
    if not secret:
        return {}
    stamp = str(int(time.time() if now is None else now))
    digest = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return {"X-Hook-Timestamp": stamp, "X-Hook-Signature": digest}


class Stack:
    """One method per verb, over every service the door is told about."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._settings = settings
        # `transport` exists for the tests, which stand the three services up
        # in-process behind one client; a deployment passes none.
        self._client = httpx.AsyncClient(timeout=settings.timeout_seconds, trust_env=False, transport=transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    def knows(self, service: str) -> bool:
        # The judge is a service only where there is one. A deployment that
        # routes with no brain behind the pipe names none (an empty
        # HOOKSTACK_JUDGE_URL), and a judge nobody runs is then not read, not
        # offered and not a standing "unreachable" in every queue.
        if service == "judge":
            return bool(self._settings.judge_url)
        return service == "relay" or service in self._settings.nodes

    def nodes(self) -> list[str]:
        return list(self._settings.nodes)

    def services(self) -> list[str]:
        return ["relay", *(["judge"] if self.knows("judge") else []), *self._settings.nodes]

    def base(self, service: str) -> str:
        if service == "relay":
            return self._settings.relay_url
        known = self._settings.judge_url if service == "judge" else self._settings.nodes.get(service)
        if not known:
            raise Far(service, 0, "this door is not told about that service")
        return known

    def headers(self, service: str, *, level: str = READ) -> dict[str, str]:
        """The credential a service's door asks for; none when it has none."""
        if service == "relay":
            token = self._settings.relay_admin_token if level == ADMIN else self._settings.relay_read_token
            if token:
                return {"X-Admin-Token" if level == ADMIN else "X-Read-Token": token}
            return {}
        if service == "judge":
            return {"X-Read-Token": self._settings.judge_read_token} if self._settings.judge_read_token else {}
        token = self._settings.node_tokens.get(service, "")
        return {"Authorization": f"Bearer {token}"} if token else {}

    async def _call(self, method: str, service: str, path: str, **kw: Any) -> Any:
        if _STEERS.search(path):
            # A 400, as a service's own would be: the caller's argument, refused.
            raise Far(service, 400, "not sent: a name given here would have made this a call to another door")
        try:
            answer = await self._client.request(method, self.base(service) + path, **kw)
        except httpx.HTTPError as exc:
            raise Far(service, 0, f"unreachable ({type(exc).__name__})") from exc
        if answer.status_code >= 400:
            raise Far(service, answer.status_code, _detail(answer))
        if not answer.content:
            return {}
        try:
            return answer.json()
        except ValueError:
            return {"text": answer.text[:4000]}

    async def get(self, service: str, path: str, params: dict[str, Any] | None = None) -> Any:
        return await self._call("GET", service, path, params=params, headers=self.headers(service))

    async def get_admin(self, service: str, path: str, params: dict[str, Any] | None = None) -> Any:
        return await self._call("GET", service, path, params=params, headers=self.headers(service, level=ADMIN))

    async def post(self, service: str, path: str, payload: Any = None, *, admin: bool = False) -> Any:
        """A write door. `admin` is the pipe's own word for its privileged key."""
        headers = self.headers(service, level=ADMIN if admin else READ)
        return await self._call("POST", service, path, json=payload, headers=headers)

    async def put(self, service: str, path: str, payload: Any = None) -> Any:
        return await self._call("PUT", service, path, json=payload, headers=self.headers(service))

    async def delete(self, service: str, path: str) -> Any:
        return await self._call("DELETE", service, path, headers=self.headers(service, level=ADMIN))

    async def signal(self, payload: dict[str, Any]) -> dict[str, Any]:
        """One event in through the pipe's `operator` front door.

        What an agent hands to people travels exactly as anything else that
        needs a person does: in through the pipe, out along its routes, with its
        retries, its dead letters and its ledger row. The door wakes nobody
        itself and names no chat platform.
        """
        url = self._settings.signal_url
        if not url:
            raise Far("relay", 0, "this door has no signal door configured (HOOKSTACK_SIGNAL_URL)")
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            answer = await self._client.post(url, content=body, headers={**sign(self._settings.signal_secret, body)})
        except httpx.HTTPError as exc:
            raise Far("relay", 0, f"the pipe did not take the signal ({type(exc).__name__})") from exc
        if answer.status_code >= 400:
            raise Far("relay", answer.status_code, _detail(answer))
        try:
            return dict(answer.json())
        except ValueError:
            return {}


def _detail(answer: httpx.Response) -> str:
    """The service's reason in its own words, capped for a record row."""
    try:
        parsed = answer.json()
    except ValueError:
        parsed = None
    if isinstance(parsed, dict) and parsed.get("detail"):
        return str(parsed["detail"])[:400]
    return (answer.text or answer.reason_phrase)[:400]
