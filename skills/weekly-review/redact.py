#!/usr/bin/env python3
"""stdin -> stdout: remove private words and credential shapes from review text.

Adapted from the reference deployment's weekly review redactor for hookstack.

- Words in `reports/weekly-review/redact.txt` (or --words PATH) become
  [redacted]; lines starting with # are comments, matching is case-insensitive.
- Lark IDs (oc_, ou_, on_, om_) keep only the prefix.
- Authorization Bearer/Basic values, access_key/ticket/token/secret/api_key
  query parameters, bot webhook URLs, AWS key IDs, Telegram/GitHub/Anthropic
  tokens and 32+ alphanumeric runs are masked (40/64 hex digests stay: commit
  and sha256 values are evidence).

Words cannot catch unlisted names or chat content; the skill's rule is still
"report counts and ids, not message bodies". Self-check a report with:
    python3 -I skills/weekly-review/redact.py < report.md | cmp -s - report.md
"""

from __future__ import annotations

import argparse
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_WORDS = ROOT / "reports" / "weekly-review" / "redact.txt"


def load_words(path: pathlib.Path) -> list[str]:
    if not path.exists():
        print(f"note: no {path}, only generic shapes are masked", file=sys.stderr)
        return []
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]


def mask_long(match: re.Match) -> str:
    token = match.group(0)
    if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", token):
        return token
    return token[:4] + "…[masked]"


def redact(text: str, words: list[str]) -> str:
    for word in sorted(words, key=len, reverse=True):
        text = re.sub(re.escape(word), "[redacted]", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(o[cnum])_[0-9A-Za-z]{8,}", r"\1_[redacted]", text)
    text = re.sub(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}", r"\1 [redacted]", text)
    text = re.sub(
        r"(?i)\b(access_key|ticket|token|secret|api_key|apikey|password|passwd)=([^&\s\"']+)",
        r"\1=[redacted]",
        text,
    )
    text = re.sub(r"https?://[^\s\"']*/open-apis/bot/v2/hook/[^\s\"']+", "[webhook redacted]", text)
    text = re.sub(r"/open-apis/bot/v2/hook/[A-Za-z0-9_-]+", "/open-apis/bot/v2/hook/[redacted]", text)
    text = re.sub(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b", "AKIA[redacted]", text)
    text = re.sub(r"\b(sk-ant-|sk-)[A-Za-z0-9_-]{16,}", r"\1[redacted]", text)
    text = re.sub(r"\bgh[pousr]_[A-Za-z0-9]{16,}", "ghp_[redacted]", text)
    text = re.sub(r"\b((?:bot)?[0-9]{8,10}:)[A-Za-z0-9_-]{30,}", r"\1[redacted]", text)
    text = re.sub(r"[A-Za-z0-9]{32,}", mask_long, text)
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--words", default=str(DEFAULT_WORDS))
    args = parser.parse_args(argv)
    sys.stdout.write(redact(sys.stdin.read(), load_words(pathlib.Path(args.words))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
