#!/usr/bin/env python3
"""Generate work-data/egress-tls for credential-bound egress inspection.

Adapted for the work deployment. Run it
after changing a provider key, an AWS credential or a kubeconfig, then recreate
the doors and probe containers:

    python3 scripts/egress-tls.py
    docker compose -p hookstack-work --env-file .env \\
      -f deploy/docker-compose.work.yml up -d --no-deps --force-recreate doors probe-plan probe-watch probe-work

It reads .env in the repository root (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN,
ANTHROPIC_BASE_URL, any other *_API_KEY / *_AUTH_TOKEN, and EGRESS_KEY_HOSTS),
the AWS credentials files under work-data/ and the kubeconfigs under work-data/.

What it writes:

  work-data/egress-tls/ca.crt, ca.key   CA the doors container uses to terminate
                                        TLS; its name constraints cover only
                                        amazonaws.com and the configured API-key hosts
  work-data/egress-public/ca.crt        the public half, mounted read-only into the
                                        probes so their TLS clients trust the proxy
  work-data/egress-tls/aws-key-ids      allowed long-lived AWS Access Key IDs (no secrets)
  work-data/egress-tls/api-keys.sha256  SHA-256 of the allowed provider API keys
  work-data/egress-tls/lark-webhooks.sha256  SHA-256 of the allowed Lark webhook tokens
  work-data/egress-tls/key-hosts        hosts whose API key is checked
  work-data/egress-tls/eks-ca.pem       the real cluster CAs, used by the proxy
                                        when it verifies EKS upstreams
  work-data/egress-tls/ca-hosts         hosts the current CA covers

It also rewrites certificate-authority-data in the work kubeconfigs to the new
CA and adds ca_bundle = /run/egress-tls/ca.crt to the work AWS configs. To turn
inspection on, set these two lines in .env and recreate the affected containers:

    EGRESS_INSPECT_DIR=/run/egress-tls
    EGRESS_CA_CERT=/run/egress-tls/ca.crt

The CA's private key stays in work-data/egress-tls/, which only the doors
container mounts. An empty allowlist is valid: that credential type is refused.
"""

from __future__ import annotations

import argparse
import base64
import configparser
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
CA_IN_CONTAINER = "/run/egress-tls/ca.crt"
CA_CONFIG = """[req]
distinguished_name=dn
x509_extensions=v3
prompt=no
[dn]
CN=hookstack egress-proxy CA
[v3]
basicConstraints=critical,CA:TRUE,pathlen:0
keyUsage=critical,keyCertSign,cRLSign
subjectKeyIdentifier=hash
nameConstraints=critical,{names}
"""


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in read(path).splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        name, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[name.strip()] = value
    return values


def settings(env_file: Path) -> dict[str, str]:
    values = dotenv(env_file)
    values.update(os.environ)
    return values


def provider_keys(env: dict[str, str]) -> set[str]:
    keys = set()
    for name, value in env.items():
        if not value or "${" in value:
            continue
        if name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN") or name.endswith(("_API_KEY", "_AUTH_TOKEN")):
            keys.add(value.strip())
    return {k for k in keys if k}


def key_hosts(env: dict[str, str]) -> set[str]:
    hosts = {h.strip().lower() for h in env.get("EGRESS_KEY_HOSTS", "").split(",") if h.strip()}
    hosts.add("api.anthropic.com")
    for name in ("ANTHROPIC_BASE_URL", "OPENAI_BASE_URL"):
        value = env.get(name, "").strip()
        if value.startswith("https://"):
            host = urlsplit(value).hostname
            if host:
                hosts.add(host.lower())
    return hosts


def lark_webhooks(env: dict[str, str]) -> set[str]:
    """Bot tokens embedded in any Lark webhook URL value in the environment."""
    tokens = set()
    pattern = re.compile(r"/open-apis/bot/v2/hook/([A-Za-z0-9_-]{8,})")
    for value in env.values():
        tokens.update(pattern.findall(value or ""))
    return tokens


def work_data(env: dict[str, str]) -> Path:
    return Path(env.get("HOOKSTACK_WORK_DATA", str(ROOT / "work-data")))


def host_path(value: str) -> Path:
    """Compose resolves relative paths against deploy/; try that first."""
    path = Path(value)
    if path.is_absolute():
        return path
    candidate = ROOT / "deploy" / path
    return candidate if candidate.exists() or not (ROOT / path).exists() else ROOT / path


def aws_dirs(data: Path, env: dict[str, str]) -> list[Path]:
    dirs = [
        data / "probe-plan-secrets" / "aws",
        data / "probe-work-secrets" / "aws",
        data / "probe-work" / "aws",  # PROBE_WORK_AWS_DIR unset -> /data/aws in the volume
    ]
    for name in ("PROBE_PLAN_SECRETS", "PROBE_WORK_SECRETS"):
        value = env.get(name, "")
        if value and not value.startswith("/"):
            path = host_path(value)
            dirs.append(path / "aws" if path.name != "aws" else path)
    for name in ("PROBE_PLAN_AWS_DIR", "PROBE_WORK_AWS_DIR"):
        value = env.get(name, "")
        if value.startswith("/data/secrets"):
            dirs.append(data / ("probe-work-secrets" if name == "PROBE_WORK_AWS_DIR" else "probe-plan-secrets") / "aws")
        elif value and not value.startswith("/"):
            dirs.append(host_path(value))
    seen: list[Path] = []
    for directory in dirs:
        if directory not in seen:
            seen.append(directory)
    return seen


def aws_key_ids(dirs: list[Path]) -> set[str]:
    ids = set()
    for directory in dirs:
        parser = configparser.ConfigParser()
        try:
            parser.read(directory / "credentials")
        except configparser.Error:
            continue
        for section in parser.sections():
            value = parser[section].get("aws_access_key_id", "").strip()
            if re.fullmatch(r"AKIA[A-Z0-9]{12,}", value):
                ids.add(value)
    return ids


def patch_aws_config(dirs: list[Path]) -> int:
    changed = 0
    for directory in dirs:
        path = directory / "config"
        text = read(path)
        if not text:
            continue
        out: list[str] = []
        for line in text.splitlines():
            if line.startswith("ca_bundle"):
                continue
            out.append(line)
            if line.startswith("["):
                out.append(f"ca_bundle = {CA_IN_CONTAINER}")
        new = "".join(line + "\n" for line in out)
        if new != text:
            path.write_text(new, encoding="utf-8")
            changed += 1
    return changed


def kubeconfigs(data: Path) -> list[Path]:
    found = []
    for name in ("probe-plan-kube", "probe-work-kube"):
        for candidate in (data / name / "config", data / name):
            if candidate.is_file():
                found.append(candidate)
                break
    return found


def patch_kubeconfigs(paths: list[Path], ca: str, old: str, out_eks: Path) -> int:
    real = [c.strip() for c in read(out_eks).split("\n\n") if c.strip()]
    changed = 0
    for path in paths:
        text = read(path)
        try:
            kube = json.loads(text or "{}")
        except json.JSONDecodeError:
            print(f"skip {path}: not JSON (run: kubectl config view --raw --flatten -o json > {path})", file=sys.stderr)
            continue
        clusters = kube.get("clusters") or []
        for cluster in clusters:
            entry = cluster.get("cluster") or {}
            encoded = entry.get("certificate-authority-data")
            if encoded:
                try:
                    pem = base64.b64decode(encoded).decode().strip()
                except (ValueError, UnicodeDecodeError):
                    continue
                if pem not in (ca, old) and pem not in real:
                    real.append(pem)
            elif entry.get("certificate-authority"):
                pem = read((path.parent / entry["certificate-authority"]).resolve()).strip()
                if pem and pem not in (ca, old) and pem not in real:
                    real.append(pem)
            entry["certificate-authority-data"] = base64.b64encode((ca + "\n").encode()).decode()
            entry.pop("certificate-authority", None)
        if clusters:
            path.write_text(json.dumps(kube, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            changed += 1
    out_eks.write_text("\n\n".join(real) + ("\n" if real else ""), encoding="utf-8")
    return changed


def write_hashes(path: Path, secrets: set[str]) -> None:
    lines = sorted(hashlib.sha256(s.encode()).hexdigest() for s in secrets if s)
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")


def ensure_ca(out: Path, hosts: list[str]) -> str:
    crt, key, covered = out / "ca.crt", out / "ca.key", out / "ca-hosts"
    wanted = "\n".join(hosts) + "\n"
    if read(crt).strip() and key.exists() and read(covered) == wanted:
        return "reused"
    config = out / "ca.cnf"
    config.write_text(CA_CONFIG.format(names=",".join(f"permitted;DNS:{h}" for h in hosts)), encoding="utf-8")
    subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(key)], check=True)
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-new",
            "-sha256",
            "-days",
            "3650",
            "-key",
            str(key),
            "-config",
            str(config),
            "-out",
            str(crt),
        ],
        check=True,
    )
    config.unlink()
    covered.write_text(wanted, encoding="utf-8")
    return "generated"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", default=str(ROOT / ".env"))
    parser.add_argument(
        "--data-dir", default="", help="directory holding egress-tls/ and egress-public/ (default work-data)"
    )
    args = parser.parse_args()
    os.umask(0o077)
    env = settings(Path(args.env_file))
    data = Path(args.data_dir) if args.data_dir else work_data(env)
    out = data / "egress-tls"
    public = data / "egress-public"
    out.mkdir(parents=True, exist_ok=True)
    public.mkdir(parents=True, exist_ok=True)

    keys = provider_keys(env)
    lark = lark_webhooks(env)
    hosts = sorted(key_hosts(env))
    old_ca = read(out / "ca.crt").strip()
    status = ensure_ca(out, sorted({"amazonaws.com", "open.larksuite.com", *hosts}))
    ca = read(out / "ca.crt").strip()
    public_ca = public / "ca.crt"
    public_ca.write_text(ca + "\n", encoding="utf-8")

    write_hashes(out / "api-keys.sha256", keys)
    write_hashes(out / "lark-webhooks.sha256", lark)
    (out / "key-hosts").write_text("".join(h + "\n" for h in hosts), encoding="utf-8")

    dirs = aws_dirs(data, env)
    ids = aws_key_ids(dirs)
    (out / "aws-key-ids").write_text("".join(i + "\n" for i in sorted(ids)), encoding="utf-8")

    aws_changed = patch_aws_config(dirs)
    kube_changed = patch_kubeconfigs(kubeconfigs(data), ca, old_ca, out / "eks-ca.pem")

    print(
        f"egress TLS: CA {status}, {len(ids)} AWS key id(s), {len(keys)} API key(s), "
        f"{len(lark)} Lark webhook(s), key hosts {', '.join(hosts)}; "
        f"patched {aws_changed} AWS config(s), {kube_changed} kubeconfig(s)"
    )
    print(f"  private CA + lists: {out} (mounted into doors only)")
    print(f"  public CA:          {public} (mounted read-only into probes)")
    print("  Enable in .env: EGRESS_INSPECT_DIR=/run/egress-tls and EGRESS_CA_CERT=/run/egress-tls/ca.crt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
