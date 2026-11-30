"""GET /config promised redaction it did not do.

The docstring read "the running config with secrets redacted" while the handler
returned the file's bytes unchanged. It was true only by convention — every
config in this family writes `secret: ${NAME}` — and the failure mode is quiet:
somebody reads the promise, inlines a credential, and an endpoint hands it to
anyone holding the admin token.

What must NOT be masked is the other half of this, and the reason the pattern
excludes those cases itself rather than filtering afterwards.
"""

from __future__ import annotations

from hookrelay.app import _redact_secrets

CONFIG = """sources:
  - name: ww
    secret: ${WW_RELAY_SECRET}
    title: "{meta.alert_name}"
  - name: judge-notify
    # A loopback hop inside one deployment.
    secret: ""
    title: "{meta.alert_name}"
  - name: legacy
    secret: hunter2-the-real-one
channels:
  - name: to-lark
    type: bridge
    url: https://open.example/hook/URL-CARRIED-TOKEN
    secret: 'quoted-literal'
"""


def test_an_inline_secret_is_masked() -> None:
    out = _redact_secrets(CONFIG)
    assert "hunter2-the-real-one" not in out
    assert "quoted-literal" not in out
    assert out.count("secret: <redacted>") == 2


def test_an_unsigned_door_stays_visible() -> None:
    """The one thing this must never do. `secret: ""` says the door is unsigned,
    which is a fact an admin reading this needs — masking it would make an open
    door and a closed one look identical."""
    assert 'secret: ""' in _redact_secrets(CONFIG)


def test_a_reference_stays_visible() -> None:
    """The name is the useful half and the value is not in this file anyway."""
    assert "secret: ${WW_RELAY_SECRET}" in _redact_secrets(CONFIG)


def test_everything_else_is_byte_identical() -> None:
    """A YAML round-trip would have dropped the comments, and in these files the
    comments carry the reasoning. Only the two secret lines may differ."""
    before = CONFIG.splitlines()
    after = _redact_secrets(CONFIG).splitlines()
    assert len(before) == len(after)
    changed = [i for i, (a, b) in enumerate(zip(before, after, strict=True)) if a != b]
    assert [before[i].strip() for i in changed] == ["secret: hunter2-the-real-one", "secret: 'quoted-literal'"]


def test_a_credential_bearing_url_is_NOT_masked() -> None:
    """Pinned as a KNOWN limit, not as acceptable-in-general: this cannot tell a
    Lark bot URL (whose token is in the path) from an internal service address,
    so it masks neither. The docstring says so and points at ${REF}; /topology is
    the view that prints host only."""
    assert "URL-CARRIED-TOKEN" in _redact_secrets(CONFIG)


def test_a_block_scalar_secret_is_masked_with_its_body() -> None:
    """The inline pattern only saw the `|`, so the indented credential came back
    verbatim on an endpoint whose docstring promised redaction. The body is
    removed and the next key at the same indent is left alone."""
    config = """sources:
  - name: legacy
    secret: |
      hunter2-the-block-value
      and-the-second-line
    title: "{meta.alert_name}"
  - name: signed
    secret: ${REAL_SECRET}
"""
    out = _redact_secrets(config)
    assert "hunter2-the-block-value" not in out
    assert "and-the-second-line" not in out
    assert "secret: <redacted>" in out
    assert 'title: "{meta.alert_name}"' in out, "the next key survived"
    assert "secret: ${REAL_SECRET}" in out, "a reference still shows its name"


def test_windows_line_ends_stay_and_an_unsigned_door_stays_visible_on_them() -> None:
    """Found on 2026-11-30 while the patterns this replaced were being taken
    out: on a file with CRLF line ends they read the carriage return as a
    value. So an EMPTY secret — an unsigned door, the one fact this must never
    hide — came back as `<redacted>`, and every masked line lost its `\r`."""
    crlf = 'sources:\r\n  - name: a\r\n    secret:\r\n  - name: b\r\n    secret: ""\r\n    secret: hunter2\r\n'
    out = _redact_secrets(crlf)
    assert out == crlf.replace("hunter2", "<redacted>")
    assert _redact_secrets(crlf.replace("\r\n", "\r")) == out.replace("\r\n", "\r"), "bare carriage returns too"


def test_masking_takes_time_in_proportion_to_the_text() -> None:
    """The text is no longer only the operator's file: a proposed change to the
    config is masked on the way in (`POST /config/proposals`), and the patterns
    this replaced were quadratic in a run of blanks after `secret:` — 4,000 of
    them took 70 ms, which makes 200,000 a matter of minutes on the event loop."""
    import time

    hostile = "secret:a" + "\t" * 200_000 + "b\n" + "- secret:" + " \t" * 100_000 + "x"
    started = time.perf_counter()
    out = _redact_secrets(hostile)
    assert time.perf_counter() - started < 2.0, "masking went quadratic again"
    assert out == "secret:<redacted>\n- secret:" + " \t" * 100_000 + "<redacted>"


def test_a_block_scalar_is_one_whichever_way_round_its_header_is_written() -> None:
    """`|2-` and `|-2` are one header to YAML. The second was recognised and
    the first read as an ordinary value: its key line was masked and the body
    under it came back whole. Found with the two above, the same afternoon."""
    import yaml

    for header in ("|", "|-", ">+", "|-2", "|2-", ">2+", "| # a comment"):
        text = f"channels:\n  - name: a\n    secret: {header}\n      hunter2-line-one\n      line-two\n    url: https://x\n"
        if "#" not in header:
            assert "hunter2-line-one" in yaml.safe_load(text)["channels"][0]["secret"], "not the YAML this test means"
        out = _redact_secrets(text)
        assert "hunter2" not in out and "line-two" not in out, (header, out)
        assert out == "channels:\n  - name: a\n    secret: <redacted>\n    url: https://x\n", (header, out)


def test_only_the_key_itself_is_a_key() -> None:
    """Lines that look like one and are not: a longer key, a key inside a
    value, a comment, and a dash with nothing after it — which YAML reads as
    part of the name. Each comes back as it was written."""
    lookalikes = "secrets: a\nmy_secret: b\nnote: the secret: c\n# secret: d\n-secret: e\nsecret : f\n"
    assert _redact_secrets(lookalikes) == lookalikes
    listed = "- secret: g\n-\tsecret: h\n  -   secret: i\n"
    assert _redact_secrets(listed) == "- secret: <redacted>\n-\tsecret: <redacted>\n  -   secret: <redacted>\n"
