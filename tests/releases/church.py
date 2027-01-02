"""Nachgestelltes ChurchTools als echter HTTP-Server. Tests sprechen nie mit einem echten."""

import io
import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from apps.functions import ssrf

HOST = "gemeinde.church.tools"
URL = f"https://{HOST}"
TOKEN = "geheimes-token"
PASSWORD = "geheimes-passwort"
OK = 200


def picture(color: str = "green", kind: str = "WEBP") -> bytes:
    stream = io.BytesIO()
    Image.new("RGB", (40, 30), color).save(stream, kind)
    return stream.getvalue()


def appointment(number: int = 1, calendar: int = 2, **base: Any) -> dict[str, Any]:
    start = base.pop("start", "2027-01-17T09:00:00Z")
    end = base.pop("end", "2027-01-17T10:30:00Z")
    return {
        "appointment": {
            "base": {
                "id": number,
                "title": "Gottesdienst",
                "subtitle": None,
                "description": "**Herzlich** willkommen",
                "startDate": "2020-01-01T09:00:00Z",
                "allDay": False,
                "isInternal": False,
                "calendar": {"id": calendar},
                "meta": {"modifiedPerson": "Erika Beispiel"},
                **base,
            },
            "calculated": {"startDate": start, "endDate": end},
        }
    }


def post(number: int = 7, **values: Any) -> dict[str, Any]:
    return {
        "id": number,
        "title": "Gebetswoche",
        "content": "Jeden Abend",
        "groupVisibility": "public",
        "visibility": "group_visible",
        "group": {"domainIdentifier": "5"},
        "publishedDate": "2026-12-20T09:00:00Z",
        "expirationDate": None,
        "isBanned": False,
        "images": [],
        "actor": {"title": "Erika Beispiel"},
        **values,
    }


class Church:
    """Zustand des Servers. Gäste sehen nur öffentliche Kalender und Beiträge."""

    def __init__(self) -> None:
        self.calendars = [
            {"id": 2, "name": "Gemeinde", "isPublic": True},
            {"id": 42, "name": "Leitung", "isPublic": False},
        ]
        self.appointments = [appointment()]
        self.posts = [post()]
        self.groups = {5, 6}
        self.images: dict[str, bytes] = {}
        self.status: dict[str, int] = {}
        self.redirects: dict[str, str] = {}
        self.login_status = "success"
        self.password = PASSWORD
        self.requests: list[tuple[str, str, dict[str, str]]] = []

    def paths(self) -> list[str]:
        return [urlsplit(path).path for _, path, _ in self.requests]

    def known(self, headers: dict[str, str]) -> bool:
        return headers.get("authorization") == f"Login {TOKEN}" or "sitzung=gut" in headers.get(
            "cookie", ""
        )

    def answer(self, path: str, query: dict[str, list[str]], *, known: bool) -> Any:
        if path == "/api/whoami":
            return {"id": 3 if known else -1, "firstName": "Erika"}
        if path == "/api/calendars":
            return [c for c in self.calendars if c["isPublic"] or known]
        if path == "/api/calendars/appointments":
            wanted = {int(number) for number in query["calendar_ids[]"]}
            return [
                item
                for item in self.appointments
                if item["appointment"]["base"]["calendar"]["id"] in wanted
            ]
        if path == "/api/posts":
            return [p for p in self.posts if p["groupVisibility"] == "public" or known]
        if path.startswith("/api/groups/"):
            number = int(path.rsplit("/", 1)[1])
            return {"id": number} if known and number in self.groups else None
        return None


class Handler(BaseHTTPRequestHandler):
    church: Church

    def log_message(self, *_args: Any) -> None:
        pass

    def _reply(self, status: int, body: bytes, **headers: str) -> None:
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _special(self) -> bool:
        headers = {k.lower(): v for k, v in self.headers.items()}
        self.church.requests.append((headers["host"], self.path, headers))
        path = urlsplit(self.path).path
        if target := self.church.redirects.get(path):
            self._reply(302, b"", Location=target)
        elif status := self.church.status.get(path):
            self._reply(status, b'{"message": "interne Antwort"}')
        else:
            return False
        return True

    def do_GET(self) -> None:
        if self._special():
            return
        parts = urlsplit(self.path)
        if image := self.church.images.get(parts.path):
            self._reply(OK, image)
            return
        headers = {k.lower(): v for k, v in self.headers.items()}
        data = self.church.answer(
            parts.path, parse_qs(parts.query), known=self.church.known(headers)
        )
        status = OK if data is not None else 404
        self._reply(status, json.dumps({"data": data}).encode())

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self._special():
            return
        if body["password"] != self.church.password:
            self._reply(401, b'{"message": "falsch"}')
            return
        data = json.dumps({"data": {"status": self.church.login_status}}).encode()
        self._reply(OK, data, Set_Cookie="sitzung=gut; Path=/; Secure; HttpOnly")


@contextmanager
def serve(monkeypatch: pytest.MonkeyPatch, settings: Any) -> Any:
    """Leitet die geprüften HTTPS-Verbindungen auf den lokalen Server um."""
    church = Church()
    with ThreadingHTTPServer(
        ("127.0.0.1", 0), type("Bound", (Handler,), {"church": church})
    ) as server:
        port = server.server_address[1]

        def connect(_scheme: str, host: str, _ip: str, _port: Any, timeout: float) -> Any:
            return ssrf._Pinned(host, "127.0.0.1", port, timeout)

        monkeypatch.setattr(ssrf, "resolve_public", lambda _host: "127.0.0.1")
        monkeypatch.setattr(ssrf, "_connection", connect)
        settings.FUNCTIONS_HTTP_ALLOWED_HOSTS = [HOST, "fremd.example.org"]
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        try:
            yield church
        finally:
            server.shutdown()
