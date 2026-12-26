"""Host-side deployment tools: init scaffold, TLS preflight, doctor, private check."""

from __future__ import annotations

import importlib.util
import os
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load(name: str):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def make_tls(data: Path, *, provider: bool = True) -> None:
    tls = data / "egress-tls"
    public = data / "egress-public"
    tls.mkdir(parents=True)
    public.mkdir(parents=True)
    for name in ("ca.crt", "ca.key", "aws-key-ids", "key-hosts", "lark-webhooks.sha256"):
        (tls / name).write_text("x\n", encoding="utf-8")
    (tls / "api-keys.sha256").write_text(("0" * 64 + "\n") if provider else "", encoding="utf-8")
    (public / "ca.crt").write_text("cert\n", encoding="utf-8")


def test_init_work_env_is_non_destructive_and_defaults_tls(tmp_path, capsys):
    init = load("init-work-env")
    env_file = tmp_path / ".env"
    env_file.write_text("WATCH_INGEST_SECRET=keep-me\nWATCH_OPERATOR=alice\n", encoding="utf-8")
    data = tmp_path / "work-data"
    assert init.main(["--env-file", str(env_file), "--data-dir", str(data)]) == 0
    first = env_file.read_text(encoding="utf-8")
    assert "WATCH_INGEST_SECRET=keep-me" in first
    assert "WATCH_OPERATOR=alice" in first
    values = dict(line.split("=", 1) for line in first.splitlines() if line and not line.startswith("#"))
    for key in ("WATCH_EVENT_SECRET", "HOOKPROBE_TOKEN", "WORK_READ_TOKEN", "LARK_BRIDGE_SECRET"):
        assert len(values[key]) == 48
    assert values["WATCH_INGEST_SECRET"] == "keep-me"
    assert values["EGRESS_INSPECT_DIR"] == "/run/egress-tls"
    assert values["EGRESS_CA_CERT"] == "/run/egress-tls/ca.crt"
    assert values["PROBE_PLAN_AWS_PROFILE"] == ""
    assert "LARK_WATCH_WEBHOOK" in values and values["LARK_WATCH_WEBHOOK"] == ""
    assert (data / "probe-plan-secrets" / "aws").is_dir()
    assert (data / "ro-proxy" / "config").is_dir()
    assert stat.S_IMODE((data / "probe-plan").stat().st_mode) == 0o700
    out = capsys.readouterr().out
    assert values["WATCH_EVENT_SECRET"] not in out
    assert "waiting for user to fill" in out
    # running again changes nothing
    assert init.main(["--env-file", str(env_file), "--data-dir", str(data)]) == 0
    assert env_file.read_text(encoding="utf-8") == first


def test_preflight_refuses_provider_without_tls_inspection(tmp_path):
    preflight = load("deploy_preflight")
    env = {"ANTHROPIC_API_KEY": "FAKE-KEY-FOR-TEST", "EGRESS_INSPECT_DIR": ""}
    problems = preflight.egress_problems(tmp_path, env)
    assert len(problems) == 1 and "EGRESS_INSPECT_DIR is empty" in problems[0]
    assert preflight.egress_problems(tmp_path, {}) == []


def test_preflight_requires_generated_files_ca_and_hashes(tmp_path):
    preflight = load("deploy_preflight")
    env = {
        "ANTHROPIC_API_KEY": "FAKE-KEY-FOR-TEST",
        "EGRESS_INSPECT_DIR": "/run/egress-tls",
        "EGRESS_CA_CERT": "/run/egress-tls/ca.crt",
        "EGRESS_TLS_HOST_DIR": str(tmp_path / "missing"),
    }
    assert any("no generated egress-tls" in p for p in preflight.egress_problems(tmp_path, env))
    make_tls(tmp_path, provider=False)
    env["EGRESS_TLS_HOST_DIR"] = str(tmp_path / "egress-tls")
    problems = preflight.egress_problems(tmp_path, env)
    assert any("api-keys.sha256 is empty" in p for p in problems)
    (tmp_path / "egress-tls" / "api-keys.sha256").write_text("0" * 64 + "\n", encoding="utf-8")
    assert preflight.egress_problems(tmp_path, env) == []
    env["EGRESS_CA_CERT"] = ""
    assert any("EGRESS_CA_CERT" in p for p in preflight.egress_problems(tmp_path, env))


def test_doctor_fails_when_provider_has_no_inspection(tmp_path):
    doctor = load("doctor")
    checks = doctor.file_checks({"ANTHROPIC_API_KEY": "FAKE-KEY-FOR-TEST"}, "", tmp_path / ".env")
    inspection = [c for c in checks if c.name == "egress TLS inspection"]
    assert inspection and inspection[0].level == doctor.MUST


def test_doctor_accepts_complete_generated_material(tmp_path):
    doctor = load("doctor")
    make_tls(tmp_path)
    env = {
        "ANTHROPIC_API_KEY": "FAKE-KEY-FOR-TEST",
        "EGRESS_INSPECT_DIR": "/run/egress-tls",
        "EGRESS_CA_CERT": "/run/egress-tls/ca.crt",
        "EGRESS_TLS_HOST_DIR": str(tmp_path),
    }
    checks = doctor.file_checks(env, "", tmp_path / ".env")
    by_name = {c.name: c for c in checks if c.name.startswith("egress")}
    assert by_name["egress TLS inspection"].level == doctor.OK
    assert by_name["egress CA trust"].level == doctor.OK
    assert "egress API key hashes" not in by_name
    (tmp_path / "egress-tls" / "api-keys.sha256").write_text("", encoding="utf-8")
    checks = doctor.file_checks(env, "", tmp_path / ".env")
    assert {c.name: c for c in checks if c.name == "egress API key hashes"}[
        "egress API key hashes"
    ].level == doctor.MUST


def test_check_private_reports_terms_and_env_values_without_printing(tmp_path):
    checker = load("check-private")
    (tmp_path / ".private-terms").write_text("# comment\nSecretCorp\n", encoding="utf-8")
    (tmp_path / ".env").write_text("LARK_BRIDGE_SECRET=abc123def456ghi789\n", encoding="utf-8")
    (tmp_path / "leak.md").write_text("we use SecretCorp and abc123def456ghi789\n", encoding="utf-8")
    (tmp_path / "clean.md").write_text("nothing private here\n", encoding="utf-8")
    problems, terms, values = checker.check(tmp_path, ["leak.md", "clean.md"])
    assert terms == 1 and values == 1
    assert any("leak.md:1: private term" in p for p in problems)
    assert any("leak.md:1: value from .env" in p for p in problems)
    assert not any("clean.md" in p for p in problems)
    assert all("SecretCorp" not in p and "abc123def456ghi789" not in p for p in problems)


def test_check_private_rejects_policy_files():
    checker = load("check-private")
    problems, _, _ = checker.check(Path("/nonexistent"), [".env", "work-data/x", ".private-terms.example"])
    assert any(p.startswith(".env:") for p in problems)
    assert any(p.startswith("work-data/x:") for p in problems)
    assert not any(".private-terms.example" in p for p in problems)


@pytest.mark.parametrize(
    "name", ["init-work-env.py", "egress-tls.py", "ro-proxy-init.py", "audit_egress.py", "check-private.py"]
)
def test_host_scripts_are_executable(name):
    assert os.access(ROOT / "scripts" / name, os.X_OK), name
