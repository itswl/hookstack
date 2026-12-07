"""The operator's door over HTTP.

Four things are served here and they are the whole of the component:

    GET|POST /v1/ops, /v1/ops/{name}   the catalogue, and every operation
    POST      /mcp                     the same operations for an MCP client
    /v1/agents…                        the leash — a person's, with the admin key
    GET|POST  /                        the leash page, for that same person: to read, and to hold

HOW A CALLER IS TAKEN FOR. Three credentials, resolved once per request
(`principal.resolve`): an agent's `hka_…` bearer, a person's read key, a
person's admin key. Every operation then asks the CALLER what rung it stands
at — never the arguments — which is why there is no per-route permission list
to fall behind the catalogue: a new operation is mounted with its grant or it
is not mounted.

ANSWERS, NOT ERRORS. A refused write is HTTP 200 with `outcome: refused` and
the service's words in `told`. Only a caller's own mistakes are 4xx here: an
operation that does not exist, an argument it does not take, a credential that
is no good. An agent reading its result should never have to parse an error
page to learn that a proposal was already decided.
"""

from __future__ import annotations

import base64
import contextlib
import html
import json
import logging
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qsl

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from hookstack import __version__, mcp, tokens
from hookstack.catalogue import BY_NAME, GRANT_HELP, GRANTS, MODES, OPS, ROLE_HELP, ROLES, WRITE
from hookstack.door import NAME, Door
from hookstack.principal import PERSON, Principal, ladder_for, offered, resolve
from hookstack.settings import Settings
from hookstack.stack import Far, Stack
from hookstack.store import Store

logger = logging.getLogger("hookstack.app")

# A write's body is small — a reason, a verdict, a question — except the one
# that carries a runbook, which is capped at 20,000 characters and so fits here
# three times over in the widest text there is.
MAX_BODY_BYTES = 256 * 1024


def create_app(settings: Settings | None = None, *, store: Store | None = None, stack: Stack | None = None) -> FastAPI:
    settings = settings or Settings.load()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.store = store or Store(settings.db_path)
        await app.state.store.open()
        if settings.retention_days > 0:
            gone = await app.state.store.prune(time.time() - settings.retention_days * 86400, time.time())
            if gone:
                logger.info("pruned %d rows of the record older than %d days", gone, settings.retention_days)
        app.state.stack = stack or Stack(settings)
        app.state.door = Door(settings, app.state.store, app.state.stack)
        yield
        await app.state.stack.aclose()
        await app.state.store.close()

    app = FastAPI(title="hookstack", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    # What the page's forms carry in place of the key: a seal this process put
    # on the page, that no other site can read and so cannot forge a post with.
    app.state.seal = secrets.token_urlsafe(24)

    async def _who(request: Request) -> Principal:
        who = await resolve(settings, app.state.store, request.headers)
        if who is None:
            raise HTTPException(
                status_code=401,
                detail="a valid credential is required: an agent's bearer, or a person's read or admin key",
                headers={"WWW-Authenticate": "Bearer"},
            )
        request.state.who = who
        return who

    async def _admin(request: Request) -> None:
        """The leash is a person's, and the admin key is how a person holds it."""
        who = await _who(request)
        if who.kind != PERSON or not who.admin:
            # No credential at all is asked for one; the wrong one is refused.
            status = 401 if not offered(request.headers) else 403
            raise HTTPException(status_code=status, detail="the leash needs a person holding the admin key")

    @app.exception_handler(Far)
    async def _far(request: Request, far: Far) -> JSONResponse:
        return JSONResponse({"detail": far.detail, "service": far.service}, status_code=_far_status(far))

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Liveness only: the door is up. Whether it reaches the stack is
        `get_status`'s to say, service by service."""
        return {"status": "ok", "version": __version__}

    @app.get("/v1/ops", dependencies=[Depends(_who)])
    async def catalogue(request: Request) -> dict[str, Any]:
        """The catalogue with THIS caller's rungs filled in: what whoami says,
        as a list an agent can plan from."""
        ladder = request.state.who.ladder()
        return {
            "you": request.state.who.as_dict(),
            "operations": [_view(op, ladder) for op in OPS],
            "grants": GRANT_HELP,
            "modes": list(MODES),
            "roles": ROLE_HELP,
        }

    @app.get("/v1/ops/{name}", dependencies=[Depends(_who)])
    @app.post("/v1/ops/{name}", dependencies=[Depends(_who)])
    async def run_operation(name: str, request: Request) -> Response:
        """One operation. A read takes its arguments from the query string or a
        JSON body; a write takes them from a JSON body — `{arguments: {...},
        "dry_run": true}`, or the bare arguments. `X-Actor` names a person."""
        op = BY_NAME.get(name)
        if op is None:
            raise HTTPException(status_code=404, detail=f"no operation {name!r}; /v1/ops lists them")
        if request.method == "GET" and op.kind == WRITE:
            raise HTTPException(status_code=405, detail=f"{name} is a write: POST it, with a reason")
        if op.kind == WRITE and not offered(request.headers):
            # Reads may be open on a door with no read key; a write never is.
            raise HTTPException(
                status_code=401, detail="a write needs a credential: an agent's bearer, or a person's admin key"
            )
        if request.method == "GET":
            raw: dict[str, Any] = dict(request.query_params)
            dry = _truthy(raw.pop("dry_run", ""))
        else:
            parsed = await _body(request)
            if isinstance(parsed.get("arguments"), dict):
                raw, dry = dict(parsed["arguments"]), bool(parsed.get("dry_run"))
            else:
                raw, dry = {k: v for k, v in parsed.items() if k != "dry_run"}, bool(parsed.get("dry_run"))
        try:
            answer = await app.state.door.call(
                name,
                raw,
                request.state.who,
                dry_run=dry,
                actor=str(request.headers.get("x-actor") or ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return JSONResponse(answer)

    @app.post("/mcp")
    async def mcp_endpoint(request: Request) -> Response:
        """MCP's Streamable HTTP transport, stateless. The bearer is the same
        one the HTTP routes take; the tools are the same operations."""
        who = await resolve(settings, app.state.store, request.headers)
        body = await request.body()
        if len(body) > MAX_BODY_BYTES:
            return Response(status_code=413)
        if mcp.refuses_version(body, request.headers.get("mcp-protocol-version")):
            return JSONResponse(
                mcp.error(None, -32600, f"this door speaks MCP {', '.join(mcp.SUPPORTED)}"), status_code=400
            )
        status, headers, payload = await mcp.handle(
            app.state.door, who, body, str(request.headers.get("accept") or "application/json")
        )
        return Response(payload, status_code=status, headers=headers)

    # ── the leash ─────────────────────────────────────────────────────────

    async def _agent_view(row: dict[str, Any]) -> dict[str, Any]:
        out = {key: value for key, value in row.items() if key != "token_hash"}
        out["shadow"] = bool(row["shadow"])
        out["live"] = row.get("revoked_at") is None
        out["grants"] = ladder_for(
            str(row["role"]), bool(row["shadow"]), await app.state.store.grants_of(int(row["id"]))
        )
        return out

    @app.get("/v1/agents", dependencies=[Depends(_admin)])
    async def agents() -> dict[str, Any]:
        """Every agent with its grants, and the leash's own record: a person's, with the admin key."""
        return {
            "agents": [await _agent_view(row) for row in await app.state.store.agents()],
            "leash": await app.state.store.leash(limit=200),
            "roles": ROLE_HELP,
            "grants": GRANT_HELP,
        }

    @app.post("/v1/agents", status_code=201, dependencies=[Depends(_admin)])
    async def make_agent(request: Request) -> dict[str, Any]:
        """Make an agent. The token is in this answer and nowhere else: the
        ledger keeps its digest, and a lost one is revoked and remade."""
        who = request.state.who
        payload = await _body(request)
        name = str(payload.get("name") or "").strip().lower()
        role = str(payload.get("role") or "operator").strip().lower()
        if not NAME.fullmatch(name):
            raise HTTPException(
                status_code=400, detail="an agent's name is 2–41 characters of lowercase letters, digits and dash"
            )
        if role not in ROLES:
            raise HTTPException(status_code=400, detail=f"role must be one of {', '.join(ROLES)}")
        wanted = payload.get("grants") or {}
        if not isinstance(wanted, dict):
            raise HTTPException(status_code=400, detail="grants must be an object of grant to rung")
        for grant, mode in wanted.items():
            if grant not in GRANTS or mode not in MODES:
                raise HTTPException(
                    status_code=400, detail=f"grants name a grant ({', '.join(GRANTS)}) at a rung ({', '.join(MODES)})"
                )
        token = tokens.mint()
        now = time.time()
        try:
            await app.state.store.make_agent(
                name=name,
                token_hash=tokens.digest(token),
                role=role,
                shadow=bool(payload.get("shadow")),
                by=who.actor,
                at=now,
            )
            for grant, mode in wanted.items():
                await app.state.store.set_grant(name, str(grant), str(mode), by=who.actor, at=now)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        made = await app.state.store.agent_by_name(name)
        if made is None:  # pragma: no cover — it was made, and named, two lines above
            raise RuntimeError(f"agent {name!r} is not there after it was made")
        logger.info("agent %s made by %s (role %s)", name, who.actor, role)
        return {
            "agent": await _agent_view(made),
            "token": token,
            "note": (
                "shown once: it is stored as a digest and cannot be read back. "
                "Lost? reissue one to this agent (hookstack agent token); the old one stops."
            ),
        }

    @app.post("/v1/agents/{name}/token", dependencies=[Depends(_admin)])
    async def reissue_token(name: str, request: Request) -> dict[str, Any]:
        """A new token for the same agent. For one that leaked or was lost: the
        old token stops the moment this answers, and nothing else changes —
        not its grants, not its name, not its record."""
        who = request.state.who
        token = tokens.mint()
        row = await app.state.store.reissue(name, token_hash=tokens.digest(token), by=who.actor, at=time.time())
        if row is None:
            raise HTTPException(status_code=404, detail=f"no live agent called {name!r}")
        logger.info("agent %s re-tokened by %s", name, who.actor)
        return {"agent": await _agent_view(row), "token": token}

    @app.post("/v1/agents/{name}/revoke", dependencies=[Depends(_admin)])
    async def revoke_agent(name: str, request: Request) -> dict[str, Any]:
        """Revoke an agent. Its token stops at once; its record stays."""
        who = request.state.who
        row = await app.state.store.revoke_agent(name, by=who.actor, at=time.time())
        if row is None:
            raise HTTPException(status_code=404, detail=f"no live agent called {name!r}")
        logger.info("agent %s revoked by %s", name, who.actor)
        await _let_go(name)
        return {"revoked": True, "agent": await _agent_view(row)}

    async def _let_go(name: str) -> None:
        """Release every card an agent is holding at the pipe: it was stopped, or lost `hold`.

        An agent that can no longer answer for a card does not keep it from
        people for the rest of its window. Best effort, and safe to lose: a pipe
        that does not hear this sends each card when its own clock runs out.
        """
        with contextlib.suppress(Far):
            await app.state.stack.post("relay", "/holds", {"by": f"agent:{name}", "move": "release"}, admin=True)

    @app.put("/v1/agents/{name}/grants/{grant}", dependencies=[Depends(_admin)])
    async def set_grant(name: str, grant: str, request: Request) -> dict[str, Any]:
        """Put one grant at one rung: a person's hand on the leash, logged as such."""
        who = request.state.who
        if grant not in GRANTS:
            raise HTTPException(status_code=404, detail=f"no grant {grant!r}: {', '.join(GRANTS)}")
        mode = str((await _body(request)).get("mode") or "").strip().lower()
        if mode not in MODES:
            raise HTTPException(status_code=400, detail=f"mode must be one of {', '.join(MODES)}")
        row = await app.state.store.set_grant(name, grant, mode, by=who.actor, at=time.time())
        if row is None:
            raise HTTPException(status_code=404, detail=f"no live agent called {name!r}")
        if grant == "hold" and mode != "enforce":
            await _let_go(name)
        return {"agent": await _agent_view(row)}

    # ── the leash page ────────────────────────────────────────────────────

    async def _at_the_page(request: Request) -> Principal | None:
        """Who is at the page: the key in a header, or in the browser's own envelope."""
        typed = _browser_key(request.headers)
        return await resolve(settings, app.state.store, {"X-Admin-Token": typed} if typed else request.headers)

    def _ask_for_the_key() -> HTMLResponse:
        return HTMLResponse(_ASK_FOR_THE_KEY, status_code=401, headers={"WWW-Authenticate": _BROWSER_PROMPT})

    @app.get("/", response_class=HTMLResponse)
    async def page(request: Request) -> Response:
        """For a person: who may act, on what, and what was done.

        A browser cannot put a header on a navigation, so this ONE route also
        takes the key the way a browser offers one: its own prompt, answered
        with any name and the key as the password. Only here — an operation
        still wants a header, and nothing else reads that envelope. The prompt
        is shown to a caller holding nothing; a read key still gets the page.
        """
        typed = _browser_key(request.headers)
        who = await _at_the_page(request)
        if who is None or (settings.admin_token and not who.admin and not (typed or offered(request.headers))):
            return _ask_for_the_key()
        request.state.who = who
        return HTMLResponse(await _page(app.state, who))

    @app.post("/")
    async def hold(request: Request) -> Response:
        """The page's own two moves: one grant to one rung, and revoke.

        For a person with no terminal — on a phone, reading the record that
        calls for the emergency stop, which should therefore be on the same
        page. Making an agent stays on the command line: its token is shown
        once and has to be kept somewhere, and a page is not where a secret is
        kept. The key arrives exactly as for the page; what the body carries is
        the seal (`app.state.seal`), which no other site can read.
        """
        who = await _at_the_page(request)
        if who is None:
            return _ask_for_the_key()
        if who.kind != PERSON or not who.admin:
            raise HTTPException(status_code=403, detail="the leash needs a person holding the admin key")
        # A handful of fields, URL-encoded: read here rather than through a
        # form library, which would be a fifth dependency for four lines.
        raw = await request.body()
        if len(raw) > 4096:
            raise HTTPException(status_code=413, detail="a form on this page is a few fields")
        form = dict(parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True))
        if form.get("csrf") != app.state.seal:
            raise HTTPException(status_code=400, detail="the page's seal did not match: open the page again")
        name, move = form.get("agent", ""), form.get("move", "")
        grant, mode = form.get("grant", ""), form.get("mode", "")
        # What the page says when it will not move is a sentence written HERE.
        # Never an exception's text: one raised further in may name a path or a
        # library, and this answer is HTML in a person's browser.
        now, gone = time.time(), f"no live agent called {name!r}"
        if move == "revoke":
            moved = await app.state.store.revoke_agent(name, by=who.actor, at=now)
            problem = gone if moved is None else ""
        elif move == "grant" and grant in GRANTS and mode in MODES:
            moved = await app.state.store.set_grant(name, grant, mode, by=who.actor, at=now)
            problem = gone if moved is None else ""
        else:
            problem = "no such move: the page offers one grant at one rung, and revoke"
        if problem:
            return HTMLResponse(await _page(app.state, who, notice=problem), status_code=400)
        if move == "revoke" or (grant == "hold" and mode != "enforce"):
            await _let_go(name)
        logger.info("%s %s by %s, from the page", move, name, who.actor)
        return RedirectResponse("/", status_code=303)  # see it again, empty-handed: a refresh posts nothing twice

    return app


# ── helpers ─────────────────────────────────────────────────────────────────


def _view(op: Any, ladder: dict[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": op.name,
        "kind": op.kind,
        "summary": op.summary.strip(),
        "args": {arg.name: {"type": arg.type, "required": arg.required} for arg in op.args},
    }
    if op.grant:
        out.update(grant=op.grant, mode=ladder.get(op.grant, "off"), shadow=op.shadow)
    return out


async def _body(request: Request) -> dict[str, Any]:
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail=f"body larger than {MAX_BODY_BYTES} bytes")
    try:
        parsed = json.loads(body or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="body is not JSON") from None
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="body is not an object")
    return parsed


def _browser_key(headers: Any) -> str:
    """The password of an `Authorization: Basic` header — the browser's prompt,
    answered — or "" when the header is anything else or is not well formed."""
    scheme, _, rest = str(headers.get("authorization") or "").partition(" ")
    if scheme.lower() != "basic":
        return ""
    try:
        return base64.b64decode(rest.strip(), validate=True).decode("utf-8").partition(":")[2].strip()
    except (ValueError, UnicodeDecodeError):
        return ""


def _truthy(value: str) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _far_status(far: Far) -> int:
    # A 400 is the caller's argument, whoever refused it: the service, or this
    # door before it sent anything. Any other refusal is the far side's.
    return far.status if far.status in (400, 404) else 503 if far.status == 0 else 502


# ── the page ────────────────────────────────────────────────────────────────
# A list, not a board: server-rendered, no script, nothing to install. The
# boards are where a person watches; this is where they see the leash.

_STYLE = """
  :root { --bg: #f4f6f9; --surface: #fff; --border: #dde2ea; --soft: #eaedf2; --field: #cdd4df; --text: #1b2230;
    --muted: #5b6677; --ok: #137a3e; --warn: #9a5800; --bad: #c9262c; --off: #8b94a3; --on-text: #fff;
    color-scheme: light dark; }
  @media (prefers-color-scheme: dark) { :root { --bg: #0b0e14; --surface: #11151d; --border: #1f2530; --soft: #171c26;
    --field: #2c3544; --text: #d7dde6; --muted: #8b94a3; --ok: #3dd68c; --warn: #f5a524; --bad: #e5484d; --off: #6b7482;
    --on-text: #0b0e14; } }
  body { margin: 0; padding: 24px 18px 64px; max-width: 1080px; margin-inline: auto;
    font: 14px/1.55 -apple-system, "PingFang SC", "Segoe UI", sans-serif; color: var(--text); background: var(--bg); }
  h1 { font-size: 20px; margin: 0 0 4px; } h2 { font-size: 15px; margin: 30px 0 10px; color: var(--text); }
  p, li { color: var(--muted); } .lead { margin: 0 0 18px; }
  table { width: 100%; border-collapse: collapse; background: var(--surface); border: 1px solid var(--border);
    border-radius: 10px; }
  th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--soft); vertical-align: top; }
  th { font-size: 12px; color: var(--muted); font-weight: 500; } tr:last-child td { border-bottom: 0; }
  .mono { font-family: ui-monospace, "SF Mono", Menlo, Consolas, monospace; font-size: 12.5px; }
  .pill { display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: 11.5px; margin: 1px 2px 1px 0;
    border: 1px solid var(--border); background: var(--surface); }
  .enforce { color: var(--ok); border-color: var(--ok); } .shadow { color: var(--warn); border-color: var(--warn); }
  .off { color: var(--off); } .bad { color: var(--bad); } .ok { color: var(--ok); }
  .empty { padding: 14px; color: var(--muted); } .note { font-size: 12.5px; margin: 8px 0 0; }
  td:first-child, .pill, .who { white-space: nowrap; }
  summary { cursor: pointer; color: var(--muted); margin: 10px 0 8px; }
  form { display: flex; flex-wrap: wrap; gap: 10px; align-items: end; margin: 0 0 6px; }
  label { display: grid; gap: 3px; font-size: 12px; color: var(--muted); }
  select, button { font: inherit; padding: 7px 11px; border: 1px solid var(--field); border-radius: 8px;
    background: var(--surface); color: var(--text); min-height: 36px; }
  button { background: var(--text); border-color: var(--text); color: var(--on-text); cursor: pointer; }
  details button { background: var(--bad); border-color: var(--bad); color: #fff; }
  @media (max-width: 640px) { table, thead, tbody, tr, td, th { display: block; } thead { display: none; }
    tr { padding: 10px 0; border-bottom: 1px solid var(--soft); } td { border: 0; padding: 2px 10px; } }
"""

# What a browser shows when nobody is holding the key: the prompt itself, and
# this page under it if it is cancelled. No form: the key never crosses a page.
_BROWSER_PROMPT = 'Basic realm="hookstack", charset="UTF-8"'
_ASK_FOR_THE_KEY = (
    "<!doctype html><html lang=en><head><meta charset=utf-8>"
    "<meta name=viewport content='width=device-width,initial-scale=1'>"
    f"<title>hookstack · the operator's door</title><style>{_STYLE}</style></head><body>"
    "<h1>The operator's door</h1>"
    "<p class=lead>This page is the leash: who may act on this stack, on what, and what was done. "
    "It needs the admin key, which your browser has just asked for — "
    "any name, and the key as the password.</p>"
    "<p>The key is never on a page and never in an address. "
    "The same key works the leash from a terminal:</p>"
    "<p class=mono>hookstack agent list</p></body></html>"
)


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _when(stamp: Any) -> str:
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(float(stamp))) if stamp else "—"
    except (TypeError, ValueError):
        return "—"


def _hold(state: Any, live: list[str]) -> list[str]:
    """The page's two moves, as forms. They carry the seal, never the key."""
    if not live:
        return ["<h2>Hold the leash</h2><p class=empty>No live agent to move.</p>"]
    seal = _esc(state.seal)
    who = "".join(f"<option>{_esc(name)}</option>" for name in live)
    grants = "".join(f"<option>{grant}</option>" for grant in GRANTS)
    rungs = "".join(f"<option>{mode}</option>" for mode in MODES)
    hidden = f'<input type=hidden name=csrf value="{seal}">'
    return [
        "<h2>Hold the leash</h2>",
        f'<form method=post action="/">{hidden}<label>agent<select name=agent>{who}</select></label>'
        f"<label>grant<select name=grant>{grants}</select></label>"
        f"<label>rung<select name=mode>{rungs}</select></label>"
        "<input type=hidden name=move value=grant><button>Put this grant at this rung</button></form>",
        "<details><summary>Stop an agent altogether</summary>"
        f'<form method=post action="/">{hidden}<input type=hidden name=move value=revoke>'
        f"<label>agent<select name=agent>{who}</select></label>"
        "<button>Revoke — its token stops at once, and its name is never reused</button></form></details>",
        "<p class=note>Making an agent, and reissuing a lost token, stay on the command line: the token is shown "
        "once and has to be kept, and a page is not where a secret is kept.</p>",
    ]


def _leash_detail(detail: Any) -> str:
    """A leash line's detail in words: `rule → enforce`, `role operator, in shadow`."""
    try:
        got = json.loads(detail) if isinstance(detail, str) else dict(detail or {})
    except ValueError:
        return ""
    if "grant" in got:
        return f"{got['grant']} → {got.get('mode')}"
    if "role" in got:
        return f"role {got.get('role')}, {'in shadow' if got.get('shadow') else 'at enforce'}"
    return ""


def _pills(grants: dict[str, str]) -> str:
    return "".join(f'<span class="pill {mode}">{_esc(grant)} · {_esc(mode)}</span>' for grant, mode in grants.items())


def _table(headers: tuple[str, ...], rows: list[str]) -> str:
    # A time without its zone is a guess: the page says which one it printed.
    zone = time.strftime("%Z").strip() or "UTC"
    head = "".join(f"<th>{_esc(f'when · {zone}' if label == 'when' else label)}</th>" for label in headers)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>"


def _row(*cells: str) -> str:
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


async def _page(state: Any, who: Principal, notice: str = "") -> str:
    store: Store = state.store
    out = [
        "<!doctype html><html lang=en><head><meta charset=utf-8>",
        "<meta name=viewport content='width=device-width,initial-scale=1'>",
        f"<title>hookstack · the operator's door</title><link rel=icon href='data:,'>"
        f"<style>{_STYLE}</style></head><body>",
        "<h1>The operator's door</h1>",
        "<p class=lead>Who may act on this stack, on what, and what was done. "
        f"You are <span class=mono>{_esc(who.actor)}</span>.</p>",
    ]
    if notice:
        out.append(f"<p class=bad>{_esc(notice)}</p>")
    if who.kind == PERSON and who.admin:
        out.append("<h2>Agents, and what each may do</h2>")
        agents = await store.agents()
        live = []
        if agents:
            rows = []
            for row in agents:
                grants = ladder_for(str(row["role"]), bool(row["shadow"]), await store.grants_of(int(row["id"])))
                name = f"<span class=mono>{_esc(row['name'])}</span>"
                if row.get("revoked_at") is None:
                    live.append(str(row["name"]))
                else:
                    name += " · <span class=bad>revoked</span>"
                role = f"{_esc(row['role'])}{' · starts in shadow' if row['shadow'] else ''}"
                made = f"{_when(row['created_at'])} by {_esc(row['created_by'] or '—')}"
                rows.append(_row(name, role, _pills(grants), made, _when(row["last_used_at"])))
            out.append(_table(("agent", "role", "grants", "made", "last used"), rows))
        else:
            out.append(
                "<p class=empty>No agent has been made. "
                "<span class=mono>hookstack agent make &lt;name&gt;</span> makes one.</p>"
            )
        # The leash's own record: every change to an agent, by whose hand.
        lines = await store.leash(limit=30)
        out.append("<h2>The leash, as it was held</h2>")
        if lines:
            rows = [
                _row(
                    _when(line["at"]),
                    f"<span class=mono>{_esc(line['by'])}</span>",
                    f"<span class=mono>{_esc(line['agent'])}</span>",
                    _esc(line["action"]),
                    _esc(_leash_detail(line.get("detail"))),
                )
                for line in lines
            ]
            out.append(_table(("when", "by", "agent", "what", "detail"), rows))
        else:
            out.append("<p class=empty>Nothing has been changed through the leash.</p>")
        out += _hold(state, live)
    else:
        out.append("<h2>The leash</h2><p>Making, revoking and granting agents needs a person with the admin key.</p>")

    out.append("<h2>What is waiting</h2>")
    listing = await state.door.call("list_work", {}, who)
    result: dict[str, Any] = listing.get("result") or {}
    items: list[dict[str, Any]] = result.get("items") or []
    if items:
        rows = []
        for item in items:
            marks = []
            if item.get("taken"):
                marks.append(f"taken by {_esc(item['taken']['by'])}")
            if item.get("handed_over"):
                marks.append(f"<span class=bad>handed to people by {_esc(item['handed_over']['by'])}</span>")
            what = f"{_esc(item['why'])}<br><span class=mono>{_esc(item['key'])}</span>"
            asked = _esc("; ".join(item.get("asked") or [])[:120])
            rows.append(_row(_when(item["since"]), what, _esc(item["where"]), asked, " · ".join(marks)))
        out.append(_table(("since", "what", "where", "asked", "state"), rows))
    elif result.get("problems"):
        # An unread service is not an empty one: said here, where a person
        # would otherwise read "nothing is waiting" and stop.
        out.append("<p class=empty>Nothing is waiting on the services that answered.</p>")
    else:
        out.append("<p class=empty>Nothing is waiting.</p>")
    for problem in result.get("problems") or []:
        line = f"not read — {_esc(problem['service'])}: {_esc(problem['detail'])}"
        out.append(f'<p class="bad mono">{line}</p>')

    out.append("<h2>What was done through this door</h2>")
    actions = await state.door.call("list_actions", {"limit": 40}, who)
    rows = []
    for row in (actions.get("result") or {}).get("rows") or []:
        tone = "ok" if row["outcome"] == "acted" else "bad" if row["outcome"] == "refused" else ""
        outcome = f"<span class={tone}>{_esc(row['outcome'])}</span>" if tone else _esc(row["outcome"])
        if row["mode"] != "enforce":
            outcome += f" · {_esc(row['mode'])}"
        # On what, and why: the two things a person raising a grant reads first.
        target = str(row.get("target") or "")
        what = (f"<span class=mono>{_esc(target[:120])}</span><br>" if target else "") + _esc(
            str(row.get("reason") or "")[:200]
        )
        told = _esc(str((row.get("detail") or {}).get("told") or "")[:200])
        actor = f'<span class="mono who">{_esc(row["actor"])}</span>'
        rows.append(_row(_when(row["at"]), actor, _esc(row["operation"]), outcome, what, told))
    if rows:
        out.append(_table(("when", "who", "operation", "outcome", "on what, and why", "what the service said"), rows))
    else:
        out.append("<p class=empty>Nothing has been written through this door.</p>")
    out.append(f"<p>hookstack {_esc(__version__)}</p></body></html>")
    return "".join(out)
