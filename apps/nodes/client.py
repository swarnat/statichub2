"""HTTP-Zugriff des Knotens auf den Master. Verschlüsselt wird durch das VPN."""

import hashlib
import json
import os
from http.client import HTTPConnection, HTTPException, HTTPResponse
from pathlib import Path
from urllib.parse import urlencode

from .protocol import NODE_HEADER, ProtocolError, Site, digest, is_hash

_CHUNK = 1024 * 1024
_MAX_DOCUMENT = 64 * _CHUNK
_NOT_MODIFIED = 304


class MasterError(Exception):
    """Der Master ist nicht erreichbar oder lehnt die Anfrage ab."""

    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        # 0: keine Antwort erhalten
        self.status = status


class Master:
    def __init__(self, host: str, port: int, token: str, *, timeout: float = 120) -> None:
        self._connection = HTTPConnection(host, port, timeout=timeout)
        self._token = token

    def close(self) -> None:
        self._connection.close()

    def _request(
        self,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        accept: tuple[int, ...] = (200,),
    ) -> HTTPResponse:
        try:
            try:
                response = self._send(path, body, headers or {})
            except ConnectionError:
                # Ein Reload von Caddy auf dem Master beendet offene Verbindungen.
                self.close()
                response = self._send(path, body, headers or {})
        except (OSError, HTTPException) as exc:
            self.close()
            raise MasterError("Der Master ist nicht erreichbar.") from exc
        if response.status not in accept:
            self.close()
            hint = " Token prüfen." if response.status == 401 else ""  # noqa: PLR2004
            raise MasterError(
                f"Der Master antwortet mit Status {response.status}.{hint}", response.status
            )
        return response

    def _send(self, path: str, body: bytes | None, headers: dict[str, str]) -> HTTPResponse:
        method = "GET" if body is None else "POST"
        self._connection.request(method, path, body, {NODE_HEADER: self._token, **headers})
        return self._connection.getresponse()

    def _document(self, response: HTTPResponse) -> bytes:
        try:
            data = response.read(_MAX_DOCUMENT + 1)
        except (OSError, HTTPException) as exc:
            self.close()
            raise MasterError("Die Antwort des Masters ist unvollständig.") from exc
        if len(data) > _MAX_DOCUMENT:
            self.close()
            raise ProtocolError("Die Antwort des Masters ist zu groß.")
        return data

    def state(self, known: str) -> bytes | None:
        """Sollzustand oder `None`, wenn er sich seit `known` nicht geändert hat."""
        headers = {"If-None-Match": f'"{known}"'} if known else {}
        response = self._request("/node/v1/state", headers=headers, accept=(200, _NOT_MODIFIED))
        data = self._document(response)
        return None if response.status == _NOT_MODIFIED else data

    def manifest(self, site: str, artifact: str) -> dict[str, tuple[int, str]]:
        data = self._document(self._request(f"/node/v1/sites/{site}/artifacts/{artifact}"))
        try:
            files = {str(name): (size, sha) for name, (size, sha) in json.loads(data).items()}
        except (ValueError, TypeError, AttributeError) as exc:
            raise ProtocolError("Die Dateiliste ist ungültig.") from exc
        if not all(
            type(size) is int and size >= 0 and is_hash(sha) for size, sha in files.values()
        ):
            raise ProtocolError("Die Dateiliste enthält ungültige Werte.")
        return files

    def certificate(self, site: str, expected: str) -> bytes:
        pem = self._document(self._request(f"/node/v1/sites/{site}/certificate"))
        if digest(pem) != expected:
            raise ProtocolError("Das Zertifikat hat sich während des Abrufs geändert.")
        return pem

    def download(self, site: Site, name: str, expected: tuple[int, str], target: Path) -> None:
        """Lädt eine Datei und prüft Größe und Hash, bevor sie verwendet wird."""
        size, checksum = expected
        query = urlencode({"path": name})
        response = self._request(
            f"/node/v1/sites/{site.uuid}/artifacts/{site.artifact}/file?{query}"
        )
        actual, received = hashlib.sha256(), 0
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(target, flags, 0o644), "wb") as handle:
            while received <= size:
                try:
                    chunk = response.read(_CHUNK)
                except (OSError, HTTPException) as exc:
                    self.close()
                    raise MasterError("Der Download wurde unterbrochen.") from exc
                if not chunk:
                    break
                received += len(chunk)
                actual.update(chunk)
                handle.write(chunk)
        if received != size or actual.hexdigest() != checksum:
            self.close()
            raise ProtocolError("Eine Datei stimmt nicht mit ihrer Prüfsumme überein.")

    def queue_key(self) -> bytes:
        return self._document(self._request("/node/functions/queue/key"))

    def deliver(self, entry: bytes) -> None:
        """Übergibt eine gepufferte Eingabe. Ohne Ausnahme ist sie erledigt."""
        headers = {"Content-Type": "application/json"}
        path = "/node/functions/queue/entries"
        self._document(self._request(path, body=entry, headers=headers, accept=(204,)))

    def ship(self, lines: bytes) -> None:
        headers = {"Content-Type": "application/x-ndjson"}
        path = "/node/functions/logs"
        self._document(self._request(path, body=lines, headers=headers, accept=(204,)))

    def report(self, state: str, problem: str) -> None:
        body = json.dumps({"state": state, "problem": problem}).encode()
        headers = {"Content-Type": "application/json"}
        self._document(self._request("/node/v1/report", body=body, headers=headers, accept=(204,)))
