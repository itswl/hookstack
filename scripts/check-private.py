#!/usr/bin/env python3
"""Pre-commit check: private deployment content must not enter git.

Borrowed from the reference deployment's private-content check. Run it by hand or install it
as a pre-commit hook:

    python3 scripts/check-private.py
    ln -s ../../scripts/check-private.py .git/hooks/pre-commit

Three kinds of findings, none of which prints the matched secret value:
  1. a file that is never publishable is tracked or staged (`.env`,
     `work-data/`, `probe-data/`, `shadow-data/`, `reports/`, `.private-terms`);
  2. a word from `.private-terms` (one per line, # comments, case-insensitive)
     appears in a checked file;
  3. a credential shape or a value copied from `.env` appears in a checked file
     (AWS key ID, private key, Lark webhook token, Telegram/GitHub token,
     Anthropic key, machine-local /Users/<name>/ or /home/<name>/ path).

Exit 0 clean, 1 with `file:line: reason` findings.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NEVER_TRACKED = (".env", ".private-terms", "work-data/", "probe-data/", "shadow-data/", "data/", "reports/")
SHAPES = {
    "AWS Access Key ID": r"\b(?:AKIA|ASIA)(?![A-Z0-9]*(?:TEST|EXAMPLE|FAKE|O{4}|X{4}))[A-Z0-9]{16}\b",
    "private key": r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----\s*[A-Za-z0-9+/=]{20}",
    "Lark webhook token": r"/open-apis/bot/v2/hook/(?!.*(?:FAKE|TEST|EXAMPLE|SECRET|PLACEHOLDER))[A-Za-z0-9_-]{8,}",
    "Telegram bot token": r"\b[0-9]{8,10}:[A-Za-z0-9_-]{35}\b",
    "GitHub token": r"\bgh[pousr]_[A-Za-z0-9]{30,}\b",
    "Anthropic key": r"\bsk-ant-[A-Za-z0-9_-]{16,}",
    "local user path": r"/(?:Users|home)/(?!(?:Shared|probe|user|example|alice|bob|you|me)\b)[a-z][a-z0-9._-]+/",
}
SENSITIVE_ENV = re.compile(r"(SECRET|TOKEN|KEY|PASSWORD|PASSWD|AUTH|WEBHOOK)", re.I)
TOKEN_VALUE = re.compile(r"^[A-Za-z0-9+/_.-]{12,}$")


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip("'\"")
        if value and "${" not in value:
            values[key.strip()] = value
    return values


def env_secret_values(env: dict[str, str]) -> set[str]:
    secrets = set()
    for key, value in env.items():
        if not SENSITIVE_ENV.search(key) or len(value) < 12:
            continue
        if value.startswith(("http://", "https://")) or TOKEN_VALUE.match(value) is None:
            continue
        # A value with both letters and digits (or a long hex token) is likely a
        # credential; plain words like "enforce" or "Bearer" are not.
        if re.search(r"[0-9]", value) and re.search(r"[A-Za-z]", value):
            secrets.add(value)
    return secrets


def changed_files(root: Path) -> list[str]:
    done = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root,
        check=True,
        capture_output=True,
    )
    names = []
    for name in done.stdout.decode().split("\0"):
        if not name:
            continue
        path = root / name
        if path.is_file() and not any(p.is_symlink() for p in path.parents if root in p.parents):
            names.append(name)
    return names


def check(root: Path, names: list[str] | None = None) -> tuple[list[str], int, int]:
    names = names if names is not None else changed_files(root)
    terms_path = root / ".private-terms"
    terms = []
    if terms_path.is_file():
        terms = [
            t.strip()
            for t in terms_path.read_text(encoding="utf-8", errors="ignore").splitlines()
            if t.strip() and not t.lstrip().startswith("#")
        ]
    env = load_env(root / ".env")
    values = env_secret_values(env)
    problems: list[str] = []
    for name in names:
        norm = name.replace("\\", "/")
        never = norm in (".env", ".private-terms") or any(
            norm.startswith(item) for item in NEVER_TRACKED if item.endswith("/")
        )
        if never:
            problems.append(f"{name}: private/untracked-by-policy file must not enter git")
            continue
        try:
            data = (root / name).read_bytes()
        except OSError:
            continue
        if b"\0" in data[:4096]:
            continue
        text = data.decode("utf-8", errors="ignore")
        for number, line in enumerate([name, *text.splitlines()]):
            where = f"{name}:{number or 'filename'}"
            for term in terms:
                if term.lower() in line.lower():
                    problems.append(f"{where}: private term from .private-terms")
                    break
            for label, shape in SHAPES.items():
                if label != "private key" and re.search(shape, line):
                    problems.append(f"{where}: {label}")
            if any(value in line for value in values):
                problems.append(f"{where}: value from .env")
        if re.search(SHAPES["private key"], text):
            problems.append(f"{name}: private key")
    return problems, len(terms), len(values)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=str(ROOT), help="repository root (default: this checkout)")
    parser.add_argument("files", nargs="*", help="check only these paths instead of git's candidate set")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        names = args.files or changed_files(root)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"check-private: cannot list git files: {exc}", file=sys.stderr)
        return 2
    problems, terms, values = check(root, names)
    if problems:
        print("\n".join(problems))
        return 1
    if not (root / ".private-terms").is_file():
        print("note: no .private-terms file, checked credential shapes and .env values only", file=sys.stderr)
    print(f"no private content found ({len(names)} file(s), {terms} private term(s), {values} .env value(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
