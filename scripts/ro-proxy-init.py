#!/usr/bin/env python3
"""Scaffold one read-only proxy upstream: config, proxy token and upstream credential.

The read-only proxy (deploy/sidecars/ro_proxy.py) keeps real GitHub/Jira/Grafana
credentials inside the doors container. A probe holds only the per-upstream
client token and calls `http://<name>-proxy:8091`. This writes the files the
proxy expects under `work-data/ro-proxy/`:

    config/<name>.json                        allowlist + upstream URL
    creds/<name>-proxy/client-token           token the client sends (Bearer)
    creds/<name>-proxy/upstream-authorization real credential, never mounted into a probe

Examples (values come from environment variables, never printed):

    GITHUB_RO_AUTH="Bearer ghp_..." python3 scripts/ro-proxy-init.py github --auth-env GITHUB_RO_AUTH
    ATL_SITE=https://atlassian.internal.example ATL_EMAIL=me@example.com ATL_TOKEN=... \\
      python3 scripts/ro-proxy-init.py jira --from-atlassian
    GRAFANA_RO_AUTH="Bearer glsa_..." python3 scripts/ro-proxy-init.py grafana \\
      --upstream https://grafana.internal.example --auth-env GRAFANA_RO_AUTH

Existing config/credential files are never overwritten without --force. The
script prints paths, not token values; read client-token with your own eyes
when configuring the calling agent.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "deploy" / "sidecars" / "ro-proxy.example"
NAME_OK = set("abcdefghijklmnopqrstuvwxyz0123456789-")


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("'\"")
    return values


def pick(args: argparse.Namespace, env_file: dict[str, str], name: str) -> str:
    value = os.environ.get(name) or env_file.get(name) or ""
    return value.strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("name", help="upstream name: github, jira, grafana or your own [a-z0-9-]+")
    parser.add_argument("--data-dir", default=str(ROOT / "work-data" / "ro-proxy"))
    parser.add_argument("--upstream", default="", help="upstream base URL (default: template, or ATL_SITE for jira)")
    parser.add_argument("--auth-env", default="", help="environment variable holding 'Bearer ...' or 'Basic ...'")
    parser.add_argument("--auth-file", default="", help="file holding 'Bearer ...' or 'Basic ...'")
    parser.add_argument(
        "--from-atlassian", action="store_true", help="build Jira Basic auth from ATL_SITE/ATL_EMAIL/ATL_TOKEN"
    )
    parser.add_argument("--env-file", default=str(ROOT / ".env"), help="fallback .env for env lookups")
    parser.add_argument("--force", action="store_true", help="replace existing config, token and credential files")
    args = parser.parse_args(argv)
    if not args.name or not all(ch in NAME_OK for ch in args.name) or not args.name[0].isalpha():
        print(f"ro-proxy-init: invalid name {args.name!r} (lowercase letters, digits, -)", file=sys.stderr)
        return 2
    env_file = read_env_file(Path(args.env_file))
    data = Path(args.data_dir)
    config_dir, creds_dir = data / "config", data / "creds" / f"{args.name}-proxy"
    os.umask(0o077)
    config_dir.mkdir(parents=True, exist_ok=True)
    creds_dir.mkdir(parents=True, exist_ok=True)

    template = TEMPLATES / f"{args.name}.json"
    if template.is_file():
        cfg = json.loads(template.read_text(encoding="utf-8"))
    else:
        cfg = {"upstream": "", "allow": [{"method": "GET", "path": "/.*"}], "max_request_body": 0}
    upstream = args.upstream.strip()
    auth = ""
    if args.from_atlassian:
        site = pick(args, env_file, "ATL_SITE").rstrip("/")
        email = pick(args, env_file, "ATL_EMAIL")
        token = pick(args, env_file, "ATL_TOKEN")
        upstream = upstream or site
        if email and token:
            auth = "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode()
    if not upstream:
        upstream = cfg.get("upstream", "")
    if not upstream or "example.invalid" in upstream:
        print("ro-proxy-init: --upstream is required (or use --from-atlassian for jira)", file=sys.stderr)
        return 2
    cfg["upstream"] = upstream.rstrip("/")
    config_path = config_dir / f"{args.name}.json"
    if config_path.exists() and not args.force:
        print(f"kept existing config {config_path} (pass --force to replace)")
    else:
        config_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    token_path = creds_dir / "client-token"
    if token_path.exists() and not args.force:
        print(f"kept existing client token {token_path}")
    else:
        token_path.write_text("htro_" + secrets.token_hex(24) + "\n", encoding="utf-8")

    auth_path = creds_dir / "upstream-authorization"
    if args.auth_file:
        auth = Path(args.auth_file).read_text(encoding="utf-8").strip()
    elif args.auth_env:
        auth = pick(args, env_file, args.auth_env)
    if auth:
        if not auth.startswith(("Bearer ", "Basic ")):
            print("ro-proxy-init: upstream authorization must start with 'Bearer ' or 'Basic '", file=sys.stderr)
            return 2
        if auth_path.exists() and not args.force:
            print(f"kept existing upstream credential {auth_path} (pass --force to replace)")
        else:
            auth_path.write_text(auth + "\n", encoding="utf-8")
    elif not auth_path.exists():
        print(
            f"NOTE: {auth_path} is missing; write the real 'Bearer ...' or 'Basic ...' value there (not printed here)"
        )

    print(f"config: {config_path}")
    print(f"client token: {token_path}")
    print(f"upstream credential: {auth_path}")
    print(f"call from a probe: http://{args.name}-proxy:8091  (Authorization: Bearer <contents of client-token>)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
