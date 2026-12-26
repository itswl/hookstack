#!/usr/bin/env python3
"""Summarise the egress ledger: what was refused, by which reason, and where.

The doors sidecar writes every refusal and every inspected TLS request to
`work-data/mcp-gate/egress.jsonl` (plus rotated `.1`, `.2`, ...). This reads it
without a service running and prints counts per reason/host, or selected rows.

    python3 scripts/audit_egress.py
    python3 scripts/audit_egress.py --since 2026-12-01 --reason foreign_credential
    python3 scripts/audit_egress.py --grep api.anthropic.com --tail 20 --json
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LEDGER = ROOT / "work-data" / "mcp-gate" / "egress.jsonl"
SERIOUS = ("foreign_credential", "sni_mismatch", "secret_value", "not_allowlisted")


def when(value: object) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value:
        try:
            return float(value)
        except ValueError:
            pass
        try:
            return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def parse_since(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        pass
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise SystemExit(f"audit_egress: --since {text!r} is neither an epoch nor ISO time") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)  # noqa: UP017 — keep host python 3.9 compatible
    return parsed.timestamp()


def ledger_files(path: Path) -> list[Path]:
    """Oldest first: rotations are .N ... .1, then the live file."""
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


def reason_of(row: dict) -> str:
    return str(row.get("reason") or row.get("why") or row.get("code") or "")


def host_of(row: dict) -> str:
    if row.get("host"):
        return str(row["host"])
    target = str(row.get("target") or "")
    if target.startswith("["):
        return target.split("]", 1)[0] + "]"
    host, sep, port = target.rpartition(":")
    return host if sep and port.isdigit() else target


def load(files: list[Path]) -> list[dict]:
    rows = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    rows.sort(key=lambda row: when(row.get("ts")) or 0.0)
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    parser.add_argument("--since", default="", help="epoch or ISO time")
    parser.add_argument("--reason", default="", help="only rows with this reason/code/why")
    parser.add_argument("--grep", default="", help="case-insensitive substring over the row JSON")
    parser.add_argument("--tail", type=int, default=0, help="also print the last N matching rows")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    since = parse_since(args.since) if args.since else 0.0
    rows = []
    for row in load(ledger_files(Path(args.ledger))):
        if (when(row.get("ts")) or 0.0) < since:
            continue
        if args.reason and args.reason not in reason_of(row):
            continue
        if args.grep and args.grep.lower() not in json.dumps(row, ensure_ascii=False).lower():
            continue
        rows.append(row)
    refusals = [
        r for r in rows if r.get("event") in ("egress.refused", "egress.tls") and r.get("decision", "deny") != "allow"
    ]
    by_event = collections.Counter(str(r.get("event") or "unknown") for r in rows)
    by_reason = collections.Counter(reason_of(r) or "unknown" for r in refusals)
    by_host = collections.Counter(host_of(r) or "unknown" for r in refusals)
    serious = [r for r in refusals if any(word in reason_of(r) for word in SERIOUS)]
    summary = {
        "ledger": args.ledger,
        "rows": len(rows),
        "refusals": len(refusals),
        "serious": len(serious),
        "by_event": dict(by_event.most_common()),
        "by_reason": dict(by_reason.most_common()),
        "by_host": dict(by_host.most_common(20)),
        "first": rows[0].get("ts") if rows else None,
        "last": rows[-1].get("ts") if rows else None,
    }
    if args.json:
        print(json.dumps({**summary, "tail": rows[-args.tail :] if args.tail else []}, ensure_ascii=False, indent=2))
        return 0
    print(f"egress ledger: {summary['rows']} rows, {summary['refusals']} refused, {summary['serious']} serious")
    if not rows:
        print("  (no rows matched; pass --ledger if the file is elsewhere)")
        return 0
    if by_event:
        print("  events:   " + ", ".join(f"{k}={v}" for k, v in by_event.most_common()))
    if by_reason:
        print("  reasons:  " + ", ".join(f"{k}={v}" for k, v in by_reason.most_common()))
    if by_host:
        print("  hosts:    " + ", ".join(f"{k}={v}" for k, v in by_host.most_common(10)))
    if args.tail:
        for row in rows[-args.tail :]:
            print("  " + json.dumps(row, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
