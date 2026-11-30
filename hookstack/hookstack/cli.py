"""`hookstack` on a command line: the same operations, for a shell or a script.

Standard library only, so this runs from a bare checkout with whatever Python
is on the machine — the CLI is often the first thing a person tries, and "pip
install first" is where they stop.

    export HOOKSTACK_URL=http://127.0.0.1:8400
    export HOOKSTACK_ADMIN_TOKEN=…          # a person: the leash, and acting as yourself
    export HOOKSTACK_AGENT_TOKEN=hka_…      # an agent: its own token

    hookstack agent make night-shift --shadow
    hookstack work --wait 30
    hookstack call approve node=probe proposal=8f2a1c3b9d reason="the report names the full disk"
    hookstack call approve --dry-run node=probe proposal=8f2a1c3b9d reason="…"

Arguments are `name=value`; `name:=json` takes the value as JSON. Exit codes:
0 the operation answered and (for a write) acted; 3 it answered without
acting — shadow, moot or refused, and the JSON says which; 2 usage; 1 the door
could not be reached or refused the credential.

`hookstack mcp` is a stdio-to-HTTP proxy: an MCP client that only speaks stdio
runs it as its server, and every line is carried to the door's `/mcp`.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_URL = "http://127.0.0.1:8400"
EXIT_UNACTED = 3


def _env(name: str, given: str | None) -> str:
    return (given or "").strip() or os.environ.get(name, "").strip()


def _url(args: argparse.Namespace) -> str:
    """Where the door is: `--url`, then the environment, then this machine."""
    # The door's address for a command run against it; --url comes first.
    return (getattr(args, "url", "") or os.environ.get("HOOKSTACK_URL", "")).strip().rstrip("/") or DEFAULT_URL


def _token(args: argparse.Namespace) -> str:
    """The best credential offered: the flag, then an agent's own token, then a
    person's two keys. An agent's token is preferred to the admin key on purpose
    — a shell that inherited both is an agent's shell, and an agent must not
    find itself holding the leash by accident."""
    # An agent's own token, for a command run as that agent; --token comes first.
    agent = (getattr(args, "token", "") or os.environ.get("HOOKSTACK_AGENT_TOKEN", "")).strip()
    return agent or _env("HOOKSTACK_ADMIN_TOKEN", None) or _env("HOOKSTACK_READ_TOKEN", None)


def _request(
    url: str, *, method: str = "GET", body: Any = None, token: str = "", headers: dict[str, str] | None = None
) -> tuple[int, str]:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    sent = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        sent["Authorization"] = f"Bearer {token}"
    sent.update(headers or {})
    # The door is a neighbour: the shell's proxy settings are not its business.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, data=data, headers=sent, method=method)
    try:
        with opener.open(request, timeout=90) as answer:  # nosec B310 — the operator's own door
            return answer.status, answer.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except OSError as exc:
        print(f"the door at {url} could not be reached: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


def _call(args: argparse.Namespace, path: str, *, method: str = "GET", body: Any = None) -> Any:
    status, text = _request(_url(args) + path, method=method, body=body, token=_token(args))
    if status >= 400:
        detail = text
        with contextlib.suppress(ValueError):
            detail = str(json.loads(text).get("detail") or text)
        print(f"{status} from the door: {detail}", file=sys.stderr)
        raise SystemExit(1)
    return json.loads(text) if text.strip() else None


def _say(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


# ── arguments: `name=value` and `name:=json` ───────────────────────────────


def parse_arguments(pieces: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for piece in pieces:
        name, sep, value = piece.partition(":=")
        if sep:
            try:
                out[name.strip()] = json.loads(value)
            except ValueError as exc:
                _usage(f"{name}:= is not JSON: {exc}")
                raise SystemExit(2) from None
            continue
        name, sep, value = piece.partition("=")
        if not sep or not name.strip():
            _usage(f"arguments are name=value, not {piece!r}")
            raise SystemExit(2) from None
        out[name.strip()] = value
    return out


def _usage(message: str) -> None:
    """Say why, on stderr; the caller exits 2."""
    print(message, file=sys.stderr)


# ── commands ────────────────────────────────────────────────────────────────


def cmd_whoami(args: argparse.Namespace) -> int:
    answer = _call(args, "/v1/ops/whoami")
    _say(answer.get("result", answer))
    return 0


def cmd_operations(args: argparse.Namespace) -> int:
    catalogue = _call(args, "/v1/ops")
    for op in catalogue["operations"]:
        if not args.all and op["kind"] != "write" and args.grants:
            continue
        if args.grants and op.get("grant") not in args.grants.split(","):
            continue
        rung = (
            f"  [{op['grant']} · {op['mode']}]" if op["kind"] == "write" else "  [read]" if op["kind"] == "read" else ""
        )
        print(f"{op['name']:<18}{rung}  {op['summary']}")
        if args.all:
            for name, spec in op["args"].items():
                print(f"{'':<18}  {name}{'' if spec['required'] else '?'}: {spec['type']}")
    return 0


def cmd_call(args: argparse.Namespace) -> int:
    body: dict[str, Any] = {"arguments": parse_arguments(args.rest)}
    if args.dry_run:
        body["dry_run"] = True
    headers = {"X-Actor": args.as_actor} if args.as_actor else None
    path = f"/v1/ops/{args.operation}"
    status, text = _request(_url(args) + path, method="POST", body=body, token=_token(args), headers=headers)
    if status >= 400:
        try:
            detail = json.loads(text).get("detail")
        except ValueError:
            detail = text
        print(f"{status} from the door: {detail}", file=sys.stderr)
        return 1
    answer = json.loads(text)
    _say(answer)
    return 0 if answer.get("applied") else EXIT_UNACTED


def cmd_work(args: argparse.Namespace) -> int:
    query = {"wait": args.wait}
    if args.after:
        query["after"] = args.after
    if args.kinds:
        query["kinds"] = args.kinds
    answer = _call(args, "/v1/ops/list_work?" + urllib.parse.urlencode(query))
    queue = answer["result"]
    if args.json:
        _say(queue)
        return 0
    if not queue["items"]:
        print("nothing is waiting" if not queue.get("timed_out") else "nothing came in the time waited")
    for item in queue["items"]:
        can = ", ".join(f"{op}({mode})" for op, mode in (item.get("can") or {}).items()) or "hand it over"
        marks = []
        if item.get("taken"):
            marks.append(f"taken by {item['taken']['by']}")
        if item.get("handed_over"):
            marks.append(f"handed to people by {item['handed_over']['by']}")
        print(
            f"{item['age_s']:>8}s  {item['kind']:<17} {item['where']:<8} {item['title'][:56]:<56}  {can}"
            + (f"   [{'; '.join(marks)}]" if marks else "")
        )
        print(f"{'':>10}key {item['key']}")
    for problem in queue.get("problems") or []:
        print(f"not read — {problem['service']}: {problem['detail']}", file=sys.stderr)
    return 0


def cmd_brief(args: argparse.Namespace) -> int:
    answer = _call(args, "/v1/ops/get_brief", method="POST", body={"arguments": {"key": args.key}})
    _say(answer.get("result", answer))
    return 0


def cmd_actions(args: argparse.Namespace) -> int:
    arguments: dict[str, Any] = {"limit": args.limit}
    if args.agent:
        arguments["agent"] = args.agent
    answer = _call(args, "/v1/ops/list_actions", method="POST", body={"arguments": arguments})
    result = answer["result"]
    for row in result["rows"]:
        # What an agent would have done is its target and its reason; what a
        # service said back is the other half. A person raising a grant reads both.
        told = str((row.get("detail") or {}).get("told") or "")
        why = str(row.get("reason") or "")
        said = {
            "acted": f"{why} → {told}" if why else told,
            "would_have": why,  # what it would have done, in its own words
            "refused": f"{why} — {told}" if why else told,
        }.get(row["outcome"], told)
        outcome = row["outcome"] + (f" · {row['mode']}" if row["mode"] != "enforce" else "")
        print(
            f"{time.strftime('%m-%d %H:%M', time.localtime(float(row['at'])))} "
            f"{row['actor']:<24} {row['operation']:<16} {outcome:<22} "
            f"{str(row.get('target') or '')[:46]:<46} {said[:120]}"
        )
    if args.json:
        _say(result)
    return 0


# ── the leash ──────────────────────────────────────────────────────────────


def cmd_agent(args: argparse.Namespace) -> int:
    if args.agent_command == "make":
        body: dict[str, Any] = {"name": args.name, "role": args.role, "shadow": bool(args.shadow)}
        wanted = parse_arguments(args.grant)
        if wanted:
            body["grants"] = wanted
        made = _call(args, "/v1/agents", method="POST", body=body)
        _say(made)
        print(
            f"\nkeep that token now — it is shown once:\n  export HOOKSTACK_AGENT_TOKEN={made['token']}",
            file=sys.stderr,
        )
        return 0
    if args.agent_command == "token":
        reissued = _call(args, f"/v1/agents/{args.name}/token", method="POST", body={})
        _say(reissued)
        print(
            f"\nthe old token stops now; this one is shown once:\n  export HOOKSTACK_AGENT_TOKEN={reissued['token']}",
            file=sys.stderr,
        )
        return 0
    if args.agent_command == "revoke":
        _say(_call(args, f"/v1/agents/{args.name}/revoke", method="POST", body={}))
        return 0
    if args.agent_command == "grant":
        grant, _, mode = args.setting.partition("=")
        _say(_call(args, f"/v1/agents/{args.name}/grants/{grant}", method="PUT", body={"mode": mode}))
        return 0
    if args.agent_command == "show":
        listing = _call(args, "/v1/agents")
        agent = next((row for row in listing["agents"] if row["name"] == args.name), None)
        if agent is None:
            print(f"no agent called {args.name!r}", file=sys.stderr)
            return 1
        _say({"agent": agent, "leash": [row for row in listing["leash"] if row["agent"] == args.name]})
        return 0
    listing = _call(args, "/v1/agents")
    if args.json:
        _say(listing)
        return 0
    for agent in listing["agents"]:
        state = "live" if agent["live"] else "REVOKED"
        grants = ", ".join(f"{g}={m}" for g, m in agent["grants"].items() if m != "off") or "nothing"
        print(f"{agent['name']:<22} {agent['role']:<10} {state:<8} {grants}")
    return 0


# ── serve, and the stdio proxy ─────────────────────────────────────────────


def cmd_serve(args: argparse.Namespace) -> int:
    import logging

    import uvicorn

    from hookstack.app import create_app
    from hookstack.settings import Settings

    settings = Settings.load()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="info")
    return 0


def _ident(line: str) -> Any:
    """The id of the message on a line, when it has one — so an answer the
    proxy writes itself is one the client can match to what it asked."""
    try:
        message = json.loads(line)
    except ValueError:
        return None
    return message.get("id") if isinstance(message, dict) else None


def cmd_mcp(args: argparse.Namespace) -> int:
    """stdin → the door's /mcp → stdout, one JSON-RPC message per line."""
    url, token = _url(args) + "/mcp", _token(args)
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        request = urllib.request.Request(url, data=line.encode("utf-8"), headers=headers, method="POST")
        status = 200
        try:
            with opener.open(request, timeout=120) as answer:  # nosec B310 — the operator's own door
                body = answer.read().decode("utf-8", "replace")
                streamed = "text/event-stream" in str(answer.headers.get("Content-Type") or "")
        except urllib.error.HTTPError as exc:
            body, status, streamed = exc.read().decode("utf-8", "replace"), exc.code, False
        except OSError as exc:
            failure = {"jsonrpc": "2.0", "id": _ident(line), "error": {"code": -32000, "message": str(exc)}}
            print(json.dumps(failure), flush=True)
            return 1
        if status >= 400 and not body.strip():
            # A refusal with no body (a body too large is a 413 and nothing
            # else) still answers the request, in the protocol's shape: a
            # client left without a line waits for one.
            failure = {
                "jsonrpc": "2.0",
                "id": _ident(line),
                "error": {"code": -32000, "message": f"the door answered {status}"},
            }
            print(json.dumps(failure), flush=True)
            continue
        # A notification is answered 202 with no body; a stream carries the
        # same JSON behind `data:`.
        if streamed:
            for framed in body.splitlines():
                if framed.startswith("data:"):
                    print(framed[5:].strip(), flush=True)
        elif body.strip():
            print(body.strip(), flush=True)
    return 0


def build() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hookstack",
        description="The operator's door: work the stack's queue, and hold the leash on the agents that do.",
    )
    parser.add_argument("--url", help="the door's address (HOOKSTACK_URL)")
    parser.add_argument("--token", help="your token or key (HOOKSTACK_AGENT_TOKEN, HOOKSTACK_ADMIN_TOKEN)")
    # Not required: no command at all is `serve` (see main) — the image's CMD
    # is `python -m hookstack`, and a container that prints usage and exits is
    # the kind of failure a health check reports as "unhealthy" and nothing else.
    sub = parser.add_subparsers(dest="command")
    for name, helper, run in (
        ("whoami", "who the door takes you for, and your grants at their rungs", cmd_whoami),
        ("operations", "the catalogue, with your rungs", cmd_operations),
    ):
        part = sub.add_parser(name, help=helper)
        part.set_defaults(run=run)
    sub.choices["operations"].add_argument("--all", action="store_true", help="with every argument")
    sub.choices["operations"].add_argument("--grants", help="only writes under these grants")

    part = sub.add_parser("call", help="run one operation")
    part.add_argument("operation")
    part.add_argument("rest", nargs="*", help="name=value, or name:=json")
    part.add_argument("--dry-run", action="store_true", help="answer as shadow: checked, not done")
    part.add_argument("--as", dest="as_actor", help="(a person) the name to act under")
    part.set_defaults(run=cmd_call)

    part = sub.add_parser("work", help="what is waiting")
    part.add_argument("--wait", type=float, default=0.0, help="seconds to hold on an empty queue")
    part.add_argument("--after", help="only items that arose after this unix time")
    part.add_argument("--kinds", help="comma-separated kinds to keep")
    part.add_argument("--json", action="store_true")
    part.set_defaults(run=cmd_work)

    part = sub.add_parser("brief", help="everything about one item")
    part.add_argument("key")
    part.set_defaults(run=cmd_brief)

    part = sub.add_parser("actions", help="what was done through the door")
    part.add_argument("--agent", help="(the leash key) one agent's record")
    part.add_argument("--limit", type=int, default=50)
    part.add_argument("--json", action="store_true")
    part.set_defaults(run=cmd_actions)

    agent = sub.add_parser("agent", help="the leash — a person's, with the admin key")
    leash = agent.add_subparsers(dest="agent_command", required=True)
    made = leash.add_parser("make", help="make an agent; its token is shown once")
    made.add_argument("name")
    made.add_argument("--role", default="operator", help="operator (default), responder, reviewer, observer")
    made.add_argument("--shadow", action="store_true", help="every grant starts at shadow: checked, not done")
    made.add_argument("--grant", action="append", default=[], metavar="GRANT=MODE", help="one grant at one rung")
    reissued = leash.add_parser("token", help="a new token for the same agent; the old one stops")
    reissued.add_argument("name")
    revoked = leash.add_parser("revoke", help="revoke an agent; its token stops at once")
    revoked.add_argument("name")
    granted = leash.add_parser("grant", help="put one grant at one rung: off, shadow or enforce")
    granted.add_argument("name")
    granted.add_argument("setting", metavar="GRANT=MODE")
    shown = leash.add_parser("show", help="one agent and its lines in the leash")
    shown.add_argument("name")
    listing = leash.add_parser("list", help="every agent and its grants")
    listing.add_argument("--json", action="store_true")
    for part in (made, reissued, revoked, granted, shown, listing):
        part.set_defaults(run=cmd_agent)

    part = sub.add_parser("serve", help="run the door (needs the server dependencies)")
    part.set_defaults(run=cmd_serve)
    part = sub.add_parser("mcp", help="an MCP server over stdio, carried to the door")
    part.set_defaults(run=cmd_mcp)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build().parse_args(argv)
    return int(args.run(args) if hasattr(args, "run") else cmd_serve(args))


if __name__ == "__main__":
    # `python3 hookstack/hookstack/cli.py whoami` from a bare checkout: the
    # command line imports nothing the interpreter does not carry.
    raise SystemExit(main())
