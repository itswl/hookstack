"""The door's wiring into the repository: its gate and its CI job, and the
second reader of its rules.

A component gate that runs "close to" what CI runs is how a red CI arrives as
a surprise, so the two lists are pinned to each other here as they are in the
other three. And the rules that decide what needs a person have ONE home now —
this package — with `scripts/needs_you.py` printing the morning card from it
on a clock: held here that the script reads THIS package's functions and
still runs on a bare interpreter, which is all a crontab has.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from hookstack import actors, needs
from hookstack.catalogue import OPS

HERE = Path(__file__).resolve().parent.parent
ROOT = HERE.parent


def test_gate_matches_ci() -> None:
    """scripts/gate.sh must run what CI runs. Adding a check to one requires
    adding it to the other in the same change; the commands are pinned to the
    END of a line, so an argument that decides what a tool covers cannot be
    dropped from one side while its prefix still matches."""
    gate = (HERE / "scripts" / "gate.sh").read_text()
    ci = (ROOT / ".github" / "workflows" / "ci-hookstack.yml").read_text()

    def runs(text: str, command: str) -> bool:
        return any(line.rstrip().endswith(command) for line in text.splitlines())

    for command in (
        "compileall -q hookstack tests",
        "ruff check hookstack tests",
        "ruff format --check hookstack tests",
        "mypy hookstack",
        "bandit -q -r hookstack",
        "pytest -q --cov=hookstack --cov-fail-under=90",
        "pip_audit --progress-spinner off",
    ):
        assert runs(gate, command), f"gate.sh does not run {command!r}"
        assert runs(ci, command), f"ci-hookstack.yml does not run {command!r}"


def test_the_whole_repository_gate_runs_this_gate_and_builds_this_image() -> None:
    """Four components, one entry point. A component the root gate does not
    name is a component nobody runs before a push that touches all of them."""
    gate = (ROOT / "scripts" / "gate.sh").read_text()
    assert "COMPONENTS=(hookrelay hookjudge hookprobe hookstack)" in gate
    assert "build_and_drop ./hookstack" in gate, "the image is built: a Dockerfile is the one file no test opens"
    release = (ROOT / ".github" / "workflows" / "release.yml").read_text()
    # A release gates on each service's own gate and publishes each image; a
    # service missing from either list ships untested or not at all.
    assert re.search(r"(?m)^\s*- service: hookstack\n\s*python: \"3\.15\"$", release), "no gate leg"
    assert re.search(r"- \{\s*service: hookstack,\s*context: hookstack\s*\}", release), "no image leg"
    assert "for service in hookrelay hookjudge hookprobe hookstack lark-bridge; do" in release, (
        "`:latest` moves for all five or for none"
    )
    dependabot = (ROOT / ".github" / "dependabot.yml").read_text()
    assert dependabot.count('directory: "/hookstack"') == 2, "its pip pins and its base image are both nagged"
    compose = (ROOT / "docker-compose.yml").read_text()
    assert "build: ./hookstack" in compose and "hookstack-hookstack" in compose


def test_an_actor_is_an_agent_by_its_prefix_and_never_by_a_person_typing_it() -> None:
    assert actors.is_agent("agent:night-shift") and actors.AGENT_PREFIX == "agent:"
    assert actors.agent_name("agent:night-shift") == "night-shift"
    for person in ("operator:dana", "patrol:watch", "ou_x", "console", "", None):
        assert not actors.is_agent(person) and actors.agent_name(person) == "", person
    assert actors.agent_name("agent:") == "" and actors.is_agent("agent:")
    assert not actors.is_agent("Agent:x"), "the prefix is lowercase: the ledgers compare exactly"


def _script() -> Any:
    spec = importlib.util.spec_from_file_location("needs_you", ROOT / "scripts" / "needs_you.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_morning_card_script_reads_this_packages_rules() -> None:
    script = _script()
    assert script.analyse is needs.analyse and script.signal is needs.signal, (
        "one home: a rule with two copies eventually says two things"
    )


class _Pipe(BaseHTTPRequestHandler):
    """Two feeds, as the pipe serves them, on a real port."""

    seen: list[tuple[str, str | None]] = []
    now = 1_800_000_000.0

    def do_GET(self) -> None:  # noqa: N802 — the name http.Server calls
        _Pipe.seen.append((self.path, self.headers.get("X-Read-Token")))
        if self.path.startswith("/timeline"):
            body = {
                "chains": [
                    {
                        "chain": "1",
                        "started_at": self.now - 7200,
                        "hops": [
                            {
                                "id": 1,
                                "at": self.now - 7200,
                                "door": "inbound",
                                "title": "disk 94%",
                                "outcome": "routed",
                            },
                            {
                                "id": 2,
                                "at": self.now - 7100,
                                "door": "probe-notify",
                                "title": "disk 94% · investigation",
                                "outcome": "routed",
                                "asked": ["Approve: df -h"],
                            },
                        ],
                    }
                ]
            }
        else:
            body = {
                "queue": {"queued": 0, "sent": 3, "dead": 1},
                "recent": [
                    {"id": 1, "source": "inbound", "title": "disk 94%", "received_at": self.now - 7200, "fields": {}},
                    {
                        "id": 2,
                        "source": "probe-notify",
                        "title": "disk 94% · investigation",
                        "received_at": self.now - 7100,
                        "fields": {},
                        "deliveries": [{"channel": "ops", "status": "sent", "asked": ["Approve: df -h"]}],
                    },
                ],
            }
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *ignored: Any) -> None:
        return None


def test_the_morning_card_script_runs_on_a_bare_interpreter(monkeypatch: Any) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Pipe)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _Pipe.seen = []
    script = str(ROOT / "scripts" / "needs_you.py")
    # A bare interpreter: nothing from this package's venv, only the standard library.
    env = {"PATH": "/usr/bin:/bin", "HOOKRELAY_READ_TOKEN": "pipe-read", "PYTHONIOENCODING": "utf-8"}
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        figures = subprocess.run(
            [sys.executable, "-I", script, "--relay", base, "--json"],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )
        assert figures.returncode == 0, figures.stderr
        got = json.loads(figures.stdout)
        assert [w["chain"] for w in got["waiting"]] == ["1"] and got["dead"] == 1
        assert _Pipe.seen == [
            ("/timeline?limit=100", "pipe-read"),
            ("/status?limit=400", "pipe-read"),
        ], "both feeds, with the pipe's read key, and nothing else"

        card = subprocess.run(
            [sys.executable, "-I", script, "--relay", base, "--board", "http://127.0.0.1:8100/"],
            capture_output=True,
            text=True,
            env={**env, "HOOKRELAY_READ_TOKEN": ""},
            timeout=60,
        )
        assert card.returncode == 0, card.stderr
        printed = json.loads(card.stdout)
        assert printed["title"].startswith("Needs you · 1 waiting · ") and printed["origin"] == "needs-you"
        assert _Pipe.seen[2:] == [("/timeline?limit=100", None), ("/status?limit=400", None)]

        # A pipe that is not there is said, and is not a quiet day.
        missing = subprocess.run(
            [sys.executable, "-I", script, "--relay", "http://127.0.0.1:9", "--json"],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )
        assert missing.returncode == 1 and "could not read the pipe" in missing.stderr and missing.stdout == ""
    finally:
        server.shutdown()
        server.server_close()


def test_the_cli_runs_on_a_bare_interpreter_too() -> None:
    """The CLI is the first thing a person tries. It must not need the venv
    the server's dependencies live in. (`-E -s`: nothing from the environment
    or the user's site-packages — the current directory only, as `-m` needs.)"""
    env = {"PATH": "/usr/bin:/bin", "HOOKSTACK_URL": "http://127.0.0.1:9", "PYTHONIOENCODING": "utf-8"}
    ran = subprocess.run(
        [sys.executable, "-E", "-s", "-m", "hookstack", "operations"],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(HERE),
        timeout=60,
    )
    assert ran.returncode == 1 and "could not be reached" in ran.stderr, ran.stderr
    helped = subprocess.run(
        [sys.executable, "-E", "-s", "-m", "hookstack", "operations", "--help"],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(HERE),
        timeout=60,
    )
    assert helped.returncode == 0 and "--grants" in helped.stdout


@pytest.mark.parametrize("op", OPS, ids=[op.name for op in OPS])
def test_every_operation_is_written_up_in_the_readme(op: Any) -> None:
    """The catalogue is the contract; a name that appears nowhere a person
    reads is an operation nobody can discover without running the server."""
    readme = (HERE / "README.md").read_text()
    assert f"`{op.name}`" in readme, f"{op.name} is in the catalogue and not in hookstack/README.md"
