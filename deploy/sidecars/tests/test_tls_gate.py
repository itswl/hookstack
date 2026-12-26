"""tls_gate.py: the credential-bound TLS checks the egress proxy applies.

Ported with the module from the reference deployment. Every test here is a way the gate could
look right while letting somebody else's credential through, or letting a
permitted credential do more than read.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import socket
import ssl
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tls_gate  # noqa: E402

OURS, OTHER = "AKIAEXAMPLE000000OUR", "AKIAEXAMPLE000000OTH"
ALLOWED = frozenset({OURS})


def sig(key=OURS):
    return (
        "Authorization",
        f"AWS4-HMAC-SHA256 Credential={key}/20261222/us-east-1/sts/aws4_request, SignedHeaders=host, Signature=00",
    )


def token(key=OURS, extra=""):
    url = f"https://sts.ap-southeast-1.amazonaws.com/?Action=GetCallerIdentity&X-Amz-Credential={key}%2F2026%2Fx{extra}"
    return ("Authorization", "Bearer k8s-aws-v1." + base64.urlsafe_b64encode(url.encode()).decode().rstrip("="))


def req(method="GET", target="/", headers=(), body=b""):
    return tls_gate.Request(method, target, list(headers), body)


class Base(unittest.TestCase):
    def refused(self, reason, fn, *args):
        with self.assertRaises(tls_gate.Refused) as caught:
            fn(*args)
        self.assertEqual(caught.exception.reason, reason)


class AwsTest(Base):
    host = "ec2.ap-southeast-1.amazonaws.com"

    def check(self, request, host=None):
        tls_gate.check_aws(host or self.host, request, ALLOWED)

    def test_own_key_passes(self):
        self.check(req("POST", "/", [sig()], b"Action=DescribeInstances"))
        self.check(req("GET", f"/k?X-Amz-Credential={OURS}%2F2026"), "b.s3.amazonaws.com")

    def test_foreign_or_missing_credentials(self):
        self.refused("foreign_credential", self.check, req("POST", "/", [sig(OTHER)]))
        self.refused("foreign_credential", self.check, req("GET", f"/?x-amz-credential={OTHER}/2026"))
        self.refused("foreign_credential", self.check, req("GET", f"/?AWSAccessKeyId={OTHER}"))
        self.refused("unsigned", self.check, req())
        self.refused("unsupported_auth", self.check, req("POST", "/", [("Authorization", "Bearer x")]))

    def test_mixed_credentials(self):
        self.refused("foreign_credential", self.check, req("GET", f"/?X-Amz-Credential={OTHER}", [sig()]))
        self.refused("duplicate_header", self.check, req("GET", "/", [sig(), sig(OTHER)]))
        two = (sig()[0], sig()[1] + f", Credential={OTHER}/x")
        self.refused("unsupported_auth", self.check, req("GET", "/", [two]))
        form = ("Content-Type", "application/x-www-form-urlencoded")
        self.refused(
            "foreign_credential", self.check, req("POST", "/", [sig(), form], f"X-Amz-Credential={OTHER}".encode())
        )

    def test_session_credentials(self):
        self.refused("session_credential", self.check, req("GET", "/", [sig(), ("X-Amz-Security-Token", "x")]))
        self.refused("session_credential", self.check, req("GET", "/?X-Amz-Security-Token=x", [sig()]))

    def test_s3_is_read_only(self):
        for host in (
            "s3.amazonaws.com",
            "b.s3.ap-southeast-1.amazonaws.com",
            "b.s3-ap-southeast-1.amazonaws.com",
            "s3-control.us-east-1.amazonaws.com",
            "b.s3.dualstack.us-east-1.amazonaws.com",
        ):
            self.check(req("GET", "/", [sig()]), host)
            for method in ("PUT", "POST", "DELETE"):
                self.refused("s3_write", self.check, req(method, "/", [sig()]), host)


class EksTest(Base):
    def check(self, request):
        return tls_gate.check_eks(request, ALLOWED)

    def test_tokens(self):
        self.check(req("GET", "/api/v1/pods", [token()]))
        self.refused("foreign_credential", self.check, req("GET", "/api/v1/pods", [token(OTHER)]))
        self.refused(
            "foreign_credential",
            self.check,
            req("GET", "/api/v1/pods", [("Authorization", "Bearer eyJhbGciOi.x.y")]),
        )
        self.refused("foreign_credential", self.check, req("GET", "/api/v1/pods"))
        self.refused(
            "foreign_credential", self.check, req("GET", "/api/v1/pods", [token(extra=f"&X-Amz-Credential={OTHER}")])
        )
        self.refused(
            "session_credential", self.check, req("GET", "/api/v1/pods", [token(extra="&X-Amz-Security-Token=x")])
        )

    def test_reads_only(self):
        for path in (
            "/version",
            "/api",
            "/apis/apps/v1/deployments",
            "/api/v1/namespaces/a/pods/p/log?follow=true",
            "/api/v1/namespaces/secrets",
            "/api/v1/namespaces/secrets/pods",
        ):
            self.assertEqual(self.check(req("GET", path, [token()])).target, path)
        self.check(req("POST", "/apis/authorization.k8s.io/v1/selfsubjectaccessreviews", [token()]))
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            self.refused("k8s_write", self.check, req(method, "/api/v1/namespaces/a/pods", [token()]))

    def test_subresources(self):
        for path in (
            "/api/v1/namespaces/a/pods/p/exec",
            "/api/v1/namespaces/a/pods/p/%65xec",
            "/api/v1/nodes/n/proxy/x",
            "/api/v1/namespaces/a/services/s/proxy/",
            "/api/v1/namespaces/a/pods/p/portforward",
            "/api/v1/namespaces/a/pods/p/attach",
            "/api/v1/proxy/namespaces/a/pods/p",
        ):
            self.refused("subresource", self.check, req("GET", path, [token()]))

    def test_secret_values(self):
        table = ("Accept", "application/json;as=Table;v=v1;g=meta.k8s.io,application/json")
        for path in (
            "/api/v1/secrets",
            "/api/v1/namespaces/a/secrets",
            "/api/v1/namespaces/a/secrets/s",
            "/api/v1/watch/secrets",
            "/api/v1/watch/namespaces/a/secrets/s",
            "/api/v1/namespaces/a/%73ecrets",
            "/api/v1/secrets/",
        ):
            self.refused("secret_value", self.check, req("GET", path, [token(), ("Accept", "application/json")]))
            self.refused("secret_value", self.check, req("GET", path + "?includeObject=Object", [token(), table]))
            out = self.check(req("GET", path + "?limit=5", [token(), table]))
            self.assertEqual(out.values("accept"), ["application/json;as=Table;v=v1;g=meta.k8s.io"])
            self.assertTrue(out.target.endswith("?limit=5&includeObject=None"))

    def test_odd_paths(self):
        for path in (
            "/api/v1//secrets",
            "/api/v1/x/../secrets",
            "/api/v1/%2e%2e/secrets",
            "/api/v1/a%2Fsecrets",
            "//api/v1/secrets",
        ):
            self.refused("bad_path", self.check, req("GET", path, [token()]))


class ParseTest(Base):
    def parse(self, raw):
        return tls_gate.read_request(io.BytesIO(raw))

    def test_plain(self):
        r = self.parse(b"POST / HTTP/1.1\r\nHost: a\r\nContent-Length: 2\r\n\r\nhiGET /")
        self.assertEqual((r.method, r.body), ("POST", b"hi"))
        self.assertIsNone(self.parse(b"\r\n"))

    def test_smuggling_and_upgrade(self):
        for raw, reason in (
            (b"GET / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n", "chunked_body"),
            (b"GET / HTTP/1.1\r\nUpgrade: websocket\r\n\r\n", "upgrade"),
            (b"GET / HTTP/1.1\r\nContent-Length: 1\r\nContent-Length: 2\r\n\r\nab", "duplicate_header"),
            (b"GET / HTTP/1.1\r\nContent-Length : 1\r\n\r\na", "malformed_request"),
            (b"GET / HTTP/1.1\r\nA: b\r\n folded\r\n\r\n", "malformed_request"),
            (b"GET / HTTP/1.1\r\nA: b\rC: d\r\n\r\n", "malformed_request"),
            (b"GET /a#b HTTP/1.1\r\n\r\n", "malformed_request"),
            (b"GET https://x/ HTTP/1.1\r\n\r\n", "malformed_request"),
            (b"POST / HTTP/1.1\r\nContent-Length: 9999999\r\n\r\n", "body_too_large"),
        ):
            self.refused(reason, self.parse, raw)

    def test_host_must_match(self):
        gate = object.__new__(tls_gate.Gate)
        gate.allowed = ALLOWED
        gate.key_hosts = frozenset()
        host = "sts.amazonaws.com"
        gate.check(host, req("POST", "/", [("Host", host), sig()]))
        self.refused("host_mismatch", gate.check, host, req("POST", "/", [("Host", "evil.s3.amazonaws.com"), sig()]))


def digest(*values):
    return frozenset(hashlib.sha256(v.encode()).hexdigest() for v in values)


class ApiKeyTest(Base):
    def check(self, *headers, target="/v1/chat/completions"):
        return tls_gate.check_api_key(req("POST", target, headers), digest("ours"))

    def test_own_key_passes(self):
        self.check(("Authorization", "Bearer ours"))
        self.check(("x-api-key", "ours"))
        self.check(target="/v1/models?key=ours")

    def test_every_credential_must_be_ours(self):
        self.refused("unsigned", self.check)
        self.refused("foreign_credential", self.check, ("Authorization", "Bearer other"))
        self.refused("foreign_credential", self.check, ("Authorization", "Bearer ours"), ("X-Api-Key", "other"))
        self.refused("unsupported_auth", self.check, ("Authorization", "Basic ours"))
        with self.assertRaises(tls_gate.Refused):
            self.check(("Authorization", "Bearer ours"), target="/v1/models?api_key=other")

    def test_cookies_are_dropped_not_forwarded(self):
        sent = self.check(("Authorization", "Bearer ours"), ("Cookie", "lb=1"), ("cookie", "session=other"))
        self.assertEqual(sent.values("cookie"), [])
        self.assertEqual(sent.one("authorization"), "Bearer ours")
        self.refused("unsigned", self.check, ("Cookie", "session=1"))


class LarkTest(Base):
    def check(self, request):
        tls_gate.check_lark(request, digest("FAKE-lark-token"))

    def test_registered_webhook_is_the_only_post_target(self):
        self.check(req("POST", "/open-apis/bot/v2/hook/FAKE-lark-token", [], b"{}"))
        self.refused(
            "foreign_credential", self.check, req("POST", "/open-apis/bot/v2/hook/FAKE-other-token", [], b"{}")
        )
        self.refused("lark_write", self.check, req("GET", "/open-apis/bot/v2/hook/FAKE-lark-token"))
        for path in ("/open-apis/bot/v2/hook/FAKE-lark-token/../other", "/open-apis/bot/v2/hook/FAKE-lark-token%2F"):
            with self.assertRaises(tls_gate.Refused) as caught:
                self.check(req("POST", path, [], b"{}"))
            self.assertIn(caught.exception.reason, ("foreign_credential", "lark_write"))

    def test_non_webhook_paths_are_read_only(self):
        self.check(req("GET", "/document/docs/en/"))
        self.check(req("HEAD", "/open-apis/bot/v2/hookx"))
        self.refused("lark_write", self.check, req("POST", "/open-apis/im/v1/messages", [], b"{}"))

    def test_webhook_token_never_reaches_the_ledger(self):
        fields = tls_gate.Gate.ledger_fields(
            tls_gate.LARK_HOST, req("POST", "/open-apis/bot/v2/hook/FAKE-secret-token?x=1", [], b"{}")
        )
        self.assertEqual(fields, {"method": "POST", "target": "/open-apis/bot/v2/hook/<token>"})


class LedgerFieldsTest(Base):
    def test_query_string_and_body_never_reach_the_ledger(self):
        fields = tls_gate.Gate.ledger_fields(
            "api.anthropic.com", req("POST", "/v1/messages?key=secret-token", [("Authorization", "Bearer x")])
        )
        self.assertEqual(fields, {"method": "POST", "target": "/v1/messages"})


def client_hello(name):
    out = ssl.MemoryBIO()
    context = ssl.create_default_context()
    context.check_hostname = False
    with contextlib.suppress(ssl.SSLWantReadError):
        context.wrap_bio(ssl.MemoryBIO(), out, server_hostname=name).do_handshake()
    return out.read()


class SniTest(Base):
    def check(self, data, host="a.example.com"):
        ours, theirs = socket.socketpair()
        with ours, theirs:
            theirs.sendall(data)
            theirs.shutdown(socket.SHUT_WR)
            return tls_gate.check_sni(ours, host)

    def test_same_name_passes_and_bytes_are_kept(self):
        hello = client_hello("a.example.com")
        self.assertEqual(self.check(hello), hello)
        body = hello[5:]
        split = b"".join(b"\x16\x03\x01" + len(part).to_bytes(2, "big") + part for part in (body[:40], body[40:]))
        self.assertEqual(self.check(split), split)

    def test_other_name_or_no_tls(self):
        self.refused("sni_mismatch", self.check, client_hello("b.example.com"))
        self.refused("no_sni", self.check, client_hello(None))
        self.refused("not_tls", self.check, b"GET / HTTP/1.1\r\nHost: a.example.com\r\n\r\n")
        self.refused("bad_client_hello", self.check, client_hello("a.example.com")[:50])

    def test_encrypted_client_hello(self):
        hello = client_hello("a.example.com")
        body = bytearray(hello[5:])
        body += b"\xfe\x0d\x00\x01\x00"
        at = 4 + 34
        at += 1 + body[at]
        at += 2 + int.from_bytes(body[at : at + 2], "big")
        at += 1 + body[at]
        body[at : at + 2] = (int.from_bytes(body[at : at + 2], "big") + 5).to_bytes(2, "big")
        body[1:4] = (len(body) - 4).to_bytes(3, "big")
        self.refused("encrypted_client_hello", self.check, b"\x16\x03\x01" + len(body).to_bytes(2, "big") + bytes(body))


class UpstreamRetryTest(unittest.TestCase):
    def attempt(self, outcomes):
        seen = []

        class Context:
            def wrap_socket(self, sock, server_hostname):
                seen.append(sock.getpeername())
                outcome = outcomes[len(seen) - 1]
                if isinstance(outcome, Exception):
                    raise outcome
                sock.close()
                return outcome

        with socket.create_server(("127.0.0.1", 0)) as server:
            first = socket.create_connection(server.getsockname())
            try:
                return tls_gate.Gate.open_upstream(Context(), first, "x"), seen
            except OSError as exc:
                return exc, seen

    def test_retries_the_same_address(self):
        result, seen = self.attempt([ssl.SSLEOFError(), ConnectionResetError(), "ok"])
        self.assertEqual((result, len(seen), len(set(seen))), ("ok", 3, 1))

    def test_gives_up(self):
        result, seen = self.attempt([ssl.SSLEOFError()] * 3)
        self.assertIsInstance(result, ssl.SSLEOFError)
        self.assertEqual(len(seen), 3)

    def test_bad_certificate_is_not_retried(self):
        self.assertEqual(len(self.attempt([ssl.SSLCertVerificationError()])[1]), 1)


if __name__ == "__main__":
    unittest.main()
