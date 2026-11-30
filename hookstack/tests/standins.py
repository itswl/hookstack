"""The three services as the door sees them — stand-ins speaking their doors.

The door federates over HTTP, so a test of it that only mocks `Stack` proves
the door agrees with itself. These stand behind the door's real HTTP client
instead (one transport, routing by host name) and answer the same paths, the
same headers and the same payloads the real services answer — including the
refusals: a hash that is not the proposal's, a token that is the wrong one, a
run that is still going.

They are not the services. What they pin is the CONTRACT the door relies on,
which is the part a unit test can hold; whether the real services still keep
it is the stack smoke's to say, against the real images.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

READ, ADMIN = "X-Read-Token", "X-Admin-Token"
# `hookrelay.actions.OPERATOR_KINDS`: what the pipe's write-down door admits.
PRESS_KINDS = (
    "silence",
    "followup",
    "approve",
    "useful",
    "useless",
    "remember",
    "handoff",
    "reject",
    "retry",
    "rule_condition",
    "label",
)
Handler = Callable[[Request], Awaitable[Response]]
# The services' clock, read once: everything a test parks is parked relative to it.
NOW = time.time()


def _refused(detail: str, status: int) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


def _guard(check: Callable[[Request], Response | None]) -> Callable[[Handler], Handler]:
    """Every route of a service answers through the service's own token check."""

    def wrap(handler: Handler) -> Handler:
        async def entry(request: Request) -> Response:
            refused = check(request)
            return refused if refused is not None else await handler(request)

        return entry

    return wrap


def _digest(steps: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(steps, sort_keys=True).encode()).hexdigest()


class Node:
    """An investigator node's console doors: work, runs, proposals, the library."""

    def __init__(self, token: str = "node-secret") -> None:
        self.token = token
        self.runs: dict[str, dict[str, Any]] = {}
        self.proposals: dict[str, dict[str, Any]] = {}
        self.suggestions: dict[str, dict[str, Any]] = {}
        self.skills: dict[str, dict[str, Any]] = {}
        self.rulings: list[dict[str, Any]] = []
        self.writes: list[tuple[str, dict[str, Any]]] = []
        # Investigations offered to an investigator outside the node (the
        # `external` runtime), by session, each with the brief a taker is handed.
        self.offers: dict[str, dict[str, Any]] = {}
        # A test's switch: the proposal file was rewritten between the listing
        # and the press, so the hash the press names is no longer the row's.
        self.race = False
        g = _guard(self.check)
        self.app = Starlette(
            routes=[
                Route("/v1/work", g(self.work), methods=["GET"]),
                Route("/v1/runs/{session}", g(self.run), methods=["GET"]),
                Route("/v1/runs/{session}/ruling", g(self.rule_run), methods=["POST"]),
                Route("/v1/runs/{session}/retry", g(self.retry_run), methods=["POST"]),
                Route("/v1/runs/{session}/handoff", g(self.handoff), methods=["POST"]),
                Route("/v1/offers", g(self.offered), methods=["GET"]),
                Route("/v1/runs/{session}/take", g(self.take), methods=["POST"]),
                Route("/v1/runs/{session}/report", g(self.report), methods=["POST"]),
                Route("/v1/remediations", g(self.remediations), methods=["GET"]),
                Route("/v1/remediations/{ident}/approve", g(self.approve), methods=["POST"]),
                Route("/v1/remediations/{ident}/reject", g(self.reject), methods=["POST"]),
                Route("/v1/rulings", g(self.rule_condition), methods=["POST"]),
                Route("/v1/memory/suggestions", g(self.suggestions_open), methods=["GET"]),
                Route("/v1/memory/suggestions/{ident}/accept", g(self.remember), methods=["POST"]),
                Route("/v1/memory/suggestions/{ident}/dismiss", g(self.forget), methods=["POST"]),
                Route("/v1/skills", g(self.skills_list), methods=["GET"]),
                Route("/v1/skills/{name}/review", g(self.review), methods=["POST"]),
                Route("/v1/skills/{name}/proposal", g(self.skill_proposal), methods=["GET"]),
                Route("/v1/skills/{name}/proposal/{verdict}", g(self.decide_proposal), methods=["POST"]),
                Route("/v1/skills/{name}", g(self.skill), methods=["GET", "PUT", "DELETE"]),
                Route("/sessions/{session}/continue", g(self.follow_up), methods=["POST"]),
                Route("/sessions/{session}/stop", g(self.stop), methods=["POST"]),
                Route("/v1/budget", g(self.budget), methods=["GET"]),
                Route("/v1/automation", g(self.automation), methods=["GET"]),
            ]
        )

    def check(self, request: Request) -> Response | None:
        """The real node's rule is the method, not a route list: the in-node
        agent's bearer opens GET and nothing else; the console's opens all."""
        if not self.token:
            return None
        bearer = request.headers.get("Authorization")
        if bearer == f"Bearer {self.token}":
            return None
        if request.method == "GET" and bearer == "Bearer in-node-agent":
            return None
        return _refused("invalid or missing bearer token", 401)

    async def _write(self, request: Request) -> dict[str, Any]:
        raw = await request.body()
        body: dict[str, Any] = json.loads(raw) if raw.strip() else {}
        self.writes.append((request.url.path, body))
        return body

    # ── what a test sets up ──────────────────────────────────────────────

    def park_run(
        self, session: str, *, status: str = "completed", title: str = "disk 94%", **meta: Any
    ) -> dict[str, Any]:
        run = {
            "session_key": session,
            "status": status,
            "created_at": NOW - 600,
            "finished_at": NOW - 500 if status != "running" else None,
            "cost_usd": 0.42,
            "model": "m",
            "text": f"report of {session}",
            "turns": [{"message": "go", "cost_usd": 0.42}],
            "ruling": "",
            "ruled_by": "",
            "meta": {"title": title, **meta},
        }
        self.runs[session] = run
        return run

    def offer(self, session: str, *, title: str = "disk 94% on db-1", brief: str = "", minutes: float = 5) -> None:
        """A turn on offer, as a node on the `external` runtime would list it."""
        now = time.time()
        self.offers[session] = {
            "session": session,
            "since": round(now, 3),
            "taken_by": "",
            "taken_at": None,
            "until": round(now + minutes * 60, 3),
            "title": title,
            "brief": brief or f"Title: {title}\n\nInvestigate, read-only, and report.",
        }

    async def offered(self, request: Request) -> Response:
        rows = [{key: value for key, value in row.items() if key != "brief"} for row in self.offers.values()]
        return JSONResponse({"runtime": "external" if self.offers else "claude", "offers": rows})

    _NOT_OFFERED = (
        "nothing is on offer under that session: this node runs its own engine, the offer lapsed, "
        "or the investigation was already answered"
    )

    async def take(self, request: Request) -> Response:
        row = self.offers.get(request.path_params["session"])
        body = await self._write(request)
        by = str(body.get("by") or "")
        if row is None:
            return _refused(self._NOT_OFFERED, 404)
        if row["taken_by"] not in ("", by):
            return _refused(f"{row['taken_by']} has taken that investigation: it is theirs to report on", 409)
        if not row["taken_by"]:
            row.update(taken_by=by, taken_at=round(time.time(), 3), until=None)
        return JSONResponse(
            {"session": row["session"], "brief": row["brief"], "taken_by": by, "taken_at": row["taken_at"]}
        )

    async def report(self, request: Request) -> Response:
        session = request.path_params["session"]
        row = self.offers.get(session)
        body = await self._write(request)
        by = str(body.get("by") or "")
        if not by or bool(body.get("text")) == bool(body.get("failure")):
            return _refused("by is required, and exactly one of text and failure", 400)
        if row is None:
            return _refused(self._NOT_OFFERED, 404)
        if row["taken_by"] != by:
            holder = row["taken_by"]
            said = (
                f"{holder} has taken that investigation: it is theirs to report on"
                if holder
                else ("nobody has taken that investigation: take it before reporting on it")
            )
            return _refused(said, 409)
        del self.offers[session]
        return JSONResponse({"reported": True, "sessionKey": session, "unaudited": True})

    def park_proposal(self, session: str, *, refusal: str = "", steps: list[dict[str, Any]] | None = None) -> str:
        steps = steps or [{"action": "look", "command": "df -h", "target": "node-3", "risk": "low"}]
        ident = hashlib.sha1(session.encode()).hexdigest()[:10]  # noqa: S324 — a stand-in's id
        self.proposals[ident] = {
            "id": ident,
            "session_key": session,
            "created_at": NOW - 400,
            "status": "proposed",
            "steps": steps,
            "hash": _digest(steps),
            "refusal": refusal,
            "expired": False,
            "cooling": "",
        }
        self.runs.setdefault(session, self.park_run(session))["meta"]["remediation_proposal"] = ident
        return ident

    def park_suggestion(self, session: str, line: str = "db-1: /data and / are one filesystem") -> str:
        ident = f"s{len(self.suggestions) + 1}"
        self.suggestions[ident] = {"id": ident, "line": line, "status": "open", "session": session}
        return ident

    # ── the work board, derived as the real one derives it ───────────────

    def work_items(self) -> list[dict[str, Any]]:
        items = []
        for session, run in self.runs.items():
            open_: list[dict[str, Any]] = []
            state = "executing" if run["status"] == "running" else "done"
            proposal = run["meta"].get("remediation_proposal")
            if proposal and self.proposals[proposal]["status"] == "proposed":
                open_.append({"kind": "approve", "ref": proposal, "text": "df -h", "session": session})
                state = "waiting_approval"
            open_ += [
                {"kind": "memory", "ref": row["id"], "text": row["line"], "session": session}
                for row in self.suggestions.values()
                if row["status"] == "open" and row["session"] == session
            ]
            if not run["ruling"] and run["status"] == "completed":
                open_.append({"kind": "ruling", "ref": session, "text": "was this worth it?", "session": session})
            if run["status"] == "failed":
                state = "needs_human"
            items.append(
                {
                    "work_id": session,
                    "title": run["meta"].get("title", ""),
                    "state": state,
                    "sessions": [session],
                    "open": open_,
                    "cost_usd": run["cost_usd"],
                    "turns": len(run["turns"]),
                    "updated_at": run["finished_at"] or run["created_at"],
                    "first_result_at": run["finished_at"],
                }
            )
        return items

    # ── the doors ────────────────────────────────────────────────────────

    async def work(self, request: Request) -> Response:
        return JSONResponse({"counts": {}, "items": self.work_items()})

    async def run(self, request: Request) -> Response:
        found = self.runs.get(request.path_params["session"])
        return JSONResponse(found) if found else _refused("session not found", 404)

    async def rule_run(self, request: Request) -> Response:
        run = self.runs.get(request.path_params["session"])
        if run is None:
            return _refused("session not found", 404)
        body = await self._write(request)
        if body.get("ruling") not in ("useful", "useless"):
            return _refused("ruling must be useful or useless, or empty to clear it", 400)
        if (
            str(body.get("by") or "").startswith("agent:")
            and run["ruling"]
            and not run["ruled_by"].startswith(("agent:", "patrol:"))
        ):
            return _refused("a person already ruled this investigation: an agent's ruling does not cover it", 409)
        run.update(ruling=body["ruling"], ruled_by=str(body.get("by") or ""))
        consequence = "withdrew 1 runbook this run taught" if run["ruling"] == "useless" else ""
        return JSONResponse({"ruling": body["ruling"], "consequence": consequence})

    async def retry_run(self, request: Request) -> Response:
        run = self.runs.get(request.path_params["session"])
        if run is None:
            return _refused("session not found", 404)
        if run["status"] != "failed":
            return _refused("only a failed investigation is retried", 400)
        body = await self._write(request)
        run["status"] = "running"
        return JSONResponse(
            {
                "status": "retrying",
                "sessionKey": run["session_key"],
                "runId": "r2",
                "resumed": True,
                "attempt": int(run["meta"].get("retries") or 1) + 1,
                "by": body.get("by"),
            }
        )

    async def handoff(self, request: Request) -> Response:
        run = self.runs.get(request.path_params["session"])
        if run is None:
            return _refused("session not found", 404)
        if not run["finished_at"]:
            return _refused("the run is still going", 409)
        body = await self._write(request)
        if run["meta"].get("handed_off_at"):
            return _refused("already handed off", 409)
        run["meta"].update(handed_off_at=NOW, handed_off_by=str(body.get("by") or "console")[:120])
        return JSONResponse({"handed_off": True, "session": run["session_key"], "event_id": 77})

    async def remediations(self, request: Request) -> Response:
        return JSONResponse({"proposals": list(self.proposals.values())})

    async def approve(self, request: Request) -> Response:
        row = self.proposals.get(request.path_params["ident"])
        if row is None:
            return _refused("no such proposal", 404)
        if row["status"] != "proposed":
            return _refused(f"proposal is {row['status']}, not proposed", 409)
        body = await self._write(request)
        if body.get("hash") != row["hash"] or self.race:
            return _refused("this proposal is not the one that was read. Nothing ran.", 409)
        if row["refusal"]:
            code = 403 if "allowlist" in row["refusal"] else 409
            return _refused(f"step 'look': {row['refusal']}", code)
        row.update(status="executed", approved_by=str(body.get("by") or "console"), approved_note=body.get("note", ""))
        return JSONResponse({"approved": True, "id": row["id"], "status": row["status"]})

    async def reject(self, request: Request) -> Response:
        row = self.proposals.get(request.path_params["ident"])
        if row is None:
            return _refused("no such proposal", 404)
        if row["status"] != "proposed":
            return _refused(f"proposal is {row['status']}, not proposed", 409)
        body = await self._write(request)
        row.update(status="rejected", resolved_at=NOW)
        if body.get("by"):
            row["rejected_by"] = str(body["by"])[:120]
        return JSONResponse({"rejected": True, "id": row["id"]})

    async def rule_condition(self, request: Request) -> Response:
        body = await self._write(request)
        if body.get("verdict") not in ("worth_it", "not_worth_it"):
            return _refused("verdict must be worth_it or not_worth_it", 400)
        self.rulings.append(body)
        return JSONResponse({"recorded": True, "ruled_by": body.get("by", "operator:console"), "standing": True})

    async def suggestions_open(self, request: Request) -> Response:
        return JSONResponse({"open": [row for row in self.suggestions.values() if row["status"] == "open"]})

    async def _resolve_suggestion(
        self, request: Request, status: str
    ) -> tuple[dict[str, Any], dict[str, Any]] | Response:
        row = self.suggestions.get(request.path_params["ident"])
        body = await self._write(request)
        if row is None or row["status"] != "open":
            return _refused("no such open suggestion", 404)
        row.update(status=status, resolved_by=str(body.get("by") or ""))
        return row, body

    async def remember(self, request: Request) -> Response:
        done = await self._resolve_suggestion(request, "accepted")
        return done if isinstance(done, Response) else JSONResponse({"accepted": True, "line": done[0]["line"]})

    async def forget(self, request: Request) -> Response:
        done = await self._resolve_suggestion(request, "dismissed")
        return done if isinstance(done, Response) else JSONResponse({"dismissed": True})

    async def skills_list(self, request: Request) -> Response:
        return JSONResponse([{"name": name, **row} for name, row in self.skills.items()])

    async def skill(self, request: Request) -> Response:
        name = request.path_params["name"]
        if request.method == "PUT":
            body = await self._write(request)
            if not name or not name.replace("-", "").replace("_", "").replace("/", "").isalnum():
                return _refused("a runbook's name is letters, digits, dash, underscore or slash", 400)
            self.skills[name] = {"content": body["content"], "reviewed": True, "by": body.get("by", "operator")}
            return JSONResponse({"saved": True, "name": name, "layer": "project", "bytes": len(body["content"])})
        row = self.skills.get(name)
        if row is None:
            return _refused("skill not found", 404)
        if request.method == "DELETE":
            del self.skills[name]
            return JSONResponse({"deleted": True, "name": name})
        return JSONResponse({"name": name, "content": row["content"]})

    async def review(self, request: Request) -> Response:
        row = self.skills.get(request.path_params["name"])
        if row is None:
            return _refused("skill not found", 404)
        body = await self._write(request)
        row.update(reviewed=True, reviewed_by=str(body.get("by") or "operator"))
        return JSONResponse({"reviewed": True, "name": request.path_params["name"]})

    async def skill_proposal(self, request: Request) -> Response:
        row = self.skills.get(request.path_params["name"])
        if row is None or not row.get("proposal"):
            return _refused("no proposal", 404)
        return JSONResponse({"name": request.path_params["name"], "content": row["proposal"]})

    async def decide_proposal(self, request: Request) -> Response:
        name, verdict = request.path_params["name"], request.path_params["verdict"]
        row = self.skills.get(name)
        if row is None or not row.get("proposal") or verdict not in ("approve", "reject"):
            return _refused("no proposal", 404)
        await self._write(request)
        row.pop("proposal")
        decided = "applied" if verdict == "approve" else "rejected"
        return JSONResponse({decided: True, "name": name})

    async def follow_up(self, request: Request) -> Response:
        run = self.runs.get(request.path_params["session"])
        if run is None:
            return _refused("session not found", 404)
        if run["status"] == "running":
            return _refused("a turn is already running", 409)
        body = await self._write(request)
        if not str(body.get("message") or "").strip():
            return _refused("message must not be empty", 400)
        run.update(status="running", finished_at=None)
        return JSONResponse({"runId": "r3", "sessionKey": run["session_key"]})

    async def stop(self, request: Request) -> Response:
        run = self.runs.get(request.path_params["session"])
        if run is None:
            return _refused("session not found", 404)
        if run["status"] != "running":
            return _refused("no turn is running", 409)
        await self._write(request)
        run["status"] = "failed"
        return JSONResponse({"status": "stopping", "sessionKey": run["session_key"]})

    async def budget(self, request: Request) -> Response:
        return JSONResponse({"worth": "2 investigations, $0.84 — none ruled yet", "ruled_by_agents": 0})

    async def automation(self, request: Request) -> Response:
        return JSONResponse([])


class Judge:
    """The judge's ledger doors. One token: when it is unset the reads are open
    and the writes are disabled, exactly as the real judge has it."""

    IMPORTANCE = ("critical", "high", "medium", "low")

    def __init__(self, token: str = "judge-read") -> None:
        self.token = token
        self.rows: dict[int, dict[str, Any]] = {}
        self.writes: list[tuple[str, dict[str, Any]]] = []
        g = _guard(self.check)
        self.app = Starlette(
            routes=[
                Route("/judgements/{ident}", g(self.one), methods=["GET"]),
                Route("/correlations/{correlation}/judgement", g(self.by_correlation), methods=["GET"]),
                Route("/disagreements", g(self.disagreements), methods=["GET"]),
                Route("/judgements/{ident}/label", g(self.label), methods=["POST"]),
                Route("/judgements/{ident}/ruling", g(self.ruling), methods=["POST"]),
                Route("/status", g(self.status), methods=["GET"]),
            ]
        )

    def check(self, request: Request) -> Response | None:
        if not self.token:
            if request.method != "GET":
                return _refused("endpoint disabled: set the read token to enable it", 403)
            return None
        offered = request.headers.get(READ) or request.headers.get("authorization", "").removeprefix("Bearer ")
        if offered != self.token:
            return _refused("read token required", 401)
        return None

    def verdict(self, *, title: str, correlation: str, level: str = "warning", importance: str = "high") -> int:
        ident = max(self.rows, default=0) + 1
        self.rows[ident] = {
            "id": ident,
            "received_at": NOW - 900,
            "title": title,
            "level": level,
            "importance": importance,
            "correlation_id": correlation,
            "label_importance": "",
            "label_actor": "",
            "mattered": "",
            "mattered_actor": "",
            "agent_mattered": "",
            "agent_mattered_actor": "",
        }
        return ident

    async def one(self, request: Request) -> Response:
        row = self.rows.get(int(request.path_params["ident"]))
        return JSONResponse(row) if row else _refused("judgement not found", 404)

    async def by_correlation(self, request: Request) -> Response:
        found = [row for row in self.rows.values() if row["correlation_id"] == request.path_params["correlation"]]
        return JSONResponse(found[-1]) if found else _refused("no judgement carries that correlation id", 404)

    async def disagreements(self, request: Request) -> Response:
        means = {"critical": "critical", "high": "high", "warning": "medium", "medium": "medium", "low": "low"}
        queue = [
            row
            for row in reversed(list(self.rows.values()))
            if not row["label_importance"] and means.get(row["level"]) != row["importance"]
        ]
        return JSONResponse({"queue": queue})

    async def label(self, request: Request) -> Response:
        row = self.rows.get(int(request.path_params["ident"]))
        if row is None:
            return _refused("judgement not found", 404)
        body: dict[str, Any] = await request.json()
        self.writes.append((request.url.path, body))
        if body.get("importance") not in self.IMPORTANCE:
            return _refused(f"importance must be one of {', '.join(self.IMPORTANCE)}", 400)
        if (
            str(body.get("by") or "").startswith("agent:")
            and row["label_importance"]
            and not row["label_actor"].startswith("agent:")
        ):
            return _refused("a person already labelled this verdict: an agent's does not cover it", 409)
        row.update(label_importance=body["importance"], label_actor=str(body.get("by") or "")[:120])
        return JSONResponse(
            {
                "labeled": True,
                "id": row["id"],
                "importance": body["importance"],
                "source": "operator",
                "by": row["label_actor"],
            }
        )

    async def ruling(self, request: Request) -> Response:
        row = self.rows.get(int(request.path_params["ident"]))
        if row is None:
            return _refused("judgement not found", 404)
        body: dict[str, Any] = await request.json()
        self.writes.append((request.url.path, body))
        if body.get("ruling") not in ("useful", "useless"):
            return _refused("ruling must be useful or useless", 400)
        column = "agent_mattered" if str(body.get("by") or "").startswith("agent:") else "mattered"
        mattered = "yes" if body["ruling"] == "useful" else "no"
        applied = row[column] != mattered
        row[column] = mattered
        row[f"{column}_actor"] = str(body.get("by") or "")[:120]
        return JSONResponse(
            {
                "recorded": applied,
                "ruling": body["ruling"],
                "id": row["id"],
                "mattered": mattered,
                "applied": applied,
                "ledger": "agent" if column.startswith("agent") else "person",
            }
        )

    async def status(self, request: Request) -> Response:
        return JSONResponse({"summary": {"judged": len(self.rows)}, "recent": list(self.rows.values())})


class Relay:
    """The pipe: its two feeds, its ledger doors, and the front door an agent's
    hand-over enters by."""

    def __init__(self, read: str = "pipe-read", admin: str = "pipe-admin", secret: str = "operator-secret") -> None:
        self.read, self.admin, self.secret = read, admin, secret
        self.events: dict[int, dict[str, Any]] = {}
        self.silences: list[dict[str, Any]] = []
        self.presses: list[dict[str, Any]] = []
        self.signals: list[dict[str, Any]] = []
        self.chains: list[dict[str, Any]] = []
        # `/trace/{ref}` answers, by every handle a test wants to reach one with.
        self.traces: dict[str, dict[str, Any]] = {}
        # The routing: the file as the pipe would show it, the changes proposed
        # to it, and whether a press could apply one here.
        self.config_yaml = "routes:\n  - name: operator-out\n    source: operator\n    send_to: [ops]\n"
        self.proposals: list[dict[str, Any]] = []
        self.proposing: list[dict[str, Any]] = []  # every body the proposal door was sent, dry runs too
        self.appliable = True
        self.explained: list[tuple[str, Any]] = []
        # Cards waiting on a hold: every body the hold door was sent, and the
        # longest a card may be kept from its arrival, as the pipe's config says.
        self.holds: list[dict[str, Any]] = []
        self.hold_longest = 20 * 60
        g = _guard(self.check)
        self.app = Starlette(
            routes=[
                Route("/hook/operator", self.signal, methods=["POST"]),
                Route("/topology", g(self.topology), methods=["GET"]),
                Route("/status", g(self.status), methods=["GET"]),
                Route("/timeline", g(self.timeline), methods=["GET"]),
                Route("/attention", g(self.attention), methods=["GET"]),
                Route("/trace/{ref}", g(self.trace), methods=["GET"]),
                Route("/silences", g(self.add_silence), methods=["POST"]),
                Route("/silences/{ident}", g(self.end_silence), methods=["DELETE"]),
                Route("/deliveries/{ident}/retry", g(self.retry), methods=["POST"]),
                Route("/actions", g(self.press), methods=["POST"]),
                Route("/holds", g(self.move_hold), methods=["POST"]),
                Route("/config", g(self.config), methods=["GET"]),
                Route("/config/proposals", g(self.propose), methods=["GET", "POST"]),
                Route("/explain/{source}", g(self.explain), methods=["POST"]),
            ]
        )

    def check(self, request: Request) -> Response | None:
        """The pipe's two keys: read opens the feeds, admin the ledger doors —
        and an unset admin key means those doors do not exist."""
        privileged = request.method != "GET" or request.url.path in ("/topology", "/config", "/config/proposals")
        if privileged:
            if not self.admin:
                return _refused("admin token required", 403)
            return None if request.headers.get(ADMIN) == self.admin else _refused("admin token required", 403)
        if not self.read:
            return None
        offered = request.headers.get(READ) or request.headers.get("authorization", "").removeprefix("Bearer ")
        return None if offered == self.read else _refused("read token required", 401)

    # ── what a test sets up ──────────────────────────────────────────────

    def event(self, *, source: str, title: str, **extra: Any) -> int:
        ident = max(self.events, default=0) + 1
        self.events[ident] = {
            "id": ident,
            "source": source,
            "received_at": NOW - 3600,
            "title": title,
            "level": "high",
            "is_recovery": 0,
            "fields": {},
            "outcome": "routed",
            "deliveries": [],
            "correlation_id": None,
            "body": "",
            **extra,
        }
        return ident

    def hold(self, event_id: int, *, minutes: float = 5, by: str = "") -> dict[str, Any]:
        """A card of this event waiting on the pipe's hold, as `/status` and
        `/trace` would show it: queued, with the moment it goes out by itself."""
        event = self.events[event_id]
        event["received_at"] = time.time()
        delivery = {
            "id": 200 + sum(len(e["deliveries"]) for e in self.events.values()),
            "channel": "ops",
            "status": "queued",
            "attempts": 0,
            "last_error": None,
            "sent_at": None,
            "asked": [],
            "held_until": time.time() + minutes * 60,
            "held_by": by,
            "held_note": "",
        }
        event["deliveries"].append(delivery)
        self.traces[str(event_id)] = {
            "origin": event,
            "returns": [],
            "human_actions": [],
            "agent_actions": [],
            "recoveries": [],
            "refires": [],
        }
        return delivery

    async def move_hold(self, request: Request) -> Response:
        """The pipe's hold door, by its rules: only a card still waiting moves;
        an agent moves what nobody took and what it took, a person moves any;
        taking is bounded from the card's arrival."""
        body: dict[str, Any] = await request.json()
        self.holds.append(body)
        move, by, now = str(body.get("move")), str(body.get("by") or ""), time.time()
        if move not in ("take", "release", "withhold") or not by:
            return _refused("move is take, release or withhold, and by is who says so", 400)

        def waiting(event: dict[str, Any]) -> list[dict[str, Any]]:
            return [d for d in event["deliveries"] if d["status"] == "queued" and (d.get("held_until") or 0) > now]

        if body.get("event_id") is None:
            mine = [d for event in self.events.values() for d in waiting(event) if d["held_by"] == by]
            for delivery in mine:
                delivery["held_until"] = None
            return JSONResponse({"move": move, "by": by, "deliveries": len(mine)})
        event = self.events.get(int(body["event_id"]))
        held = waiting(event) if event else []
        if not event or not held:
            return _refused(
                f"event {body['event_id']} has no card waiting on a hold: it went out, or never waited", 409
            )
        theirs = [d for d in held if by.startswith("agent:") and d["held_by"] not in ("", by)]
        if theirs:
            return _refused(f"{theirs[0]['held_by']} has this card: it is theirs to release or withhold", 409)
        until = None
        for delivery in held:
            if move == "take":
                asked = float(body.get("minutes") or 0) * 60 or self.hold_longest
                until = min(now + asked, event["received_at"] + self.hold_longest)
                delivery.update(held_until=until, held_by=by, held_note=str(body.get("reason") or ""))
            elif move == "release":
                delivery["held_until"] = None
            else:
                delivery.update(status="withheld", held_until=None, held_by=by, held_note=str(body.get("reason") or ""))
        return JSONResponse(
            {"move": move, "by": by, "event_id": int(body["event_id"]), "deliveries": len(held), "until": until}
        )

    def dead_letter(self, event_id: int) -> int:
        delivery = {
            "id": 100 + sum(len(e["deliveries"]) for e in self.events.values()),
            "channel": "ops",
            "status": "dead",
            "attempts": 8,
            "last_error": "HTTP 503 from the chat",
            "sent_at": NOW - 1800,
            "asked": [],
        }
        self.events[event_id]["deliveries"].append(delivery)
        return int(delivery["id"])

    def chain(self, key: str, hops: list[dict[str, Any]], *handles: str) -> None:
        """A timeline chain — hops as `/timeline` gives them — reachable by its
        id, by `hr-<id>` and by any further handle (a session key)."""
        self.chains.append({"chain": key, "started_at": hops[0]["at"], "hops": hops})
        # A timeline hop carries its session at the top; the same hop as an
        # EVENT — on /trace and /status — carries it in `fields`, with the work
        # counts the board's `workOutcome` is computed from.
        origin = {**hops[0], "payload": None, "steps": [], "deliveries": []}
        returns = []
        for hop in hops[1:]:
            event: dict[str, Any] = {**hop, "payload": None, "steps": [], "deliveries": []}
            event["fields"] = {
                **event.get("fields", {}),
                **({"session": event.pop("session")} if event.get("session") else {}),
                **({"work_id": f"hr-{key}"} if event.get("by_work") else {}),
            }
            returns.append(event)
        trip = {
            "origin": origin,
            "returns": returns,
            "human_actions": [],
            "agent_actions": [],
            "recoveries": [],
            "refires": [],
        }
        self.events[int(key)] = {**self.events.get(int(key), {}), **origin}
        for event in returns:
            self.events[event["id"]] = {
                **{k: v for k, v in event.items() if k != "door"},
                "source": event["door"],
                "received_at": event["at"],
            }
        for handle in (key, f"hr-{key}", *handles):
            self.traces[handle] = trip

    # ── the doors ────────────────────────────────────────────────────────

    async def topology(self, request: Request) -> Response:
        return JSONResponse({"doors": [{"name": "inbound"}, {"name": "alertmanager"}], "warnings": []})

    async def status(self, request: Request) -> Response:
        return JSONResponse(
            {
                "queue": {"queued": 0, "sent": 12, "dead": 1},
                "silences": [row for row in self.silences if row["until_ts"] > time.time()],
                "recent": list(reversed(list(self.events.values()))),
            }
        )

    async def timeline(self, request: Request) -> Response:
        return JSONResponse({"chains": self.chains})

    async def attention(self, request: Request) -> Response:
        people = [p for p in self.presses if not p["actor"].startswith("agent:")]
        agents = [p for p in self.presses if p["actor"].startswith("agent:")]
        return JSONResponse(
            {
                "cards": [NOW - 60] * 3,
                "presses": [{"kind": p["kind"], "pressed_at": p["pressed_at"]} for p in people],
                "people": len({p["actor"] for p in people}),
                "agent_presses": [
                    {"kind": p["kind"], "pressed_at": p["pressed_at"], "agent": p["actor"][6:]} for p in agents
                ],
                "agents": len({p["actor"] for p in agents}),
            }
        )

    async def trace(self, request: Request) -> Response:
        trip = self.traces.get(request.path_params["ref"])
        return JSONResponse(trip) if trip else _refused("no such event", 404)

    async def add_silence(self, request: Request) -> Response:
        body: dict[str, Any] = await request.json()
        if body.get("source", "*") != "*" and body["source"] not in ("inbound", "alertmanager"):
            return _refused("unknown source", 400)
        minutes = int(body.get("minutes", 60))
        if not 1 <= minutes <= 10080:
            return _refused("minutes out of range (1..10080)", 400)
        row: dict[str, Any] = {
            "id": len(self.silences) + 1,
            "source": body.get("source", "*"),
            "condition": body.get("condition", ""),
            "note": body.get("note", ""),
            "until_ts": time.time() + minutes * 60,
        }
        self.silences.append(row)
        return JSONResponse(row)

    async def end_silence(self, request: Request) -> Response:
        wanted = int(request.path_params["ident"])
        for row in self.silences:
            if row["id"] == wanted and row["until_ts"] > time.time():
                row["until_ts"] = 0
                return JSONResponse({"removed": wanted})
        return _refused("no such silence", 404)

    async def retry(self, request: Request) -> Response:
        wanted = int(request.path_params["ident"])
        for row in self.events.values():
            for delivery in row["deliveries"]:
                if delivery["id"] == wanted and delivery["status"] == "dead":
                    delivery["status"] = "queued"
                    return JSONResponse({"requeued": wanted})
        return _refused("no dead delivery with that id", 404)

    async def press(self, request: Request) -> Response:
        body: dict[str, Any] = await request.json()
        if body.get("kind") not in PRESS_KINDS:
            return _refused(f"kind must be one of {', '.join(PRESS_KINDS)}", 400)
        if not body.get("actor") or not body.get("outcome"):
            return _refused("actor and outcome are required", 400)
        self.presses.append(
            {
                "kind": body["kind"],
                "actor": body["actor"],
                "outcome": body["outcome"],
                "pressed_at": time.time(),
                "ref": body.get("ref", ""),
            }
        )
        return JSONResponse({"recorded": True, "jti": f"j{len(self.presses)}", "event_id": None, "hop_id": None})

    async def config(self, request: Request) -> Response:
        return JSONResponse({"path": "/etc/hookrelay/config.yaml", "yaml": self.config_yaml})

    async def explain(self, request: Request) -> Response:
        self.explained.append((request.path_params["source"], await request.json()))
        if request.path_params["source"] not in ("inbound", "alertmanager"):
            return _refused("unknown source", 404)
        return JSONResponse({"dry_run": True, "outcome": "skipped", "skip_code": "no_route", "steps": []})

    async def propose(self, request: Request) -> Response:
        """One replacement, validated the way the pipe validates it: one place,
        nothing a person already put back, and nothing kept on a dry run."""
        if request.method == "GET":
            return JSONResponse({"proposals": list(reversed(self.proposals))})
        body: dict[str, Any] = await request.json()
        self.proposing.append(body)
        find, put = str(body.get("find") or ""), str(body.get("replace") or "")
        places = self.config_yaml.count(find) if find else 0
        if places != 1:
            return _refused(f"`find` must name exactly one place in the config; it matches {places}", 400)
        digest = hashlib.sha256(self.config_yaml.replace(find, put).encode()).hexdigest()
        for row in self.proposals:
            if row["digest"] == digest and row["status"] == "put_back":
                return _refused(
                    f"proposal #{row['id']}, this exact change, was applied and put back by "
                    f"{row['decided_by']}: their word on it stands",
                    409,
                )
        answer: dict[str, Any] = {
            "diff": f"--- the config\n+++ proposed\n-{find}+{put}",
            "changes": 2,
            "digest": digest,
            "appliable": self.appliable,
        }
        if body.get("sample"):
            answer["sample"] = {
                "source": body["sample"]["source"],
                "before": {"outcome": "skipped", "skip_code": "no_route"},
                "after": {"outcome": "routed", "channels": ["ops"]},
            }
        if body.get("dry_run"):
            return JSONResponse({"dry_run": True, **answer})
        row = {
            "id": len(self.proposals) + 1,
            "status": "proposed",
            "proposed_by": body.get("by"),
            "reason": body.get("reason", ""),
            "created_at": time.time(),
            "decided_by": "",
            "find": find,
            "put": put,
            "digest": digest,
        }
        self.proposals.append(row)
        return JSONResponse({"id": row["id"], "already": False, **answer})

    async def signal(self, request: Request) -> Response:
        raw = await request.body()
        stamp = request.headers.get("X-Hook-Timestamp", "")
        expected = hmac.new(self.secret.encode(), stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, request.headers.get("X-Hook-Signature", "")):
            return _refused("bad signature", 401)
        self.signals.append(json.loads(raw))
        return JSONResponse({"event_id": 900 + len(self.signals), "outcome": "routed"})


class Family:
    """All three, behind one httpx transport that routes by host name."""

    def __init__(self) -> None:
        self.relay, self.judge, self.node = Relay(), Judge(), Node()
        self.hosts: dict[str, Starlette] = {"relay": self.relay.app, "judge": self.judge.app, "probe": self.node.app}

    def transport(self) -> httpx.AsyncBaseTransport:
        family = self

        class Routing(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                app = family.hosts.get(request.url.host)
                if app is None:
                    raise httpx.ConnectError(f"no such host: {request.url.host}")
                return await httpx.ASGITransport(app=app).handle_async_request(request)

        return Routing()

    async def aclose(self) -> None:  # pragma: no cover — nothing is held open
        return None


def press(relay: Relay, kind: str, actor: str) -> None:
    """A press already in the pipe's ledger, as a card's return would have left it."""
    relay.presses.append({"kind": kind, "actor": actor, "outcome": "forwarded", "pressed_at": time.time(), "ref": ""})
