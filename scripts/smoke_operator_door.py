#!/usr/bin/env python3
"""An agent works the stack's queue through the operator's door — against the family as it stands.

    python3 scripts/smoke_operator_door.py            # the addresses the compose publishes
    python3 scripts/smoke_operator_door.py --probe-token … --leash …

Run by scripts/stack-smoke.sh after the alerts are fired and the human loop is
closed, so the queue it finds is a real one: what the judge and the investigator
left waiting. The door's own suite stands the three services in; this is the
other half. Each half alone proves only that one component agrees with itself.

WHAT IT HOLDS, in order — and the last three are the point of the door:

  * a PERSON makes an agent and it starts in shadow: every write is checked,
    recorded, and reaches no service;
  * a person raises one grant and that one write is done — under the agent's
    name, on the node itself, on the pipe's board and in its attention counts,
    which keep a person's presses apart;
  * a person's word is the last one — a named word, and the unnamed one a
    press on the investigator's own console leaves — at the door AND at the
    node's own door;
  * a name is not a path: a runbook called `../agents/<role>` is refused
    unsent, and the role it would have been is still on the node;
  * what the agent hands over reaches people the way a card does: through the
    pipe, onto the chain of the alert it is about;
  * where every alert goes is read with a grant and changed by nobody here: a
    proposal is the pipe's own diff on a card, and this demo's config is
    mounted read-only, so the card says a person edits the file;
  * no card waits here: no config in this repository writes a `hold`, the
    pipe's rows say so, and the door calls a hold on a card that is not
    waiting moot;
  * no investigation is on offer: this demo's node plays a rehearsal, so
    nothing waits for an investigator outside it, and the node's own doors
    say so when asked directly;
  * MCP and the command line carry the same door as HTTP does;
  * the human path is as it was: three boards answer, a person's press is still
    a person's, and revoking the agent stops it on every door at once.

Standard library only, like every script the root gate runs.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any

# The door is a neighbour: the shell's proxy settings are not its business.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
SAID: list[str] = []


def call(
    url: str, *, method: str = "GET", body: Any = None, headers: dict[str, str] | None = None
) -> tuple[int, Any, str]:
    """(status, parsed JSON or None, raw text). Never raises on an HTTP status."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})}
    )
    try:
        with OPENER.open(request, timeout=60) as answer:  # nosec B310 — the stack this smoke started
            text = answer.read().decode("utf-8", "replace")
            status = answer.status
    except urllib.error.HTTPError as exc:
        text, status = exc.read().decode("utf-8", "replace"), exc.code
    try:
        return status, json.loads(text) if text.strip() else None, text
    except ValueError:
        return status, None, text


class Smoke:
    def __init__(self, args: argparse.Namespace) -> None:
        self.door = args.door.rstrip("/")
        self.relay = args.relay.rstrip("/")
        self.probe = args.probe.rstrip("/")
        self.leash = args.leash
        self.cli = args.cli
        self.judge = args.judge.rstrip("/")
        self.probe_headers = {"Authorization": f"Bearer {args.probe_token}"} if args.probe_token else {}
        self.agent = ""
        self.node = ""

    # ── the three addresses ──────────────────────────────────────────────
    def op(self, name: str, arguments: dict[str, Any] | None = None, *, token: str = "", dry_run: bool = False) -> Any:
        status, answer, text = call(
            f"{self.door}/v1/ops/{name}",
            method="POST",
            body={"arguments": arguments or {}, "dry_run": dry_run},
            headers={"Authorization": f"Bearer {token}"} if token else {},
        )
        assert status == 200, f"{name} answered {status}: {text[:300]}"
        return answer

    def leash_call(self, path: str, method: str = "GET", body: Any = None) -> Any:
        status, answer, text = call(
            f"{self.door}{path}", method=method, body=body, headers={"X-Admin-Token": self.leash}
        )
        assert status in (200, 201), f"{method} {path} answered {status}: {text[:300]}"
        return answer

    def probe_get(self, path: str) -> Any:
        status, answer, text = call(f"{self.probe}{path}", headers=self.probe_headers)
        assert status == 200, f"the investigator's {path} answered {status}: {text[:200]}"
        return answer

    def relay_get(self, path: str) -> Any:
        status, answer, text = call(f"{self.relay}{path}", headers={"X-Read-Token": self.relay_read})
        assert status == 200, f"the pipe's {path} answered {status}: {text[:200]}"
        return answer

    relay_read = ""

    # ── the steps ────────────────────────────────────────────────────────
    def run(self) -> None:
        status, _, text = call(f"{self.door}/healthz")
        assert status == 200, f"the door is not answering on {self.door}: {text[:120]}"

        made = self.leash_call("/v1/agents", "POST", {"name": "smoke-agent", "shadow": True})
        self.agent = str(made["token"])
        assert self.agent.startswith("hka_") and "token_hash" not in made["agent"], (
            "the token came back whole, and no hash"
        )
        SAID.append("a person made an agent; its token was shown once")

        who = self.op("whoami", token=self.agent)["result"]
        assert who["actor"] == "agent:smoke-agent" and set(who["grants"].values()) == {"shadow", "off"}, who["grants"]
        assert set(who["operations"].values()) == {"shadow"}, "every write the role has stands at shadow"

        queue = self.op("list_work", token=self.agent)["result"]
        assert queue["items"], "the queue is empty: the alerts above left nothing for an agent to do"
        by_kind: dict[str, list[dict[str, Any]]] = {}
        for item in queue["items"]:
            by_kind.setdefault(item["kind"], []).append(item)
        SAID.append(
            "the queue, across every service: "
            + ", ".join(f"{kind} {len(rows)}" for kind, rows in sorted(by_kind.items()))
        )

        self.in_shadow(by_kind)
        self.raised(by_kind)
        self.a_name_is_not_a_path()
        self.handed_over(by_kind)
        self.routing_is_proposed()
        self.no_card_waits_here()
        self.nothing_is_offered_here(by_kind)
        self.over_mcp()
        self.over_the_command_line()
        self.people_unchanged()

    def _unruled(self, by_kind: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
        rows = [row for row in by_kind.get("run_unruled", []) if "rule_run" in (row.get("can") or {})]
        assert rows, "no unruled investigation is on the queue for the agent to rule"
        self.node = str(rows[0]["where"])
        return rows

    def in_shadow(self, by_kind: dict[str, list[dict[str, Any]]]) -> None:
        """Checked, recorded, and nothing reaches a service."""
        (first, *rest) = self._unruled(by_kind)
        silences_before = len(self.relay_get("/status?limit=1")["silences"])
        checked = self.op(
            "rule_run",
            {
                "node": self.node,
                "session": first["refs"]["session"],
                "ruling": "useful",
                "why": "the report named the disk",
            },
            token=self.agent,
        )
        assert (checked["outcome"], checked["applied"], checked["mode"]) == ("would_have", False, "shadow"), checked
        assert checked["recorded"] and checked["told"] == "checked, not done: nothing is sent to a write door", checked
        # A shadow answer owes the WHAT: the first run of this smoke read `would: {}` here.
        assert checked["would"] == {
            "ruling": "useful",
            "why": "the report named the disk",
            "by": "agent:smoke-agent",
        }, checked
        quiet = self.op("silence", {"source": "inbound", "reason": "flapping"}, token=self.agent)
        assert quiet["outcome"] == "would_have" and quiet["would"]["source"] == "inbound", quiet
        run = self.probe_get(f"/v1/runs/{first['refs']['session']}")
        assert run["ruled_by"] == "" and run["ruling"] == "", "a shadow write reached the investigator"
        assert len(self.relay_get("/status?limit=1")["silences"]) == silences_before, "a shadow write reached the pipe"
        if by_kind.get("disagreement"):
            label = self.op(
                "label",
                {
                    "judgement_id": int(by_kind["disagreement"][0]["refs"]["judgement"]),
                    "importance": "medium",
                    "reason": "the platform was right",
                },
                token=self.agent,
            )
            assert label["outcome"] == "refused" and "switched off" in label["told"], label
            assert "HOOKJUDGE_READ_TOKEN" in label["told"], "the knob to turn is named"
            SAID.append(
                "a label is refused honestly: this demo's judge has its label door switched off, "
                "and the door says which knob opens it"
            )
        mine = self.op("list_actions", token=self.agent)["result"]["rows"]
        assert {row["outcome"] for row in mine} >= {"would_have"} and all(
            row["actor"] == "agent:smoke-agent" for row in mine
        )
        theirs = self.leash_call("/v1/ops/list_actions", "POST", {"arguments": {"agent": "smoke-agent"}})["result"][
            "rows"
        ]
        assert len(theirs) == len(mine), "the leash key reads the same record of one agent the agent reads"
        SAID.append(
            f"in shadow: {len(mine)} write(s) checked and recorded, none done — the node and the pipe untouched"
        )

    def raised(self, by_kind: dict[str, list[dict[str, Any]]]) -> None:
        """A person raises one grant; that one write is done, under the agent's name, everywhere."""
        if rest := self._unruled(by_kind)[1:]:
            # A person's word first, on a second investigation: final for the agent.
            other = rest[0]["refs"]["session"]
            status, _, text = call(
                f"{self.probe}/v1/runs/{other}/ruling",
                method="POST",
                body={"ruling": "useful"},
                headers=self.probe_headers,
            )
            assert status == 200, f"the investigator's ruling door answered {status}: {text[:200]}"
            moot = self.op(
                "rule_run",
                {"node": self.node, "session": other, "ruling": "useless", "why": "I disagree"},
                token=self.agent,
            )
            assert moot["outcome"] == "moot" and "a person" in moot["told"], moot
            status, _, text = call(
                f"{self.probe}/v1/runs/{other}/ruling",
                method="POST",
                body={"ruling": "useless", "by": "agent:smoke-agent"},
                headers=self.probe_headers,
            )
            assert status == 409, f"the node's own door let an agent over a person's ruling: {status} {text[:200]}"
            SAID.append(
                "a person's ruling is the last word — the door says moot, and so does the node asked directly (409)"
            )

        raised = self.leash_call("/v1/agents/smoke-agent/grants/rule", "PUT", {"mode": "enforce"})
        assert raised["agent"]["grants"]["rule"] == "enforce" and raised["agent"]["grants"]["approve"] == "shadow"
        who = self.op("whoami", token=self.agent)["result"]
        assert who["operations"]["rule_run"] == "enforce" and who["operations"]["approve"] == "shadow"

        (first, *_) = self._unruled(by_kind)
        session = first["refs"]["session"]
        acted = self.op(
            "rule_run",
            {"node": self.node, "session": session, "ruling": "useful", "why": "the report named the disk"},
            token=self.agent,
        )
        assert (acted["outcome"], acted["applied"], acted["mode"]) == ("acted", True, "enforce"), acted
        assert acted["written_down"] is True, "the pipe was not told who answered"
        run = self.probe_get(f"/v1/runs/{session}")
        assert (run["ruling"], run["ruled_by"], run["ruled_why"]) == (
            "useful",
            "agent:smoke-agent",
            "the report named the disk",
        ), "the investigator's own record does not say who ruled"
        trip = self.relay_get(f"/trace/{session}")
        mine = [a for a in trip.get("agent_actions") or [] if a.get("actor") == "agent:smoke-agent"]
        assert mine, f"the pipe's board does not show the agent's ruling: {trip.get('agent_actions')}"
        assert not any(a.get("actor") == "agent:smoke-agent" for a in trip.get("human_actions") or []), (
            "an agent's press is filed among people's"
        )
        attention = self.relay_get("/attention")
        assert attention["agents"] >= 1 and any(p["agent"] == "smoke-agent" for p in attention["agent_presses"]), (
            attention
        )
        SAID.append(
            "one grant raised to enforce: the ruling stands on the node, on the pipe's chain "
            "and in its agent count, apart from people's"
        )

        # A person afterwards is still the last word — and then it is final for the agent.
        status, _, _ = call(
            f"{self.probe}/v1/runs/{session}/ruling",
            method="POST",
            body={"ruling": "useless"},
            headers=self.probe_headers,
        )
        assert status == 200
        again = self.op(
            "rule_run", {"node": self.node, "session": session, "ruling": "useful", "why": "again"}, token=self.agent
        )
        assert again["outcome"] == "moot" and "a person" in again["told"], again
        # A caller may lower its own rung; nothing raises one: a dry run answers at shadow.
        dry = self.op("silence", {"source": "inbound", "reason": "first look"}, token=self.agent, dry_run=True)
        assert dry["outcome"] == "moot" or dry["mode"] == "shadow", dry

    def a_name_is_not_a_path(self) -> None:
        """Until 2026-11-30 a runbook's name could walk: `forget_skill` asked the
        node for `/v1/skills/../agents/<role>`, which is the role, and deleted
        it. The door's own suite holds that against a stand-in; this is the node."""
        role = f"{self.probe}/v1/agents/smoke-role"
        status, _, text = call(
            role, method="PUT", body={"content": "A role the smoke made. Read only.\n"}, headers=self.probe_headers
        )
        assert status == 200, f"the investigator's role door answered {status}: {text[:200]}"
        self.leash_call("/v1/agents/smoke-agent/grants/memory", "PUT", {"mode": "enforce"})
        try:
            walked = self.op(
                "forget_skill",
                {"node": self.node, "name": "../agents/smoke-role", "reason": "tidying the library"},
                token=self.agent,
            )
            assert (walked["outcome"], walked["applied"]) == ("refused", False) and "not sent" in walked["told"], walked
            status, _, _ = call(role, headers=self.probe_headers)
            assert status == 200, "the role is gone: a runbook's name walked to a door the catalogue never offered"
        finally:
            self.leash_call("/v1/agents/smoke-agent/grants/memory", "PUT", {"mode": "off"})
            call(role, method="DELETE", headers=self.probe_headers)
        SAID.append(
            "a name is not a path: a runbook called ../agents/<role> was refused unsent, "
            "and the role is still on the node"
        )

    def _to_hand(self, by_kind: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        for kind in ("card_waiting", "disagreement", "run_unruled", "work_blocked", "suggestion_open"):
            if by_kind.get(kind):
                return by_kind[kind][0]
        raise AssertionError("nothing is on the queue to hand over")

    def handed_over(self, by_kind: dict[str, list[dict[str, Any]]]) -> None:
        self.leash_call("/v1/agents/smoke-agent/grants/escalate", "PUT", {"mode": "enforce"})
        item = self._to_hand(by_kind)
        reason = "it asks for a credential only a person holds"
        given = self.op("hand_over", {"key": item["key"], "reason": reason}, token=self.agent)
        assert (given["outcome"], given["applied"]) == ("acted", True), given
        event_id = int(given["result"]["event_id"])
        handed: dict[str, Any] = {}
        for _ in range(40):  # the pipe delivers after it answers; both channels, or nothing
            chain = self.relay_get(f"/trace/{event_id}")
            handed = (
                chain["origin"]
                if chain["origin"]["id"] == event_id
                else next(r for r in chain["returns"] if r["id"] == event_id)
            )
            if len(handed.get("deliveries") or []) >= 2:
                break
            time.sleep(0.5)
        assert handed["source"] == "operator" and handed["title"].startswith("Handed to you · "), handed["title"]
        assert reason in handed["body"] and "agent:smoke-agent handed this over." in handed["body"]
        assert sorted(d["channel"] for d in handed["deliveries"]) == ["ops-dingtalk", "ops-feishu"], handed[
            "deliveries"
        ]
        if item.get("refs", {}).get("trace"):
            assert handed["correlation_id"], "a hand-over about an alert was not joined to the alert's chain"
            under = self.relay_get(f"/trace/{handed['correlation_id']}")
            assert any(r["id"] == event_id for r in under["returns"]), "the card is not under the alert it is about"
        # The item itself is still on the queue, now saying who gave it back:
        # handed over is a state of the item, not a way of dropping it.
        after = self.op("list_work", token=self.agent)["result"]["items"]
        still = next((row for row in after if row["key"] == item["key"]), None)
        assert still is not None, f"the {item['kind']} item left the queue because it was handed over"
        assert still["handed_over"]["by"] == "agent:smoke-agent" and "taken" not in still, still
        woke = self.op(
            "wake",
            {"title": "smoke: an agent woke you", "body": "through the operator's door", "level": "high"},
            token=self.agent,
        )
        assert woke["outcome"] == "acted", woke
        SAID.append(
            f"a {item['kind']} handed to people through the pipe (event {event_id}), and one wake — "
            "both on the people's channels"
        )

    def routing_is_proposed(self) -> None:
        """Read with a grant; proposed with the pipe's own diff; applied by no operation."""
        closed = self.op("get_routing", token=self.agent)
        assert closed["outcome"] == "refused" and "no route grant" in closed["told"], closed
        self.leash_call("/v1/agents/smoke-agent/grants/route", "PUT", {"mode": "shadow"})
        sample = {"source": "inbound", "payload": json.dumps({"title": "disk 94%", "level": "high"})}
        routing = self.op("get_routing", sample, token=self.agent)["result"]
        assert not routing["problems"], routing["problems"]
        assert "operator-out" in routing["config"] and routing["topology"], "the routing came back empty"
        assert "demo-bridge-secret" not in routing["config"], "a secret written into the config reached an agent"
        assert routing["sample"]["dry_run"] is True and routing["proposals"] == []

        # `find` names ONE place: the same two lines close the alertmanager route too.
        route = "  - name: escalate-inbound\n    source: inbound\n    send_to: [to-probe]\n    priority: "
        change = {"find": route + "50\n", "replace": route + "51\n", "reason": "the smoke moves one priority by one"}
        would = self.op("propose_route", {**change, **sample}, token=self.agent)
        assert (would["outcome"], would["applied"]) == ("would_have", False), would
        assert "-    priority: 50" in would["would"]["diff"] and "+    priority: 51" in would["would"]["diff"]
        assert would["would"]["appliable"] is False, "this demo mounts the pipe's config read-only"
        assert self.op("get_routing", token=self.agent)["result"]["proposals"] == [], "a shadow proposal was kept"

        self.leash_call("/v1/agents/smoke-agent/grants/route", "PUT", {"mode": "enforce"})
        filed = self.op("propose_route", {**change, **sample}, token=self.agent)
        assert (filed["outcome"], filed["applied"]) == ("acted", True), filed
        assert "a person" in filed["told"] and "edit the file" in filed["told"], filed["told"]
        event_id = int(filed["result"]["event_id"])
        card: dict[str, Any] = {}
        for _ in range(40):  # the pipe delivers after it answers
            chain = self.relay_get(f"/trace/{event_id}")
            card = (
                chain["origin"]
                if chain["origin"]["id"] == event_id
                else next(r for r in chain["returns"] if r["id"] == event_id)
            )
            if len(card.get("deliveries") or []) >= 2:
                break
            time.sleep(0.5)
        assert card["source"] == "operator" and card["title"].startswith("Routing change proposed · #"), card["title"]
        assert "-    priority: 50" in card["body"] and "A person edits the file" in card["body"], card["body"][:400]
        after = self.op("get_routing", token=self.agent)["result"]
        (proposal,) = after["proposals"]
        assert (proposal["status"], proposal["proposed_by"]) == ("proposed", "agent:smoke-agent"), proposal
        assert after["config"] == routing["config"], "proposing changed the routing"
        self.leash_call("/v1/agents/smoke-agent/grants/route", "PUT", {"mode": "off"})
        SAID.append(
            f"routing: read with its grant (a written-out secret masked), a change proposed as the pipe's own diff "
            f"on a card to people (event {event_id}), and the config exactly as it was — no operation applies one"
        )

    def no_card_waits_here(self) -> None:
        """A hold is written in no config here. With the grant, an agent finds nothing waiting,
        and the pipe's own doors answer as the door's suite says they do."""
        self.leash_call("/v1/agents/smoke-agent/grants/hold", "PUT", {"mode": "enforce"})
        queue = self.op("list_work", token=self.agent)["result"]
        assert not [item for item in queue["items"] if item["kind"] == "card_held"], "a card is waiting on a hold"
        recent = self.relay_get("/status?limit=20")["recent"]
        sent = [(row["id"], d) for row in recent for d in row["deliveries"]]
        assert sent and all(d["held_until"] is None and d["held_by"] == "" for _, d in sent), (
            "a delivery row says it waited"
        )
        gone = self.op(
            "withhold_card",
            {"key": f"card_held:relay:{sent[0][0]}", "reason": "it is not waiting; the door should say so"},
            token=self.agent,
        )
        assert gone["outcome"] == "moot" and "not waiting any more" in gone["told"], gone
        # Taking the grant away asks the pipe to let go of what the agent held: nothing, here.
        self.leash_call("/v1/agents/smoke-agent/grants/hold", "PUT", {"mode": "off"})
        SAID.append("no card waits: nothing is written to hold one, and a hold on a card that has gone is moot")

    def nothing_is_offered_here(self, by_kind: dict[str, list[dict[str, Any]]]) -> None:
        """Only a node on the `external` runtime offers a turn. This one plays a rehearsal:
        the door finds nothing to take, and the node refuses a report on a run it made itself."""
        self.leash_call("/v1/agents/smoke-agent/grants/report", "PUT", {"mode": "enforce"})
        offers = self.probe_get("/v1/offers")
        assert offers["offers"] == [] and offers["runtime"] != "external", offers
        queue = self.op("list_work", token=self.agent)["result"]
        assert not [item for item in queue["items"] if item["kind"] == "investigation_offered"]
        # A run this node made and finished: the queue as it stood at the start
        # named it, and by now it has been ruled and is no longer waiting.
        session = self._unruled(by_kind)[0]["refs"]["session"]
        moot = self.op(
            "take_investigation", {"node": self.node, "session": session, "reason": "is it on offer?"}, token=self.agent
        )
        assert moot["outcome"] == "moot" and "is offering no investigation" in moot["told"], moot
        # And the node's own door, asked directly: a finished run of its own takes no outside report.
        status, _, text = call(
            f"{self.probe}/v1/runs/{session}/report",
            method="POST",
            body={"by": "agent:smoke-agent", "text": "a report nobody asked for"},
            headers=self.probe_headers,
        )
        assert status == 404 and "this node runs its own engine" in text, f"{status} {text[:200]}"
        self.leash_call("/v1/agents/smoke-agent/grants/report", "PUT", {"mode": "off"})
        SAID.append("no investigation is on offer: the node runs its own, and takes no report on a run it made")

    def over_mcp(self) -> None:
        headers = {"Authorization": f"Bearer {self.agent}"}
        rpc = lambda method, params=None, extra=None: call(  # noqa: E731 — a closure over two constants
            f"{self.door}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
            headers={**headers, **(extra or {})},
        )
        status, hello, text = rpc(
            "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "smoke"}}
        )
        assert status == 200 and hello["result"]["serverInfo"]["name"] == "hookstack", text[:200]
        status, listed, _ = rpc("tools/list")
        ops_status, catalogue, _ = call(f"{self.door}/v1/ops", headers=headers)
        assert status == 200 and ops_status == 200
        tools = {tool["name"] for tool in listed["result"]["tools"]}
        assert tools and tools == {op["name"] for op in catalogue["operations"]}, (
            "MCP offers a tool that is not an operation, or lacks one"
        )
        status, who, _ = rpc("tools/call", {"name": "whoami", "arguments": {}})
        assert (
            who["result"]["structuredContent"]["result"]["actor"] == "agent:smoke-agent"
            and who["result"]["isError"] is False
        )
        # A client of a newer era asks first whether the server is newer too.
        status, probe, _ = rpc("server/discover", {}, {"MCP-Protocol-Version": "2026-07-28"})
        assert status == 200 and probe["error"]["code"] == -32601, "a newer client could not fall back to the handshake"
        SAID.append("MCP on the same socket: the handshake, a tool for every operation, a call answered as the agent")

    def over_the_command_line(self) -> None:
        """The command line, from a bare interpreter on this host, is the same door."""
        if not self.cli:
            return
        seen = {
            "PATH": os.environ.get("PATH", ""),
            "HOOKSTACK_URL": self.door,
            "HOOKSTACK_AGENT_TOKEN": self.agent,
        }
        ran = subprocess.run(  # nosec B603 — the path this smoke was given
            [sys.executable, "-I", self.cli, "work", "--json"],
            capture_output=True,
            text=True,
            timeout=60,
            env=seen,
            check=False,
        )
        queue = json.loads(ran.stdout) if ran.returncode == 0 else {}
        assert ran.returncode == 0 and queue.get("items"), (ran.returncode, ran.stdout[:200], ran.stderr[:300])
        # The same queue HTTP answers, item for item, each with its `can` — what
        # this agent could settle it with. Compared on what both calls hold: the
        # queue is derived, and a card delivered between the two is on one only.
        over_http = {row["key"]: row["can"] for row in self.op("list_work", token=self.agent)["result"]["items"]}
        over_cli = {row["key"]: row["can"] for row in queue["items"]}
        assert set(over_http) & set(over_cli), "the command line's queue shares nothing with HTTP's"
        assert all(over_cli[key] == over_http[key] for key in set(over_http) & set(over_cli))
        # A dry run over the command line: checked, answered, exit 3 — not acted.
        ran = subprocess.run(  # nosec B603
            [sys.executable, "-I", self.cli, "call", "silence", "source=inbound", "reason=looking", "--dry-run"],
            capture_output=True,
            text=True,
            timeout=60,
            env=seen,
            check=False,
        )
        answer = json.loads(ran.stdout) if ran.stdout.strip() else {}
        assert (ran.returncode, answer.get("outcome"), answer.get("mode")) == (3, "would_have", "shadow"), (
            ran.returncode,
            ran.stdout[:200],
            ran.stderr[:200],
        )
        SAID.append(
            "the command line, from a bare interpreter: the queue as the agent sees it, and a dry run at shadow"
        )

    def people_unchanged(self) -> None:
        """Three boards as they were, a person's press still a person's, the leash still a person's."""
        for url in (f"{self.relay}/", f"{self.judge}/", f"{self.probe}/ui"):
            status, _, text = call(url, headers=self.probe_headers)
            assert status == 200 and "<html" in text.lower(), f"the board at {url} answered {status}"
        page_status, _, page = call(f"{self.door}/", headers={"X-Admin-Token": self.leash})
        assert page_status == 200 and "smoke-agent" in page and self.agent not in page, "the leash page"
        # The same page in a browser, which cannot put a header on a navigation:
        # its own prompt carries the key, and nothing else does.
        status, _, _ = call(f"{self.door}/")
        assert status == 401, "a browser holding no key was shown a page instead of its prompt"
        typed = "Basic " + base64.b64encode(f"anyone:{self.leash}".encode()).decode()
        page_status, _, page = call(f"{self.door}/", headers={"Authorization": typed})
        assert page_status == 200 and "smoke-agent" in page and self.leash not in page, "the leash page, typed"
        for path, method, body in (
            ("/v1/agents", "POST", {"name": "intruder"}),
            ("/v1/agents/smoke-agent/grants/approve", "PUT", {"mode": "enforce"}),
            ("/v1/agents/smoke-agent/revoke", "POST", {}),
        ):
            status, _, _ = call(
                f"{self.door}{path}", method=method, body=body, headers={"Authorization": f"Bearer {self.agent}"}
            )
            assert status == 403, f"an agent reached the leash: {method} {path} answered {status}"
        status, _, text = call(
            f"{self.door}/v1/ops/silence",
            method="POST",
            body={"arguments": {"source": "inbound", "reason": "wearing the prefix"}},
            headers={"X-Admin-Token": self.leash, "X-Actor": "agent:smoke-agent"},
        )
        assert status == 400 and "may not act under the agent: prefix" in text, text[:200]
        # A person acts as themselves through the same operation.
        mine = self.leash_call(
            "/v1/ops/silence", "POST", {"arguments": {"source": "inbound", "reason": "a person's own press"}}
        )
        assert mine["outcome"] == "acted" and mine["mode"] == "enforce", mine
        self.leash_call("/v1/agents/smoke-agent/revoke", "POST", {})
        status, _, _ = call(f"{self.door}/v1/ops/whoami", headers={"Authorization": f"Bearer {self.agent}"})
        assert status == 401, "a revoked token still opens the door"
        leash = self.leash_call("/v1/agents")["leash"]
        assert [row["action"] for row in leash if row["agent"] == "smoke-agent"][:1] == ["revoke"]
        SAID.append(
            "people: three boards answer, a person's press is still theirs, the leash refused the agent, "
            "and revoking stopped the token at once"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--door", default="http://127.0.0.1:8400")
    parser.add_argument("--relay", default="http://127.0.0.1:8100")
    parser.add_argument("--probe", default="http://127.0.0.1:8088")
    parser.add_argument("--judge", default="http://127.0.0.1:8200")
    parser.add_argument("--cli", default="", help="the checkout's hookstack/hookstack/cli.py, to run it too")
    parser.add_argument("--probe-token", default="", help="the investigator's console token, as its container sees it")
    parser.add_argument("--leash", default="", help="the door's admin key, as its container sees it")
    args = parser.parse_args()
    assert args.leash, "the door's admin key is needed (--leash): a person makes the agent here"
    started = time.time()
    try:
        Smoke(args).run()
    except AssertionError as exc:
        print(f"DOOR RED — {exc}", file=sys.stderr)
        for line in SAID:
            print(f"  reached: {line}", file=sys.stderr)
        return 1
    for line in SAID:
        print(f"  {line}")
    print(f"door: an agent worked the queue as far as a person allowed, in {time.time() - started:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
