"""`python -m hookstack` — the door's command line; `python -m hookstack serve` runs it."""

from __future__ import annotations

from hookstack.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
