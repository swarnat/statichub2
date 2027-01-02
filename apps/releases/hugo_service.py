"""Hugo-Dienst für Veröffentlichungen im eigenen netzlosen Container.

Anfrage: das Projekt als tar-Strom bis zum Ende der Verbindungshälfte. Antwort: eine
JSON-Zeile, bei Erfolg gefolgt von einem tar-Strom mit `site/` und, falls Hugo Bilder neu
berechnet hat, `cache/`. Der Dienst kennt weder Zugangsdaten noch Release-Volume.
"""

import json
import logging
import os
import socketserver
import subprocess  # nosec B404 - nur für die Fehlertypen
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import IO, Any, cast

from config.errorlog import configure, log_failure

from . import hugo_binary
from .archive import Limits, extract_stream, pack_stream
from .errors import InvalidArchiveError

logger = logging.getLogger(__name__)

BINARY = hugo_binary.BINARY
SOCKET = Path("/hugo-build/hugo.sock")
# Gilt getrennt für Eingabe und Ausgabe. Beide liegen im tmpfs von 1 GiB.
LIMITS = Limits(files=20_000, file_bytes=100 * 1024 * 1024, total_bytes=300 * 1024 * 1024)
BUILD_TIMEOUT = 300
CONNECTION_TIMEOUT = 600
CACHE = "resources"
ARGS = ["--gc", "--destination"]
# Große Bilder brauchen auf einem Kern länger als die 30 Sekunden je Seite, die Hugo vorsieht.
ENV = {"HUGO_TIMEOUT": f"{BUILD_TIMEOUT}s"}


class BuildError(Exception):
    """Abgelehnte Ausgabe. `reason` ist maschinenlesbar."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def cache_names(source: Path) -> set[str]:
    """Hugo benennt berechnete Bilder nach Inhalt und Auftrag, Namen genügen zum Vergleich."""
    root = source / CACHE
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def check_output(site: Path) -> None:
    total = count = pages = 0
    for path in site.rglob("*"):
        if path.is_symlink():
            raise BuildError("output")
        if path.is_file():
            count += 1
            total += path.stat().st_size
            pages += path.suffix.lower() in {".html", ".htm"}
    if count > LIMITS.files or total > LIMITS.total_bytes:
        raise BuildError("limit")
    if not pages:
        raise BuildError("empty")


def build(stream: IO[bytes], root: Path) -> bool:
    """Baut nach `root/out`. Liefert, ob sich der Bildcache geändert hat."""
    source = root / "src"
    source.mkdir()
    extract_stream(stream, source, LIMITS)
    before = cache_names(source)
    hugo_binary.invoke(
        root, [*ARGS, str(root / "out")], binary=BINARY, timeout=BUILD_TIMEOUT, env=ENV
    )
    check_output(root / "out")
    return cache_names(source) != before


class Handler(socketserver.StreamRequestHandler):
    timeout = CONNECTION_TIMEOUT

    def handle(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            try:
                changed = build(cast("IO[bytes]", self.rfile), root)
            except BuildError as exc:
                self._fail(exc, exc.reason)
            except subprocess.TimeoutExpired as exc:
                self._fail(exc, "timeout")
            except subprocess.CalledProcessError as exc:
                detail = exc.__notes__[-1] if exc.returncode > 0 else ""
                self._fail(exc, "invalid" if exc.returncode > 0 else "killed", detail)
            except (InvalidArchiveError, OSError, ValueError) as exc:
                self._fail(exc, "error")
            else:
                self._reply({"version": hugo_binary.VERSION})
                folders = {"site/": root / "out"}
                if changed:
                    folders["cache/"] = root / "src" / CACHE
                pack_stream(cast("IO[bytes]", self.wfile), folders)

    def _reply(self, data: dict[str, Any]) -> None:
        self.wfile.write(json.dumps(data).encode() + b"\n")

    def _fail(self, exc: Exception, reason: str, detail: str = "") -> None:
        log_failure(logger, exc, "Hugo-Build fehlgeschlagen (%s)", reason)
        self._reply({"failure": reason, "detail": detail})


class Server(socketserver.UnixStreamServer):
    """Baut nacheinander, weitere Verbindungen warten."""

    def handle_error(self, _request: object, _client_address: object) -> None:
        exc = sys.exception()
        if exc is not None:
            log_failure(logger, exc, "Verbindung fehlgeschlagen")


if __name__ == "__main__":
    configure()
    os.umask(0o077)
    SOCKET.unlink(missing_ok=True)
    with Server(str(SOCKET), Handler) as server:
        server.serve_forever()
