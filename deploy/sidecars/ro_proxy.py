"""Read-only proxy: the real upstream credential lives here, the agent gets a proxy token.

Ported from the reference deployment's read-only proxy. GitHub, Jira and Grafana tokens
can often write and there is no read-only token to hand out; giving one to a
probe is giving it to the agent, which reads any file mounted for it and has a
shell. The real credential stays in this container. The agent calls the proxy
with a token that is useless anywhere else.

One process serves several upstreams, routed by Host header: `<name>-proxy`
maps to `<CONFIG_DIR>/<name>.json`, the credential lives under
`<CREDS_ROOT>/<name>-proxy/`, and calls are recorded in
`<LEDGER_DIR>/<name>.jsonl`. Compose gives `doors` the network alias
`ro-proxy`; point a client at `http://<name>-proxy:8091`.

Per-upstream JSON:
  upstream          base URL, e.g. https://api.github.com
  allow             [{"method": "GET" | "POST", "path": "<regex, full path match>"}]
  forward_headers   request headers the client may send upstream
  default_accept    Accept value when the client sends none
  max_request_body  POST body limit in bytes; only application/json is accepted
  startup_check     GET path for a startup health probe; 401/403 disables the upstream
  ca_file           root CA for verifying the upstream (internal self-signed CA)
  timeout           upstream read timeout in seconds, default 30
  connect_check_timeout  when > 0, probe connectivity before forwarding; DNS is
                    bounded separately; failures are cached for a while
  unreachable_hint  appended to the 503 the agent sees when the upstream is down
A config naming a method other than GET/POST, or a POST rule without
max_request_body, refuses to load.

Credentials (`<CREDS_ROOT>/<name>-proxy/`):
  client-token            the proxy token the client sends as Bearer (one per upstream)
  upstream-authorization  full Authorization header sent upstream, e.g. "Bearer ..." or
                          "Basic ..." (never mounted into a probe)
If a credential is missing or rejected at startup, only that upstream is
disabled: its requests get 503 with the reason, `/health` reports it, and the
others keep working. A disabled upstream never falls back to another credential.

Rules (deny by default):
  * method AND path must match an allow rule; PUT/PATCH/DELETE/HEAD/OPTIONS are
    refused and never forwarded.
  * only the listed request headers are forwarded. Method-override headers and
    query parameters that change the method are never forwarded.
  * paths containing `..`, `//`, `;`, backslash or encoded separators are refused.
  * POST bodies must be application/json with Content-Length under the limit;
    chunked bodies are refused.
  * redirects are not followed. Location/Link pointing at the upstream are
    rewritten to the proxy; elsewhere they are returned as-is.
  * every request writes one ledger line: method, path, decision, status, bytes.

What it does not do: anything a permitted read endpoint returns is still read
and handed to the agent and the model. An allowlist written too broadly is the
operator's text; the proxy only obeys it. Stdlib only.
"""

from __future__ import annotations

import glob
import hmac
import json
import os
import re
import socket
import ssl
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request

from common import HttpHandler, HttpServer, Ledger

CONFIG_DIR = os.environ.get("ROPROXY_CONFIG_DIR", "/ro-proxy/config")
CREDS_ROOT = os.environ.get("ROPROXY_CREDS_ROOT", "/ro-proxy/creds")
LEDGER_DIR = os.environ.get("ROPROXY_LEDGER_DIR", "/data/ro-proxy")
PORT = int(os.environ.get("ROPROXY_PORT", "8091"))
MAX_RESPONSE = 20 * 1024 * 1024
TIMEOUT = 30

RETURN_HEADERS = (
    "Content-Type",
    "ETag",
    "Last-Modified",
    "Link",
    "Location",
    "Retry-After",
    "X-GitHub-Request-Id",
    "X-RateLimit-Limit",
    "X-RateLimit-Remaining",
    "X-RateLimit-Reset",
    "X-RateLimit-Used",
    "X-RateLimit-Resource",
)
SUSPICIOUS_PATH = re.compile(r"\.\.|//|;|\\|%2e|%2f|%3b|%5c|%00", re.IGNORECASE)
METHOD_OVERRIDE = re.compile(r"(^|&)(_method|x-http-method-override)=", re.IGNORECASE)
NAME = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
DNS_CHECK_SECONDS = 2.0
DOWN_CACHE_SECONDS = 60.0


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: ANN002, ANN003
        return None


def _raw_path_bytes(path: str) -> bytes:
    try:
        return path.encode("iso-8859-1")
    except UnicodeEncodeError:
        return path.encode("utf-8")


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def fail(message: str) -> None:
    sys.exit(f"{_stamp()} ro-proxy: {message}")


def log(message: str) -> None:
    print(f"{_stamp()} ro-proxy: {message}", file=sys.stderr, flush=True)


class Upstream:
    def __init__(self, name: str, cfg: dict, ledger_dir: str | None = None) -> None:
        self.name = name
        self.cfg = cfg
        self.upstream = str(cfg["upstream"]).rstrip("/")
        self.rules: list[tuple[str, re.Pattern]] = []
        for rule in cfg.get("allow", []):
            method = str(rule.get("method", "")).upper()
            if method not in ("GET", "POST"):
                fail(f"{name}.json: {method or 'empty'} method — read-only proxy accepts GET and POST rules only")
            self.rules.append((method, re.compile(rule["path"])))
        if not self.rules:
            fail(f"{name}.json: no allow rules")
        if any(m == "POST" for m, _ in self.rules) and int(cfg.get("max_request_body", 0)) <= 0:
            fail(f"{name}.json: a POST rule requires max_request_body")
        target_dir = ledger_dir or LEDGER_DIR
        os.makedirs(target_dir, exist_ok=True)
        self.ledger = Ledger(os.path.join(target_dir, f"{name}.jsonl"))
        handlers: list = [NoRedirect]
        if cfg.get("ca_file"):
            try:
                handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=cfg["ca_file"])))
            except OSError as exc:
                fail(f"{name}.json: cannot read ca_file: {exc}")
        self.opener = urllib.request.build_opener(*handlers)
        self.timeout = float(cfg.get("timeout", TIMEOUT))
        self.connect_check = float(cfg.get("connect_check_timeout", 0))
        self.hint = str(cfg.get("unreachable_hint", ""))
        parsed = urllib.parse.urlsplit(self.upstream)
        self.address = (parsed.hostname or "", parsed.port or (443 if parsed.scheme == "https" else 80))
        self.auth = ""
        self.client_token = ""
        self.problem = ""
        self._down_until = 0.0
        self._down_reason = ""
        self._down_lock = threading.Lock()
        self._probe_lock = threading.Lock()

    def load_credentials(self, creds_root: str | None = None) -> None:
        folder = os.path.join(creds_root or CREDS_ROOT, f"{self.name}-proxy")
        values = {}
        for item in ("upstream-authorization", "client-token"):
            path = os.path.join(folder, item)
            try:
                with open(path, encoding="utf-8") as handle:
                    values[item] = handle.read().strip()
            except OSError as exc:
                self.problem = f"cannot read {path} ({exc.strerror})"
                return
            if not values[item]:
                self.problem = f"{path} is empty"
                return
        self.auth, self.client_token = values["upstream-authorization"], values["client-token"]
        if not self.auth.startswith(("Bearer ", "Basic ")):
            self.problem = "upstream-authorization must start with 'Bearer ' or 'Basic '"
        elif self.client_token in self.auth:
            self.problem = "proxy token must not equal the upstream credential"

    def unreachable(self) -> str:
        if self.connect_check <= 0:
            return ""
        if cached := self._cached_down():
            return cached
        with self._probe_lock:
            if cached := self._cached_down():
                return cached
            reason = self._probe()
            with self._down_lock:
                if reason:
                    self._down_until, self._down_reason = time.monotonic() + DOWN_CACHE_SECONDS, reason
                else:
                    self._down_until, self._down_reason = 0.0, ""
        return reason

    def _cached_down(self) -> str:
        with self._down_lock:
            return self._down_reason if time.monotonic() < self._down_until else ""

    def _probe(self) -> str:
        host, port = self.address
        result: dict = {}

        def resolve() -> None:
            try:
                result["infos"] = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            except OSError as exc:
                result["error"] = exc

        worker = threading.Thread(target=resolve, daemon=True)
        worker.start()
        worker.join(min(DNS_CHECK_SECONDS, self.connect_check))
        if worker.is_alive():
            return "DNSTimeout"
        if "error" in result:
            return result["error"].__class__.__name__
        last = "OSError"
        for family, type_, proto, _canon, sockaddr in result.get("infos") or []:
            try:
                with socket.socket(family, type_, proto) as probe:
                    probe.settimeout(self.connect_check)
                    probe.connect(sockaddr)
                return ""
            except OSError as exc:
                last = exc.__class__.__name__
        return last

    def startup_check(self) -> None:
        if self.problem or not self.cfg.get("startup_check"):
            return
        probe = urllib.request.Request(
            self.upstream + self.cfg["startup_check"],
            headers={"Authorization": self.auth, "User-Agent": "hookstack-ro-proxy", "Accept": "application/json"},
        )
        try:
            with self.opener.open(probe, timeout=self.timeout):
                pass
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                self.problem = f"upstream rejected this credential ({exc.code})"
            else:
                log(f"{self.name} startup check returned {exc.code}; enabling anyway")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            log(f"{self.name} startup check could not reach upstream ({exc.__class__.__name__}); enabling anyway")


def load_upstreams(
    config_dir: str | None = None, creds_root: str | None = None, ledger_dir: str | None = None
) -> dict[str, Upstream]:
    config_dir = config_dir or CONFIG_DIR
    creds_root = creds_root or CREDS_ROOT
    ledger_dir = ledger_dir or LEDGER_DIR
    upstreams: dict[str, Upstream] = {}
    for path in sorted(glob.glob(os.path.join(config_dir, "*.json"))):
        name = os.path.basename(path)[: -len(".json")]
        if not NAME.match(name):
            fail(f"config filename {name!r} must use lowercase letters, digits and -")
        try:
            with open(path, encoding="utf-8") as handle:
                cfg = json.load(handle)
        except (OSError, ValueError) as exc:
            fail(f"cannot read config {path}: {exc}")
        upstreams[name] = Upstream(name, cfg, ledger_dir)
    if not upstreams:
        log(f"no upstream config in {config_dir}; every request will be refused")
    os.makedirs(ledger_dir, exist_ok=True)
    for upstream in upstreams.values():
        upstream.load_credentials(creds_root)
        upstream.startup_check()
        methods = ",".join(sorted({m for m, _ in upstream.rules}))
        state = f"disabled: {upstream.problem}" if upstream.problem else "enabled"
        log(f"{upstream.name}-proxy -> {upstream.upstream}, {len(upstream.rules)} rule(s) ({methods}), {state}")
    return upstreams


class Proxy(HttpHandler):
    server_version = "ro-proxy"
    sys_version = ""
    upstreams: dict[str, Upstream] = {}  # noqa: RUF012 — assigned at build/start
    unrouted: Ledger = Ledger("")

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """Per-call records go to the ledger, not stderr."""

    def _send(self, status: int, body: bytes, headers: list[tuple[str, str]]) -> None:
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if getattr(self, "command", "") != "HEAD":
            self.wfile.write(body)

    def _record(
        self, upstream: Upstream | None, decision: str, status: int, size: int, started: float, reason: str = ""
    ) -> None:
        fields = {
            "method": getattr(self, "command", ""),
            "host": (self.headers.get("Host") or "")[:80] if getattr(self, "headers", None) else "",
            "path": getattr(self, "path", "")[:500],
            "decision": decision,
            "status": status,
            "bytes": size,
            "ms": int((time.monotonic() - started) * 1000),
        }
        if reason:
            fields["reason"] = reason
        (upstream.ledger if upstream else type(self).unrouted).write(event="ro_proxy.request", **fields)

    def _deny(self, upstream: Upstream | None, status: int, reason: str, started: float) -> None:
        self.close_connection = True
        label = f"{upstream.name} " if upstream else ""
        body = json.dumps({"message": f"{label}read-only proxy refused this request: {reason}"}).encode()
        self._record(upstream, "deny", status, len(body), started, reason)
        self._send(status, body, [("Content-Type", "application/json")])

    def _route(self, started: float) -> Upstream | None:
        host = (self.headers.get("Host") or "").split(":", 1)[0].strip().lower()
        upstream = self.upstreams.get(host[: -len("-proxy")]) if host.endswith("-proxy") else None
        if upstream is None:
            self._deny(None, 421, f"unknown upstream host {host or '(empty)'}", started)
            return None
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        if upstream.problem:
            self._deny(upstream, 503, f"upstream disabled: {upstream.problem}", started)
            return None
        if (
            scheme.lower() not in ("bearer", "token")
            or not token.strip()
            or not hmac.compare_digest(token.strip().encode(), upstream.client_token.encode())
        ):
            self._deny(upstream, 401, "missing or wrong proxy token", started)
            return None
        return upstream

    def _refuse_method(self) -> None:
        started = time.monotonic()
        upstream = self._route(started)
        if upstream is not None:
            self._deny(upstream, 403, f"{self.command} is a write or unsupported method", started)

    do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _refuse_method  # noqa: N815

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/_proxy/health":
            broken = {name: u.problem for name, u in self.upstreams.items() if u.problem}
            body = json.dumps({"ok": not broken, "disabled": broken}).encode()
            self._send(503 if broken else 200, body, [("Content-Type", "application/json")])
            return
        self._forward()

    def do_POST(self) -> None:  # noqa: N802
        self._forward()

    def _forward(self) -> None:
        started = time.monotonic()
        upstream = self._route(started)
        if upstream is None:
            return
        self.path = urllib.parse.quote(_raw_path_bytes(self.path), safe="/?=&%:;@!$'()*+,[]~-._")
        path, _, query = self.path.partition("?")
        if not path.startswith("/") or SUSPICIOUS_PATH.search(path):
            self._deny(upstream, 403, "suspicious path segment", started)
            return
        if METHOD_OVERRIDE.search(query):
            self._deny(upstream, 403, "method override parameters are not accepted", started)
            return
        if not any(method == self.command and rx.fullmatch(path) for method, rx in upstream.rules):
            self._deny(upstream, 403, f"{self.command} {path} is not on the read-only allowlist", started)
            return
        down = upstream.unreachable()
        if down:
            self._deny(upstream, 503, f"cannot reach upstream ({down}). {upstream.hint}".strip(), started)
            return
        cfg = upstream.cfg
        body = None
        if self.command == "POST":
            if self.headers.get("Transfer-Encoding"):
                self._deny(upstream, 411, "chunked request bodies are not accepted", started)
                return
            if not self.headers.get("Content-Type", "").lower().startswith("application/json"):
                self._deny(upstream, 415, "request body must be application/json", started)
                return
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._deny(upstream, 411, "missing Content-Length", started)
                return
            if length < 0 or length > int(cfg["max_request_body"]):
                self._deny(upstream, 413, "request body too large", started)
                return
            body = self.rfile.read(length)
        headers = {name: self.headers[name] for name in cfg.get("forward_headers", []) if self.headers.get(name)}
        if cfg.get("default_accept"):
            headers.setdefault("Accept", cfg["default_accept"])
        if body is not None:
            headers["Content-Type"] = "application/json"
        headers["Authorization"] = upstream.auth
        headers["User-Agent"] = "hookstack-ro-proxy"
        request = urllib.request.Request(upstream.upstream + self.path, data=body, headers=headers, method=self.command)
        try:
            response = upstream.opener.open(request, timeout=upstream.timeout)
        except urllib.error.HTTPError as exc:
            response = exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            status = 503 if upstream.hint else 502
            self._deny(
                upstream, status, f"cannot reach upstream ({exc.__class__.__name__}). {upstream.hint}".strip(), started
            )
            return
        except Exception as exc:  # noqa: BLE001 — answer and record even unexpected failures
            self._deny(upstream, 502, f"forwarding failed ({exc.__class__.__name__})", started)
            return
        try:
            status = getattr(response, "status", None) or response.code
            try:
                data = response.read(MAX_RESPONSE + 1)
            except Exception:  # noqa: BLE001
                data = b""
            if len(data) > MAX_RESPONSE:
                self._deny(upstream, 502, f"response exceeds {MAX_RESPONSE // 1024 // 1024}MB", started)
                return
            own_base = f"http://{self.headers.get('Host')}"
            out = []
            for name in RETURN_HEADERS:
                value = response.headers.get(name)
                if value:
                    if name in ("Link", "Location"):
                        value = value.replace(upstream.upstream, own_base)
                    out.append((name, value))
            try:
                self._send(status, data, out)
            finally:
                self._record(upstream, "allow", status, len(data), started)
        finally:
            response.close()

    def handle_error(self, request: object, client_address: object) -> None:  # noqa: ARG002
        log(f"error serving {client_address}:\n{traceback.format_exc().rstrip()}")


def build() -> HttpServer:
    """Bind the read-only proxy; doors.py runs it beside the other sidecars."""
    Proxy.upstreams = load_upstreams()
    Proxy.unrouted = Ledger(os.path.join(LEDGER_DIR, "_unrouted.jsonl"))
    log(f"ready on :{PORT}, upstreams: {', '.join(f'{n}-proxy' for n in Proxy.upstreams) or 'none'}")
    return HttpServer(("0.0.0.0", PORT), Proxy)  # nosec B104 — compose network only


def main() -> int:
    with build() as server:
        server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
