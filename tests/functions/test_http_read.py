"""`http_read.v1`: Felderbegrenzung, Secrets, Vorschau und SSRF-Schutz."""

import json
import socket
import threading
from collections.abc import Iterator
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar

import pytest

from apps.domains.models import Domain
from apps.functions import services, ssrf
from apps.functions.errors import BlockedTargetError, UpstreamError
from apps.functions.models import FunctionExecution
from apps.functions.secrets import set_secret, set_secret_enabled

from .conftest import call, deploy


class Upstream(BaseHTTPRequestHandler):
    requests: ClassVar[list[dict[str, str]]] = []

    def log_message(self, *_a: Any) -> None:
        return

    def do_GET(self) -> None:
        self.requests.append(
            {
                "path": self.path,
                "auth": self.headers.get("Authorization", ""),
                "host": self.headers.get("Host", ""),
            }
        )
        route = self.path.split("?")[0]
        if route == "/data":
            self._json({"preis": 9, "geheim": "nicht ausliefern", "name": "X"})
        elif route == "/redirect-evil":
            self._redirect("http://evil.example.org/data")
        elif route == "/redirect-self":
            self._redirect("/data")
        elif route == "/loop":
            self._redirect("/loop")
        elif route == "/big":
            self._send(200, b'{"a": "' + b"x" * 5000 + b'"}')
        elif route == "/text":
            self._send(200, b"kein json")
        elif route == "/list":
            self._send(200, b"[1,2]")
        elif route == "/error":
            self._send(500, b"{}")
        else:
            self._send(404, b"{}")

    def _json(self, payload: dict[str, Any]) -> None:
        self._send(200, json.dumps(payload).encode())

    def _send(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture
def upstream(settings: Any) -> Iterator[str]:
    Upstream.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings.FUNCTIONS_HTTP_ALLOW_PRIVATE = True  # nur im Test: lokaler Zielserver
    settings.FUNCTIONS_HTTP_ALLOWED_HOSTS = ["127.0.0.1"]
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def endpoint(admin_user: Any, domain: Domain, url: str, **config: Any) -> None:
    services.save_endpoint(
        admin_user,
        domain,
        method="GET",
        path="/api/preise",
        function="http_read.v1",
        config={"url": url, "fields": ["preis", "fehlt"], **config},
        access="public",
    )
    deploy(domain)


def get(domain: Domain, path: str = "/api/preise") -> Any:
    return call(path, domain=domain, method="GET", origin=None)


def test_returns_only_agreed_fields(domain: Domain, admin_user: Any, upstream: str) -> None:
    endpoint(admin_user, domain, upstream + "/data", params={"lang": "de"})
    response = get(domain)
    assert response.status_code == 200
    assert response.json() == {"preis": 9}
    assert "geheim" not in response.content.decode()
    assert Upstream.requests[0]["path"] == "/data?lang=de"
    assert Upstream.requests[0]["auth"] == ""


def test_bearer_token_from_secret_store(domain: Domain, admin_user: Any, upstream: str) -> None:
    set_secret(admin_user, domain, "production", "API_TOKEN", "tok-123")
    endpoint(admin_user, domain, upstream + "/data", token_secret="API_TOKEN")
    assert get(domain).status_code == 200
    assert Upstream.requests[0]["auth"] == "Bearer tok-123"


def test_secret_errors_are_clear_and_leak_nothing(
    domain: Domain, admin_user: Any, upstream: str, settings: Any
) -> None:
    from apps.functions import crypto  # noqa: PLC0415

    endpoint(admin_user, domain, upstream + "/data", token_secret="API_TOKEN")
    missing = get(domain)
    assert (missing.status_code, missing.json()["error"]) == (503, "secret_missing")
    secret = set_secret(admin_user, domain, "production", "API_TOKEN", "tok-123")
    set_secret_enabled(admin_user, secret, False)
    disabled = get(domain)
    assert disabled.json()["error"] == "secret_disabled"
    set_secret_enabled(admin_user, secret, True)
    settings.SECRETS_KEY = crypto.generate_key()
    broken = get(domain)
    assert broken.json()["error"] == "secret_unreadable"
    for response in (missing, disabled, broken):
        assert "tok-123" not in response.content.decode()
    assert not Upstream.requests  # nie ohne gültiges Secret abgefragt
    assert "tok-123" not in " ".join(FunctionExecution.objects.values_list("detail", flat=True))


def test_undeclared_secret_cannot_be_read(domain: Domain, admin_user: Any) -> None:
    import uuid  # noqa: PLC0415

    from apps.functions.context import ExecutionContext  # noqa: PLC0415
    from apps.functions.errors import SecretError  # noqa: PLC0415

    set_secret(admin_user, domain, "production", "FREMD", "x")
    ctx = ExecutionContext(
        domain, None, "production", uuid.uuid4(), "anonymous", allowed_secrets=frozenset({"OK"})
    )
    with pytest.raises(SecretError, match="nicht freigegeben"):
        ctx.secret("FREMD")


def test_secrets_are_separated_per_environment(
    domain: Domain, admin_user: Any, upstream: str
) -> None:
    set_secret(admin_user, domain, "preview", "API_TOKEN", "nur-vorschau")
    endpoint(admin_user, domain, upstream + "/data", token_secret="API_TOKEN")
    assert get(domain).json()["error"] == "secret_missing"


@pytest.mark.parametrize(
    ("path", "error"),
    [
        ("/redirect-evil", "target_blocked"),
        ("/loop", "upstream_error"),
        ("/text", "upstream_error"),
        ("/list", "upstream_error"),
        ("/error", "upstream_error"),
        ("/nix", "upstream_error"),
    ],
)
def test_upstream_problems_map_to_clean_errors(
    domain: Domain, admin_user: Any, upstream: str, path: str, error: str
) -> None:
    endpoint(admin_user, domain, upstream + path)
    response = get(domain)
    assert response.status_code in {403, 502}
    assert response.json()["error"] == error


def test_redirect_to_same_host_is_followed_and_limited(
    domain: Domain, admin_user: Any, upstream: str
) -> None:
    endpoint(admin_user, domain, upstream + "/redirect-self")
    assert get(domain).json() == {"preis": 9}
    assert [r["path"] for r in Upstream.requests] == ["/redirect-self", "/data"]


def test_response_size_limit(domain: Domain, admin_user: Any, upstream: str) -> None:
    endpoint(admin_user, domain, upstream + "/big", max_bytes=1000)
    response = get(domain)
    assert response.status_code == 502
    assert "zu groß" in response.json()["message"]


def test_authorization_is_not_forwarded_to_other_hosts() -> None:
    headers = {"Authorization": "Bearer x", "Accept": "a"}
    assert ssrf._strip_auth(headers, "a.example", "https://b.example/x") == {"Accept": "a"}
    assert ssrf._strip_auth(headers, "a.example", "https://a.example/y") == headers
    assert ssrf._strip_auth(None, "a.example", "https://b.example") is None


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://api.example.org/x",
        "gopher://api.example.org/",
        "https://user:pw@api.example.org/x",
        "https://nicht-freigegeben.example.org/x",
        "https://api.example.org:8443/x",
        "http:///nohost",
        "https://api.example.org.evil.example/x",
    ],
)
def test_target_checks_block(url: str, settings: Any) -> None:
    settings.FUNCTIONS_HTTP_ALLOWED_HOSTS = ["api.example.org"]
    with pytest.raises(BlockedTargetError):
        ssrf.check_target(url)


def test_target_check_accepts_allowlisted_host(settings: Any) -> None:
    settings.FUNCTIONS_HTTP_ALLOWED_HOSTS = ["API.example.org"]
    assert ssrf.check_target("https://api.example.org/a?b=1") == (
        "https",
        "api.example.org",
        None,
        "/a?b=1",
    )
    assert ssrf.check_target("http://api.example.org:80") == ("http", "api.example.org", 80, "/")


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "192.168.1.1",
        "172.16.0.1",
        "169.254.169.254",
        "0.0.0.0",  # noqa: S104 (Testdaten, keine Bindung)
        "::1",
        "fe80::1",
        "fc00::1",
        "::ffff:127.0.0.1",
        "224.0.0.1",
        "100.64.0.1",
    ],
)
def test_private_and_special_addresses_are_blocked(
    monkeypatch: pytest.MonkeyPatch, address: str
) -> None:
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_k: [(family, socket.SOCK_STREAM, 6, "", (address, 0))],
    )
    with pytest.raises(BlockedTargetError, match="nicht öffentliche"):
        ssrf.resolve_public("api.example.org")


def test_mixed_dns_answers_are_blocked_and_public_ones_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def answers(*addresses: str) -> Any:
        return lambda *_a, **_k: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, 0)) for a in addresses
        ]

    monkeypatch.setattr(socket, "getaddrinfo", answers("93.184.216.34", "10.0.0.1"))
    with pytest.raises(BlockedTargetError):
        ssrf.resolve_public("api.example.org")
    monkeypatch.setattr(socket, "getaddrinfo", answers("93.184.216.34"))
    assert ssrf.resolve_public("api.example.org") == "93.184.216.34"


def test_unresolvable_host(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_a: Any, **_k: Any) -> None:
        raise socket.gaierror

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    with pytest.raises(UpstreamError, match="auflösbar"):
        ssrf.resolve_public("api.example.org")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_k: [])
    with pytest.raises(UpstreamError):
        ssrf.resolve_public("api.example.org")


def test_loopback_target_is_blocked_in_production_settings(
    domain: Domain, admin_user: Any, settings: Any
) -> None:
    settings.FUNCTIONS_HTTP_ALLOWED_HOSTS = ["127.0.0.1"]
    settings.FUNCTIONS_HTTP_ALLOW_PRIVATE = False
    endpoint(admin_user, domain, "http://127.0.0.1/data")
    response = get(domain)
    assert response.status_code == 403
    assert response.json()["error"] == "target_blocked"


def test_https_connection_is_pinned_to_the_checked_address(
    monkeypatch: pytest.MonkeyPatch, settings: Any
) -> None:
    settings.FUNCTIONS_HTTP_ALLOWED_HOSTS = ["api.example.org"]
    seen: dict[str, Any] = {}

    class FakeResponse:
        status = 200

        headers = Message()

        def getheader(self, _name: str) -> None:
            return None

        def read(self, _n: int) -> bytes:
            return b'{"a": 1}'

    class FakeTLS:
        def __init__(self, host: str, ip: str, port: int | None, timeout: float) -> None:
            seen.update(host=host, ip=ip, port=port)

        def request(self, method: str, path: str, headers: dict[str, str], body: None) -> None:
            seen.update(method=method, path=path, headers=headers)

        def getresponse(self) -> FakeResponse:
            return FakeResponse()

        def close(self) -> None:
            seen["closed"] = True

    monkeypatch.setattr(ssrf, "_PinnedTLS", FakeTLS)
    monkeypatch.setattr(ssrf, "resolve_public", lambda _h: "93.184.216.34")
    result = ssrf.fetch("https://api.example.org/x", params={"q": "1"})
    assert result.body == b'{"a": 1}'
    assert (seen["host"], seen["ip"]) == ("api.example.org", "93.184.216.34")
    assert seen["path"] == "/x?q=1"
    assert seen["headers"]["Host"] == "api.example.org"
    assert seen["closed"]


def test_connection_errors_are_upstream_errors(upstream: str, settings: Any) -> None:
    settings.FUNCTIONS_HTTP_ALLOWED_HOSTS = ["127.0.0.1"]
    port = int(upstream.rsplit(":", 1)[1])
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free = probe.getsockname()[1]
    assert free != port
    with pytest.raises(UpstreamError, match="nicht erreichbar"):
        ssrf.fetch(f"http://127.0.0.1:{free}/x", timeout=1)


def test_redirect_without_location(monkeypatch: pytest.MonkeyPatch, upstream: str) -> None:
    class Handler(Upstream):
        def do_GET(self) -> None:
            self.send_response(302)
            self.send_header("Content-Length", "0")
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(UpstreamError, match="ohne Ziel"):
            ssrf.fetch(f"http://127.0.0.1:{server.server_address[1]}/x")
    finally:
        server.shutdown()
        server.server_close()


def test_config_validation_for_http_read(domain: Domain, admin_user: Any) -> None:
    base = {"url": "https://api.example.org/x", "fields": ["a"]}
    for bad in (
        {**base, "url": "ftp://x"},
        {**base, "timeout_seconds": 99},
        {**base, "max_bytes": 0},
        {**base, "params": {"a": 1}},
        {"url": base["url"]},
    ):
        with pytest.raises(services.ConfigurationError):
            services.save_endpoint(
                admin_user, domain, method="GET", path="/api/x", function="http_read.v1", config=bad
            )


def test_tls_context_verifies_certificates_and_hostnames() -> None:
    import ssl  # noqa: PLC0415

    from apps.functions.tls import strict_context  # noqa: PLC0415

    context = strict_context()
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
