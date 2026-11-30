"""A name an operation is given is a name, and never a way to another door.

The door writes each call to a service as a path with the caller's argument
inside it, and the HTTP client resolves a `..` step and cuts a path at `?` or
`#` before it sends. So a runbook called `../agents/reviewer` WAS the node's
role of that name, and deleting the "runbook" deleted the role: a door the
catalogue never offered, opened with a grant that was given for something else.
Found on 2026-11-30 while the door was learning its next operation; nothing
here was reported from use.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from hookstack.stack import Far, Stack
from tests.conftest import LEASH

# What a name must never be able to do: step up, step in place, add a query or
# a fragment, hide a step behind an encoding or a backslash, or break the line.
STEERING = (
    "../agents/reviewer",
    "db/../../agents/reviewer",
    "..",
    ".",
    "db/./latency",
    "probe:inbound:13?",
    "probe:inbound:13?by=operator",
    "probe:inbound:13#",
    "%2e%2e/agents/reviewer",
    "db\\..\\agents",
    "probe:inbound:13\nX-Admin-Token: 1",
)

# And what a name is, on the stack as it runs — each still travels.
NAMES = ("probe:inbound:13", "db/latency", "hr-12", "v1.2", "..a", "a..", "磁盘-告警", "night shift", "a@b")


def _roles(node: Any) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """The real node's role doors (`/v1/agents/{name}`), on the stand-in: a role
    is read with GET and removed with DELETE, exactly as a runbook is."""
    roles = {"reviewer": "You review a remediation before a person reads it."}
    asked: list[tuple[str, str]] = []

    async def role(request: Request) -> Response:
        name = request.path_params["name"]
        asked.append((request.method, request.url.path))
        if name not in roles:
            return JSONResponse({"detail": "agent not found"}, status_code=404)
        if request.method == "DELETE":
            del roles[name]
            return JSONResponse({"deleted": True, "name": name})
        return JSONResponse({"name": name, "content": roles[name], "source": "project"})

    node.app.router.routes.insert(0, Route("/v1/agents/{name}", role, methods=["GET", "DELETE"]))
    return roles, asked


async def test_a_runbook_name_that_walks_out_of_the_library_deletes_nothing(rig: Any) -> None:
    """The chain as it stood: `forget_skill` looks the runbook up, then deletes
    it — and both calls went wherever the name pointed."""
    roles, asked = _roles(rig.node)
    rig.node.skills["db-latency"] = {"content": "# v1", "reviewed": True}
    librarian = await rig.agent("librarian", role="observer", grants={"memory": "enforce"})

    walked = await rig.call(
        librarian, "forget_skill", {"node": "probe", "name": "../agents/reviewer", "reason": "tidying"}
    )
    assert (walked["outcome"], walked["applied"]) == ("refused", False), walked
    assert "not sent" in walked["told"] and walked["service"] == "probe" and walked["unreachable"] is False
    assert roles == {"reviewer": "You review a remediation before a person reads it."}, "the role is gone"
    assert asked == [], "the node was asked about a role: the name had already become a path"
    # It is on the agent's record, where the person holding the leash reads it.
    (row, *_) = (await rig.read(LEASH, "list_actions", {"agent": "librarian"}))["rows"]
    assert (row["operation"], row["outcome"]) == ("forget_skill", "refused"), row
    assert row["target"] == "probe ../agents/reviewer", "the record names what was asked for, as it was written"
    assert "not sent" in row["detail"]["told"] and row["detail"]["status"] == 400

    # The door it was given still opens: a runbook goes, by its name.
    gone = await rig.call(librarian, "forget_skill", {"node": "probe", "name": "db-latency", "reason": "wrong"})
    assert gone["outcome"] == "acted" and "db-latency" not in rig.node.skills


def _recording(seen: list[str]) -> httpx.MockTransport:
    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.raw_path.decode())
        return httpx.Response(200, json={})

    return httpx.MockTransport(answer)


@pytest.mark.parametrize("name", STEERING)
async def test_no_call_is_sent_once_a_name_would_change_its_path(rig: Any, name: str) -> None:
    seen: list[str] = []
    stack = Stack(rig.settings, transport=_recording(seen))
    for call in (
        stack.get("probe", f"/v1/runs/{name}"),
        stack.get_admin("relay", f"/trace/{name}"),
        stack.post("probe", f"/v1/runs/{name}/ruling", {"ruling": "useful"}),
        stack.post("relay", f"/explain/{name}", {}, admin=True),
        stack.put("probe", f"/v1/skills/{name}", {"content": "x"}),
        stack.delete("probe", f"/v1/skills/{name}"),
    ):
        with pytest.raises(Far) as refused:
            await call
        assert refused.value.status == 400 and "not sent" in refused.value.detail
    assert seen == [], f"{name!r} left the door as {seen}"
    await stack.aclose()


@pytest.mark.parametrize("name", NAMES)
async def test_a_name_that_is_only_a_name_still_travels(rig: Any, name: str) -> None:
    seen: list[str] = []
    stack = Stack(rig.settings, transport=_recording(seen))
    await stack.get("probe", f"/v1/runs/{name}")
    await stack.post("probe", f"/v1/runs/{name}/ruling", {"ruling": "useful"})
    assert len(seen) == 2 and seen[0] + "/ruling" == seen[1] and seen[0].startswith("/v1/runs/"), seen
    assert seen[0].count("/") == 3 + name.count("/"), "a name added or lost a step on the way out"
    await stack.aclose()


async def test_a_read_refuses_a_steering_name_as_the_callers_mistake(rig: Any) -> None:
    """A read is not recorded, so its refusal is the answer alone: a 400 with
    the reason, never a 502 that reads as the service's fault — and over MCP an
    error that says refused, never unreachable."""
    reader = await rig.agent("reader", role="observer")
    bearer = {"Authorization": f"Bearer {reader}"}
    asked: list[str] = []
    for host, inner in list(rig.family.hosts.items()):

        async def counting(scope: Any, receive: Any, send: Any, inner: Any = inner) -> None:
            asked.append(scope["path"])
            await inner(scope, receive, send)

        rig.family.hosts[host] = counting

    answer = await rig.client.post("/v1/ops/get_trace", json={"arguments": {"ref": "../timeline?"}}, headers=bearer)
    assert answer.status_code == 400, answer.text
    assert "not sent" in answer.json()["detail"] and answer.json()["service"] == "relay"

    # The closed list of read paths says no in its own words, before any call.
    for path in ("trace/..", "trace/.", "v1/runs/.."):
        service = "relay" if path.startswith("trace") else "probe"
        listed = await rig.client.post(
            "/v1/ops/read", json={"arguments": {"service": service, "path": path}}, headers=bearer
        )
        assert listed.status_code == 400 and "read paths" in listed.json()["detail"], listed.text

    told = await rig.client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "get_trace", "arguments": {"ref": "../timeline?"}},
        },
        headers={**bearer, "Accept": "application/json, text/event-stream"},
    )
    result = told.json()["result"]
    assert result["isError"] is True and result["structuredContent"]["outcome"] == "refused", result
    assert "not sent" in result["structuredContent"]["told"]
    assert asked == [], "a refused read was sent somewhere all the same"


async def test_a_brief_for_a_key_that_walks_says_so_and_reads_nothing_else(rig: Any) -> None:
    """A work key carries a handle too. The brief still answers — it is a read
    that gathers — and the part it could not ask for is a problem in it."""
    reader = await rig.agent("reader", role="observer")
    brief = await rig.read(reader, "get_brief", {"key": "run_failed:probe:../config"})
    assert any(problem["status"] == 400 and "not sent" in problem["detail"] for problem in brief["problems"]), brief
