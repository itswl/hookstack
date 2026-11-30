#!/usr/bin/env python3
"""What needs you this morning, as ONE signal for the pipe's watch door.

The board's four numbers and the cards waiting on a person, computed from the
pipe's two feeds the way the board computes them, printed as the signal that
`post_watch_signal.py` posts. So the answer arrives where the cards already
are — the chat, on a clock — instead of on a page nobody opens; the parking
note of 2026-09-08 called that the only useful form of an overview.

    HOOKRELAY_READ_TOKEN=… python3 scripts/needs_you.py --relay http://127.0.0.1:8100 \\
      | python3 scripts/post_watch_signal.py

`--json` prints the figures instead of the signal, for a person or a test.

The figures are the door's (`hookstack/hookstack/needs.py`): the operator's door
lists each waiting card as work an agent may answer or hand over, and a rule
with two homes is a rule that will eventually say two things. This script is
the clock and the printer.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

# The rules live in the operator's door's package, which is standard library
# only as far as this file needs it. Derived from where this file sits, so the
# script runs from any checkout with a bare `python3`.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hookstack"))

from hookstack.needs import analyse, signal  # noqa: E402


def _get(url: str, token: str, timeout: float = 15.0) -> object:
    headers = {"X-Read-Token": token} if token else {}
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 — operator URL  # nosec B310
        return json.loads(response.read().decode("utf-8", "replace"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--relay", default=os.environ.get("HOOKRELAY_URL", "http://127.0.0.1:8100"))
    ap.add_argument("--hours", type=float, default=24.0, help="the window for 'ended well'")
    ap.add_argument(
        "--board",
        default=os.environ.get("HOOKRELAY_BOARD_URL", ""),
        help="a link to put on the card, if the reader can open one",
    )
    ap.add_argument("--json", action="store_true", help="print the figures, not the signal")
    args = ap.parse_args()
    token = os.environ.get("HOOKRELAY_READ_TOKEN", "")
    base = args.relay.rstrip("/")
    try:
        timeline = _get(f"{base}/timeline?limit=100", token)
        status = _get(f"{base}/status?limit=400", token)
    except Exception as exc:  # noqa: BLE001 — the caller reports; a morning card must not look like a quiet day
        print(f"could not read the pipe at {base}: {exc}", file=sys.stderr)
        return 1
    now = time.time()
    figures = analyse(timeline, status, now=now, hours=args.hours)
    out = figures if args.json else signal(figures, now=now, board=args.board)
    print(json.dumps(out, ensure_ascii=False, indent=2 if args.json else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
