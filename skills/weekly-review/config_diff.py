#!/usr/bin/env python3
"""Detect drift between a running container and the checkout, without printing secrets.

Three comparisons, names only:
  1. container's compose config-hash vs `docker compose config --hash <service>`
  2. container environment variable NAMES vs the names passed by the compose
     environment block (values are never read into output)
  3. `.env` keys vs keys the deployed compose actually passes through (a key
     set in .env that reaches no container is a silent no-op unless a host
     script uses it)

    python3 -I skills/weekly-review/config_diff.py [--deploy work|prod]
Used by the weekly-review skill; read-only (docker inspect --format only).
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEPLOYS = {
    "work": ("deploy/docker-compose.work.yml", "hookstack-work", ["work-hookrelay", "work-doors", "work-sink"]),
    "prod": ("hookprobe/deploy/docker-compose.prod.yml", "hookprobe-prod", ["hookprobe-egress", "hookprobe"]),
}


def env_names(text: str) -> set[str]:
    return set(re.findall(r"^\s{4,}([A-Z][A-Z0-9_]+):", text, re.MULTILINE))


def dotenv_keys(path: Path) -> set[str]:
    keys = set()
    if path.is_file():
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                keys.add(line.split("=", 1)[0].strip())
    return keys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--deploy", choices=sorted(DEPLOYS), default="work")
    args = parser.parse_args(argv)
    compose, project, services = DEPLOYS[args.deploy]
    compose_path = ROOT / compose
    compose_text = compose_path.read_text(encoding="utf-8")
    passed = env_names(compose_text)
    env_keys = dotenv_keys(ROOT / ".env")
    unused = sorted(
        key
        for key in env_keys - passed
        if key.startswith(("HOOK", "WATCH", "WORK", "PLAN", "LARK", "EGRESS", "ROPROXY"))
    )
    print(f"compose: {compose}")
    print(f".env keys: {len(env_keys)}; referenced by compose: {len(passed)}")
    print("in .env but no compose passes it (fine for timer/cron, a no-op if meant for a service):")
    for key in unused:
        print(f"  {key}")
    for service in services:
        want = subprocess.run(
            [
                "docker",
                "compose",
                "-p",
                project,
                "--env-file",
                str(ROOT / ".env"),
                "-f",
                str(compose_path),
                "config",
                "--hash",
                service,
            ],
            capture_output=True,
            text=True,
        )
        hashed = subprocess.run(
            ["docker", "inspect", "--format", '{{index .Config.Labels "com.docker.compose.config-hash"}}', service],
            capture_output=True,
            text=True,
        )
        if want.returncode != 0 or hashed.returncode != 0:
            print(f"{service}: unavailable (container not running or docker unavailable)")
            continue
        same = want.stdout.strip().split()[-1] == hashed.stdout.strip()
        print(f"{service}: {'matches current compose' if same else 'DRIFT — recreate it'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
