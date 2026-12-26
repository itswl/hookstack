#!/usr/bin/env python3
"""Weekly-review data collection for a hookstack deployment: read-only, counts only.

Borrowed in shape from the reference deployment's weekly review collector and pointed
at hookstack's files and containers. It never prints message bodies, prompts,
paths carrying secrets, or environment values — only counts, statuses and
allowlisted host/reason names.

    python3 -B skills/weekly-review/collect.py --from 2026-12-01T09:00:00+08:00 [--to ...]
        [--deploy work|prod] [--data-dir work-data] [--no-docker]

Output has two judged lists:
  attention  things worth reading
  normal     looks odd but is designed to be that way (e.g. an isolated list miss)
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
SERIOUS_REASONS = {
    "foreign_credential",
    "sni_mismatch",
    "secret_value",
    "host_mismatch",
    "session_credential",
    "unsupported_auth",
    "s3_write",
    "k8s_write",
    "subresource",
    "upgrade",
    "chunked_body",
    "encrypted_client_hello",
    "plain_http_to_inspected",
    "lark_write",
    "peer_outside_compose",
    "non_public_destination",
}
# A few hosts refused once are worth a question only when they repeat; a burst
# of new names is usually someone typing a WebFetch URL without adding the host.
REPEATED_NOT_ALLOWED = 5
GATE_FAILURE_RATE = 0.01
DEPLOYS = {
    "work": {
        "compose": "deploy/docker-compose.work.yml",
        "project": "hookstack-work",
        "containers": [
            "work-hookrelay",
            "work-doors",
            "work-probe-plan",
            "work-probe-watch",
            "work-probe-work",
            "work-watch-signer",
            "work-sink",
            "work-lark-bridge",
            "work-hookstack",
        ],
    },
    "prod": {
        "compose": "hookprobe/deploy/docker-compose.prod.yml",
        "project": "hookprobe-prod",
        "containers": ["hookprobe-egress", "hookprobe"],
    },
}


def when(value: object) -> dt.datetime | None:
    if isinstance(value, (int, float)):
        return dt.datetime.fromtimestamp(float(value), dt.timezone.utc)  # noqa: UP017 — py3.9 host compatible
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def jsonl(path: Path):
    if not path.exists():
        return
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row


def ledger_files(path: Path) -> list[Path]:
    found = []
    for candidate in path.parent.glob(f"{path.name}.*"):
        suffix = candidate.name.rsplit(".", 1)[-1]
        if suffix.isdigit():
            found.append((int(suffix), candidate))
    found.sort(reverse=True)
    files = [p for _, p in found]
    if path.exists():
        files.append(path)
    return files


def run(*cmd: str) -> str | None:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def host_of(row: dict) -> str:
    if row.get("host"):
        return str(row["host"])
    target = str(row.get("target") or "")
    if not target:
        return "(unknown)"
    if target.startswith("["):
        return target.split("]", 1)[0] + "]"
    host, sep, port = target.rpartition(":")
    return host if sep and port.isdigit() else target


def reason_of(row: dict) -> str:
    raw = str(row.get("reason") or row.get("why") or row.get("code") or "")
    # Ledger rows written before the structured `reason` field carried only prose.
    lowered = raw.lower()
    if "allowlist" in lowered and "not on" in lowered:
        return "not_allowlisted"
    if "non-public" in lowered:
        return "non_public_destination"
    if "compose peer" in lowered:
        return "peer_outside_compose"
    if "port " in lowered and "not one" in lowered:
        return "port_denied"
    if lowered.startswith("did not resolve"):
        return "unresolvable"
    return raw


def egress_stats(ledger: Path, start: dt.datetime, end: dt.datetime) -> dict:
    decisions = collections.Counter()
    denied: dict[tuple[str, str, str], list] = {}
    before: set[str] = set()
    for row in jsonl_files(ledger):
        at = when(row.get("ts"))
        if not at or at >= end:
            continue
        host = host_of(row)
        if host.endswith(".amazonaws.com"):
            host = "*.amazonaws.com"
        event = row.get("event")
        decision = row.get("decision")
        if event == "egress.tls":
            decision = "allow" if decision == "allow" else "deny"
        elif event == "egress.refused" or (event is None and row.get("why")):
            decision = "deny"
        if at < start:
            if decision == "deny":
                before.add(host)
            continue
        decisions[str(decision or event or "unknown")] += 1
        if decision == "deny":
            reason = reason_of(row)
            seen = denied.setdefault((decision, reason, host), [0, at, at])
            seen[0], seen[1], seen[2] = seen[0] + 1, min(seen[1], at), max(seen[2], at)
    return {
        "decisions": dict(decisions),
        "not_allowed": [
            {
                "decision": d,
                "reason": r,
                "host": h,
                "count": n,
                "new": d == "deny" and h not in before,
                "first": a.isoformat(timespec="minutes"),
                "last": b.isoformat(timespec="minutes"),
            }
            for (d, r, h), (n, a, b) in sorted(denied.items(), key=lambda kv: -kv[1][0])
        ],
    }


def jsonl_files(path: Path):
    for candidate in ledger_files(path):
        yield from jsonl(candidate)


def gate_stats(path: Path, start: dt.datetime, end: dt.datetime) -> dict:
    gate: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for row in jsonl_files(path):
        at = when(row.get("ts"))
        if at and start <= at < end:
            gate[str(row.get("route") or "(unrouted)")][str(row.get("event") or "unknown")] += 1
    return {route: dict(counts) for route, counts in gate.items()}


def ro_stats(directory: Path, start: dt.datetime, end: dt.datetime) -> dict:
    result = {}
    for path in sorted(directory.glob("*.jsonl")) if directory.is_dir() else []:
        if path.name.startswith("_"):
            continue
        counts = collections.Counter()
        for row in jsonl_files(path):
            at = when(row.get("ts"))
            if not at or not start <= at < end:
                continue
            status, allowed = row.get("status"), row.get("decision") == "allow"
            counts["allowed"] += int(allowed)
            counts["upstream_rejected"] += int(allowed and status in (401, 403))
            counts["blocked_by_whitelist"] += int(not allowed and status in (403, 415))
            counts["bad_client_token"] += int(not allowed and status == 401)
        result[path.stem] = dict(counts)
    return result


def signer_stats(path: Path, start: dt.datetime, end: dt.datetime) -> dict:
    counts = collections.Counter()
    for row in jsonl(path):
        at = when(row.get("ts"))
        if at and start <= at < end:
            counts[str(row.get("decision") or row.get("event") or "unknown")] += 1
    return {"decisions": dict(counts)}


def containers(deploy: dict, start: dt.datetime) -> dict:
    form = (
        "{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}"
        '|{{.State.OOMKilled}}|{{.State.StartedAt}}|{{index .Config.Labels "com.docker.compose.config-hash"}}'
    )
    result = {}
    for name in deploy["containers"]:
        text = run("docker", "inspect", "--format", form, name)
        if text is None:
            result[name] = None
            continue
        try:
            status, health, oom, started, digest = text.strip().split("|")
        except ValueError:
            result[name] = None
            continue
        started_at = when(re.sub(r"\.\d+", "", started))
        want = run(
            "docker",
            "compose",
            "-p",
            deploy["project"],
            "--env-file",
            str(ROOT / ".env"),
            "-f",
            str(ROOT / deploy["compose"]),
            "config",
            "--hash",
            name,
        )
        result[name] = {
            "status": status,
            "health": health,
            "oom_killed": oom == "true",
            "started": started_at.isoformat() if started_at else None,
            "restarted_in_window": bool(started_at and started_at >= start),
            "compose_applied": None if not want else want.split()[-1] == digest,
        }
    return result


def judge(metrics: dict, start: dt.datetime, now: dt.datetime) -> tuple[list[str], list[str]]:
    bad: list[str] = []
    fine: list[str] = []
    for name, c in metrics["containers"].items():
        if c is None:
            continue
        if c["status"] != "running" or c["health"] not in ("healthy", "none") or c["oom_killed"]:
            bad.append(f"container {name}: {c['status']}/{c['health']}, OOM={c['oom_killed']}")
        if c["compose_applied"] is False:
            bad.append(f"container {name} does not match the current compose definition (not recreated?)")
    singles = []
    for row in metrics["egress"]["not_allowed"]:
        text = f"{row['host']} x{row['count']} ({row['first']} .. {row['last']})"
        if row["reason"] == "not_allowlisted":
            if row["new"] and row["count"] >= REPEATED_NOT_ALLOWED:
                bad.append(f"new, repeatedly refused off-list host: {text} — add it or investigate")
            else:
                singles.append(f"{row['host']}x{row['count']}")
        elif row["reason"] in ("unresolvable", "upstream"):
            fine.append(f"egress resolution/upstream failure {row['reason']}: {text}")
        else:
            bad.append(f"egress refused {row['reason']}: {text}")
    if singles:
        fine.append("isolated or already-known off-list hosts refused (allowlist working): " + ", ".join(singles))
    for name, c in metrics["ro_proxy"].items():
        if c.get("upstream_rejected"):
            bad.append(f"ro-proxy {name}: upstream rejected credentials {c['upstream_rejected']} time(s)")
        if c.get("blocked_by_whitelist"):
            fine.append(f"ro-proxy {name}: {c['blocked_by_whitelist']} request(s) blocked by the read-only allowlist")
    for route, c in metrics["mcp_gate"].items():
        ok, failed = c.get("call.forwarded", 0), c.get("call.failed", 0)
        if failed:
            text = f"mcp-gate {route}: {failed} failed, {ok} forwarded"
            (bad if failed > GATE_FAILURE_RATE * (ok + failed) else fine).append(text)
        for event, meaning in (
            ("call.refused", "called a tool not on the list"),
            ("route.refused", "asked for an unknown service"),
            ("call.unauthorized", "wrong gateway token"),
        ):
            if c.get(event):
                bad.append(f"mcp-gate {route} {event} x{c[event]}: {meaning}")
    return bad, fine


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from", dest="start", required=True, help="ISO time with timezone")
    parser.add_argument("--to", dest="end", default="", help="default: now")
    parser.add_argument("--deploy", choices=sorted(DEPLOYS), default="work")
    parser.add_argument(
        "--data-dir", default="", help="root holding mcp-gate/egress.jsonl etc. (default work-data or probe-data)"
    )
    parser.add_argument("--tz", default=os.environ.get("WATCH_TZ", "Asia/Singapore"))
    parser.add_argument("--no-docker", action="store_true", help="skip docker inspect/compose probes")
    args = parser.parse_args(argv)
    start = when(args.start)
    end = when(args.end) if args.end else dt.datetime.now(dt.timezone.utc)  # noqa: UP017
    if not start or not end or start >= end:
        parser.error("--from and --to must include a timezone and --from must be before --to")
    tz = ZoneInfo(args.tz)
    deploy = DEPLOYS[args.deploy]
    data = Path(args.data_dir) if args.data_dir else ROOT / ("work-data" if args.deploy == "work" else "probe-data")
    if not data.is_absolute():
        data = ROOT / data
    if args.deploy == "work":
        ledger = data / "mcp-gate" / "egress.jsonl"
        gate_path = data / "mcp-gate" / "calls.jsonl"
        ro_dir = data / "mcp-gate" / "ro-proxy"
        signer_path = data / "watch-signer" / "signals.jsonl"
    else:
        ledger = data / "egress" / "egress.jsonl"
        gate_path = data / "mcp-gate" / "calls.jsonl"
        ro_dir = data / "ro-proxy"
        signer_path = data / "watch-signer" / "signals.jsonl"
    metrics: dict = {
        "schema": 1,
        "deploy": args.deploy,
        "window": {
            "from": start.astimezone(tz).isoformat(timespec="seconds"),
            "to": end.astimezone(tz).isoformat(timespec="seconds"),
            "days": round((end - start).total_seconds() / 86400, 2),
        },
        "containers": {} if args.no_docker else containers(deploy, start),
        "egress": egress_stats(ledger, start, end),
        "mcp_gate": gate_stats(gate_path, start, end),
        "ro_proxy": ro_stats(ro_dir, start, end),
        "watch_signer": signer_stats(signer_path, start, end),
        "data_dir": str(data),
    }
    metrics["attention"], metrics["normal"] = judge(metrics, start, end)
    print(json.dumps(metrics, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
