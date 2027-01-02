"""Echtes Caddy vor Django: interne Pfade, Größengrenzen und langsame Verbindungen."""

import contextlib
import shutil
import socket
import subprocess
import threading
import uuid
from collections.abc import Iterator
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest

from apps.domains.models import Domain
from apps.ops.caddy import RenderOptions, render_caddyfile
from tests.ops.test_acceptance_two_sites import _free_port, _wait

pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="Docker nicht verfügbar")

ADMIN, PREVIEW, SITE = "admin.example.net", "d-abc.preview.example.net", "shop.example.de"
MIB = 1024 * 1024


class Upstream(BaseHTTPRequestHandler):
    """Steht für Django und merkt sich, was ankommt."""

    seen: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        self.seen.append(self.path)
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_POST = do_GET  # noqa: N815 - Name der Basisklasse

    def log_message(self, *_args: Any) -> None:
        return


@pytest.fixture
def port(db: None, tmp_path: Path, settings: Any) -> Iterator[int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings.DJANGO_UPSTREAM = f"127.0.0.1:{server.server_port}"
    settings.ADMIN_HOST, settings.PREVIEW_BASE_DOMAIN = ADMIN, "preview.example.net"
    Domain.objects.create(hostname=SITE)
    http_port = _free_port()
    (tmp_path / "Caddyfile").write_text(
        render_caddyfile(RenderOptions(https=False, http_port=http_port))
    )
    name = f"statichub-proxy-{uuid.uuid4().hex[:8]}"
    command = ["caddy", "run", "--adapter", "caddyfile", "--config", "/etc/caddy/Caddyfile"]
    docker = ["docker", "run", "-d", "--rm", "--name", name, "--network", "host"]
    docker += ["-e", "STATICHUB_INTERNAL_TOKEN=x", "-v", f"{tmp_path}:/etc/caddy:ro", "caddy:2"]
    subprocess.run([*docker, *command], check=True, capture_output=True, timeout=60)
    try:
        _wait(http_port, ADMIN)
        Upstream.seen.clear()
        yield http_port
    finally:
        subprocess.run(["docker", "stop", "-t", "1", name], check=False, capture_output=True)
        server.shutdown()
        server.server_close()


def _request(port: int, host: str, path: str, body: bytes | None = None) -> int:
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        # Caddy lehnt zu große Anfragen ab, ohne sie ganz zu lesen.
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            connection.request("GET" if body is None else "POST", path, body, {"Host": host})
        return connection.getresponse().status
    finally:
        connection.close()


def test_internal_paths_never_reach_django(port: int) -> None:
    for host in (ADMIN, PREVIEW):
        for path in ("/internal/tls/ask", "/internal/functions/api/x", "//internal/x", "/internal"):
            assert _request(port, host, path) == 404
    assert Upstream.seen == []
    assert _request(port, ADMIN, "/login/") == 200
    assert _request(port, PREVIEW, "/") == 200


def test_slow_requests_wait_in_caddy(port: int) -> None:
    half = b"POST /login/ HTTP/1.1\r\nHost: %b\r\nContent-Length: 60000\r\n\r\n" + b"x" * 20000
    connections = []
    try:
        for host in (ADMIN, PREVIEW, SITE):
            connection = socket.create_connection(("127.0.0.1", port), timeout=5)
            connections.append(connection)
            path = b"POST /api/kontakt" if host == SITE else b"POST /login/"
            connection.sendall(half.replace(b"POST /login/", path) % host.encode())
        # Eine vollständige Anfrage danach beweist, dass Caddy die halben schon kannte.
        assert _request(port, ADMIN, "/fertig", b"x") == 200
        assert Upstream.seen == ["/fertig"]
        connections[0].sendall(b"x" * 40000)
        assert connections[0].recv(12) == b"HTTP/1.1 200"
    finally:
        for connection in connections:
            connection.close()


def test_size_limits(port: int) -> None:
    large = b"x" * (3 * MIB)
    for host, path in ((ADMIN, "/login/"), (PREVIEW, "/api/x"), (SITE, "/api/x")):
        assert _request(port, host, path, large) == 413
    assert _request(port, ADMIN, f"/domains/{uuid.uuid4()}/editor/", large) == 200
    assert _request(port, SITE, "/api/x", b"x" * MIB) == 200
