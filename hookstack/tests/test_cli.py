"""The command line, against the door on a real socket.

The CLI has its own HTTP client (standard library, so it runs from a bare
checkout), so it is tested the way a person uses it: the door served by
uvicorn on a port, the CLI run in-process with its environment set, its
output read back. What these hold is the contract a script relies on — the
exit codes, the JSON on stdout, the one-time token — and that `hookstack mcp`
carries a stdio client to the door's endpoint whole.
"""

from __future__ import annotations

import io
import json
import os
import socket
import sys
import threading
import time
from typing import Any

import pytest

from hookstack import cli
from hookstack.app import create_app
from hookstack.catalogue import OPS
from hookstack.settings import Settings
from hookstack.stack import Stack
from tests.conftest import LEASH
from tests.standins import Family


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
async def served(tmp_path: Any, monkeypatch: Any) -> Any:
    """The door on 127.0.0.1:<port>, with the three services behind it."""
    import uvicorn

    family = Family()
    port = _free_port()
    settings = Settings(
        db_path=str(tmp_path / "served.db"),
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
        poll_seconds=0.02,
    )
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings, stack=Stack(settings, transport=family.transport())),
            host="127.0.0.1",
            port=port,
            log_level="warning",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(300):
        if server.started:
            break
        time.sleep(0.02)
    assert server.started, "the door never came up"
    monkeypatch.setenv("HOOKSTACK_URL", f"http://127.0.0.1:{port}")
    for name in ("HOOKSTACK_AGENT_TOKEN", "HOOKSTACK_READ_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOOKSTACK_ADMIN_TOKEN", LEASH)
    try:
        yield family
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def run(capsys: Any, *argv: str, stdin: str = "") -> tuple[int, str, str]:
    """The CLI, in-process: (exit code, stdout, stderr)."""
    saved = sys.stdin
    sys.stdin = io.StringIO(stdin)
    try:
        try:
            code = cli.main(list(argv))
        except SystemExit as exc:
            code = int(exc.code or 0)
    finally:
        sys.stdin = saved
    out, err = capsys.readouterr()
    return code, out, err


def make(capsys: Any, name: str, *flags: str) -> dict[str, Any]:
    code, out, err = run(capsys, "agent", "make", name, *flags)
    assert code == 0, err
    return dict(json.loads(out))


async def test_a_person_makes_an_agent_lists_it_and_revokes_it(served: Any, capsys: Any) -> None:
    code, out, err = run(
        capsys, "agent", "make", "Night-Shift", "--role", "responder", "--shadow", "--grant", "rule=enforce"
    )
    assert code == 0, err
    made = json.loads(out)
    token = made["token"]
    assert token.startswith("hka_")
    assert (made["agent"]["grants"]["rule"], made["agent"]["grants"]["approve"]) == ("enforce", "off")
    # stdout is the token in JSON, for a script; the line to paste is on stderr, so
    # `export HOOKSTACK_AGENT_TOKEN=$(hookstack agent make …)` works and still shows it.
    assert f"export HOOKSTACK_AGENT_TOKEN={token}" in err and "shown once" in err
    assert token not in json.dumps(run(capsys, "agent", "list", "--json")[1]), "and never again"

    code, out, err = run(capsys, "agent", "list")
    assert code == 0 and "night-shift responder live silence=shadow" in " ".join(out.split()), out
    assert "rule=enforce" in out and "silence=shadow" in out

    assert run(capsys, "agent", "grant", "night-shift", "approve=enforce")[0] == 0
    code, out, _ = run(capsys, "agent", "show", "night-shift")
    shown = json.loads(out)
    assert shown["agent"]["grants"]["approve"] == "enforce"
    # Newest first: the grant just made, the grant asked for at making, the making.
    assert [row["action"] for row in shown["leash"]] == ["grant", "grant", "make"]

    code, out, err = run(capsys, "agent", "token", "night-shift")
    assert code == 0 and json.loads(out)["token"] != token and "the old token stops now" in err

    assert run(capsys, "agent", "revoke", "night-shift")[0] == 0
    assert "REVOKED" in run(capsys, "agent", "list")[1]
    assert run(capsys, "agent", "revoke", "night-shift")[0] == 1
    code, _, err = run(capsys, "agent", "make", "night-shift")
    assert code == 1 and "names are not reused" in err, "by any door"


async def test_the_agent_side_whoami_work_and_call(served: Any, capsys: Any, monkeypatch: Any) -> None:
    monkeypatch.setenv("HOOKSTACK_AGENT_TOKEN", make(capsys, "night-shift")["token"])
    proposal = served.node.park_proposal("probe:inbound:12")
    served.node.park_run("probe:inbound:13", title="cpu 97%", status="failed")

    code, out, _ = run(capsys, "whoami")
    who = json.loads(out)
    assert code == 0 and (who["actor"], who["grants"]["approve"]) == ("agent:night-shift", "enforce")

    code, out, err = run(capsys, "work")
    assert code == 0 and err == "", err
    lines = out.splitlines()
    kinds = [line.split()[1] for line in lines if line.strip() and not line.lstrip().startswith("key")]
    assert kinds == ["run_failed", "run_unruled", "proposal_waiting"], out
    assert [line.strip() for line in lines if line.strip().startswith("key")] == [
        "key run_failed:probe:probe:inbound:13",
        "key run_unruled:probe:probe:inbound:12",
        f"key proposal_waiting:probe:{proposal}",
    ]
    assert "approve(enforce), reject(enforce), hand_over(enforce)" in out
    code, out, _ = run(capsys, "work", "--json", "--kinds", "proposal_waiting")
    assert [item["kind"] for item in json.loads(out)["items"]] == ["proposal_waiting"]

    code, out, _ = run(capsys, "brief", "run_failed:probe:probe:inbound:13")
    assert code == 0 and json.loads(out)["run"]["status"] == "failed"

    args = ("node=probe", f"proposal={proposal}", "reason=the report names the disk")
    code, out, _ = run(capsys, "call", "approve", "--dry-run", *args)
    assert code == cli.EXIT_UNACTED and json.loads(out)["outcome"] == "would_have", "exit 3: answered, not acted"
    assert served.node.writes == []
    code, out, _ = run(capsys, "call", "approve", *args)
    answer = json.loads(out)
    assert code == 0 and (answer["outcome"], answer["written_down"]) == ("acted", True)
    assert served.node.writes[0][1]["by"] == "agent:night-shift"
    code, out, _ = run(capsys, "call", "approve", *args)
    assert code == cli.EXIT_UNACTED and json.loads(out)["outcome"] == "moot"

    code, out, _ = run(capsys, "actions")
    # The dry run is on the record too: a shadow answer is what a person reviews before raising the rung.
    # Each line says when, who, what, how it ended, on what, and why — a person raising a grant reads the
    # last two first.
    lines = out.splitlines()
    assert code == 0 and [tuple(line.split()[3:5]) for line in lines] == [
        ("approve", "moot"),
        ("approve", "acted"),
        ("approve", "would_have"),
    ]
    assert lines[0].startswith("agent:night-shift") is False and "agent:night-shift" in lines[0]
    assert f"probe {proposal}" in lines[2] and "the report names the disk" in lines[2], lines[2]
    assert "approved as read" in lines[1] and "the report names the disk" in lines[1], lines[1]
    assert "the proposal is executed, not parked" in lines[0], lines[0]

    code, out, _ = run(capsys, "operations")
    assert code == 0 and "[approve · enforce]" in out and "whoami" in out


async def test_a_person_acts_under_their_own_name(served: Any, capsys: Any, monkeypatch: Any) -> None:
    make(capsys, "night-shift")
    code, out, _ = run(capsys, "call", "silence", "source=inbound", "reason=flapping", "--as", "Dana")
    assert code == 0 and json.loads(out)["outcome"] == "acted"
    assert served.relay.silences[-1]["note"] == "by operator:Dana — flapping"
    assert served.relay.presses[-1]["actor"] == "operator:Dana"

    # An agent's token wins when a shell inherited both: an agent must not find
    # itself holding the leash by accident, and X-Actor is not an agent's to use.
    monkeypatch.setenv("HOOKSTACK_AGENT_TOKEN", make(capsys, "second")["token"])
    code, out, _ = run(capsys, "call", "silence", "source=inbound", "reason=still flapping", "--as", "Dana")
    assert code == 0 and served.relay.presses[-1]["actor"] == "agent:second"
    code, _, err = run(capsys, "agent", "list")
    assert code == 1 and "403" in err, "holding the agent's token, the leash stays shut"

    # And a person may not wear the prefix.
    monkeypatch.delenv("HOOKSTACK_AGENT_TOKEN")
    code, _, err = run(capsys, "call", "silence", "source=inbound", "reason=x", "--as", "agent:night-shift")
    assert code == 1 and "may not act under the agent: prefix" in err


async def test_usage_and_a_door_that_is_not_there(served: Any, capsys: Any, monkeypatch: Any) -> None:
    assert run(capsys, "nope")[0] == 2
    code, _, err = run(capsys, "call", "whoami", "mode=enforce")
    assert code == 1 and "takes no argument" in err, "no argument raises a rung"
    code, _, err = run(capsys, "call", "whoami", "wait")
    assert code == 2 and "name=value" in err
    assert run(capsys, "call", "whoami", "x:=not json")[0] == 2
    monkeypatch.setenv("HOOKSTACK_URL", "http://127.0.0.1:9")
    code, _, err = run(capsys, "whoami")
    assert code == 1 and "could not be reached" in err
    assert cli.parse_arguments(["a=b", "n:=3", "yes:=true", "j:=[1, 2]", 's:= {"k": 1}']) == {
        "a": "b",
        "n": 3,
        "yes": True,
        "j": [1, 2],
        "s": {"k": 1},
    }


async def test_mcp_over_stdio_is_carried_to_the_door_whole(served: Any, capsys: Any, monkeypatch: Any) -> None:
    monkeypatch.setenv("HOOKSTACK_AGENT_TOKEN", make(capsys, "night-shift")["token"])
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "c", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "whoami", "arguments": {}}},
    ]
    code, out, err = run(capsys, "mcp", stdin="\n".join(json.dumps(message) for message in messages) + "\n\n")
    assert code == 0 and err == "", err
    answers = [json.loads(line) for line in out.splitlines()]
    assert [answer["id"] for answer in answers] == [1, 2, 3], "the notification drew no line"
    assert answers[0]["result"]["serverInfo"] == {
        "name": "hookstack",
        "version": answers[0]["result"]["serverInfo"]["version"],
    }
    assert len(answers[1]["result"]["tools"]) == len(OPS), "a tool for every operation, and for nothing else"
    assert answers[2]["result"]["isError"] is False
    assert answers[2]["result"]["structuredContent"]["result"]["actor"] == "agent:night-shift"


async def test_the_door_answers_mcp_over_a_real_socket(served: Any) -> None:
    import urllib.request

    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode()
    request = urllib.request.Request(  # nosec B310 — the door this test started
        os.environ["HOOKSTACK_URL"] + "/mcp",
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as answer:  # nosec B310 — the door this test started
        assert answer.status == 200
        assert answer.headers["Content-Type"] == "application/json"
        assert json.loads(answer.read()) == {"jsonrpc": "2.0", "id": 1, "result": {}}


async def test_the_edges_a_script_meets(served: Any, capsys: Any, monkeypatch: Any) -> None:
    token = make(capsys, "night-shift")["token"]
    monkeypatch.setenv("HOOKSTACK_AGENT_TOKEN", token)

    code, out, err = run(capsys, "work")
    assert (code, out, err) == (0, "nothing is waiting\n", "")
    code, out, _ = run(capsys, "work", "--wait", "0.1", "--after", "946684800")
    assert code == 0 and out == "nothing came in the time waited\n"

    served.node.park_proposal("probe:inbound:12")
    key = f"proposal_waiting:probe:{next(iter(served.node.proposals))}"
    assert run(capsys, "call", "take_work", f"key={key}")[0] == 0
    code, out, err = run(capsys, "work")
    assert code == 0 and "[taken by agent:night-shift]" in out, out

    # A service the door could not read is said on stderr, where a script's own words go.
    served.hosts.pop("judge")
    try:
        code, out, err = run(capsys, "work")
        assert code == 0 and "proposal_waiting" in out, "what WAS read is still printed"
        assert err.startswith("not read — judge: unreachable")
    finally:
        served.hosts["judge"] = served.judge.app

    # A claim is not an act: taking an item leaves no row in the record of what was done.
    assert run(capsys, "call", "silence", "source=inbound", "reason=flapping")[0] == 0
    # One agent's record is the leash key's to read — even for the agent asking about itself.
    code, _, err = run(capsys, "actions", "--agent", "night-shift")
    assert code == 1 and "400 from the door" in err and "leash key" in err
    monkeypatch.delenv("HOOKSTACK_AGENT_TOKEN")
    code, out, err = run(capsys, "actions", "--agent", "night-shift", "--limit", "5", "--json")
    rows = json.loads(out[out.index("{") :])["rows"]
    assert code == 0 and [row["operation"] for row in rows] == ["silence"] and err == ""
    other = make(capsys, "other")["token"]
    monkeypatch.setenv("HOOKSTACK_AGENT_TOKEN", other)
    code, _, err = run(capsys, "actions", "--agent", "other")
    assert code == 1 and "leash key" in err, "and one agent may not read another's"

    # The catalogue, as a list to plan from.
    code, out, _ = run(capsys, "operations")
    assert code == 0 and "whoami" in out and "node?" not in out
    code, out, _ = run(capsys, "operations", "--grants", "approve")
    names = [line.split()[0] for line in out.splitlines() if line.strip()]
    assert names == ["approve", "reject"], out
    code, out, _ = run(capsys, "operations", "--all", "--grants", "silence")
    assert "source: string" in out and "minutes?: integer" in out and "condition?: string" in out

    monkeypatch.delenv("HOOKSTACK_AGENT_TOKEN")
    code, _, err = run(capsys, "agent", "show", "nobody")
    assert code == 1 and "no agent called 'nobody'" in err

    # A door that answers with a page rather than JSON: the page is shown, not swallowed.
    monkeypatch.setenv("HOOKSTACK_URL", os.environ["HOOKSTACK_URL"] + "/nope")
    code, _, err = run(capsys, "whoami")
    assert code == 1 and "404 from the door" in err, err


async def test_the_module_is_the_cli_and_no_command_is_the_server(served: Any, capsys: Any, monkeypatch: Any) -> None:
    import runpy

    monkeypatch.delenv("HOOKSTACK_AGENT_TOKEN", raising=False)
    monkeypatch.setattr(sys, "argv", ["hookstack", "whoami"])
    with pytest.raises(SystemExit) as left:
        runpy.run_module("hookstack", run_name="__main__")
    assert left.value.code == 0 and json.loads(capsys.readouterr().out)["actor"] == "operator:on-call"

    # The image's CMD is `python -m hookstack`: that runs the door, and prints no usage.
    served_by: list[int] = []
    monkeypatch.setattr(cli, "cmd_serve", lambda args: served_by.append(1) or 0)
    monkeypatch.setattr(sys, "argv", ["hookstack"])
    with pytest.raises(SystemExit) as left:
        runpy.run_module("hookstack", run_name="__main__")
    assert left.value.code == 0 and served_by == [1]


async def test_the_stdio_proxy_says_when_the_door_cannot_be_reached(served: Any, capsys: Any, monkeypatch: Any) -> None:
    monkeypatch.setenv("HOOKSTACK_AGENT_TOKEN", make(capsys, "night-shift")["token"])
    monkeypatch.setenv("HOOKSTACK_URL", "http://127.0.0.1:9")
    code, out, err = run(capsys, "mcp", stdin=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n")
    assert code == 1, "a client is told, and not left waiting on a line that never comes"
    failure = json.loads(out)
    assert failure["id"] == 1 and failure["error"]["code"] == -32000 and err == ""
