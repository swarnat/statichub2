"""Festes Hugo-Profil im eigenen netzlosen Container. Kein Git- oder Modellzugang."""

import base64
import csv
import logging
import os
import socketserver
import subprocess  # nosec B404 - ausschließlich festes Hugo-Binary ohne Shell
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from typing import IO
from urllib.parse import unquote, urlsplit

from django.conf import settings

from apps.releases.archive import safe_relative_path
from apps.releases.errors import InvalidArchiveError
from apps.releases.inventory import url_for_html_file
from config.errorlog import configure, log_failure

from . import runner
from .harness import HarnessError
from .projects import build_input, project_source
from .workspace import Workspace

logger = logging.getLogger(__name__)

Site = dict[str, bytes]
BINARY = "/usr/local/bin/hugo"
MAX_SITE = 90 * 1024 * 1024
MAX_FILES = 20000
MAX_LIST = 4 * 1024 * 1024
TIMEOUT = 120
MAX_LOG = 8192
_LOGS = "Details: docker compose logs editor-hugo"
FAILED = f"Hugo-Build fehlgeschlagen. {_LOGS}"
UNAVAILABLE = "Hugo-Dienst nicht erreichbar oder ohne Antwort. Container editor-hugo prüfen."
REASONS = {
    "timeout": (
        f"Hugo-Build nach {TIMEOUT} Sekunden abgebrochen (Zeitlimit). "
        "Dem Container editor-hugo mehr CPU geben oder weniger Bilder verarbeiten lassen."
    ),
    "killed": f"Hugo-Build vom System beendet, vermutlich zu wenig Speicher. {_LOGS}",
    "limit": "Hugo-Ausgabe überschreitet das Limit von 90 MiB oder 20.000 Dateien.",
}
INVALID = f"Hugo-Build abgelehnt. Konfiguration, Inhalte und Theme prüfen. {_LOGS}"


class InvalidBuildError(HarnessError):
    """Hugo hat die Quelldateien abgelehnt."""


class OutputLimitError(HarnessError):
    """Die Ausgabe ist zu groß."""


def _log_output(root: Path, errors: IO[bytes], output: bytes) -> None:
    """Letzte Hugo-Meldungen ins Docker-Log, ohne Steuerzeichen und temporäre Pfade.

    Warnungen stehen auf stderr, den eigentlichen Abbruchgrund schreibt Hugo auf stdout.
    """
    errors.seek(max(0, errors.seek(0, os.SEEK_END) - MAX_LOG))
    text = errors.read() + b"\n" + output[-MAX_LOG:]
    for line in text.decode("utf-8", "replace").replace(f"{root}/", "").splitlines():
        message = "".join(c for c in line if c.isprintable()).strip()
        if message:
            logger.error("hugo: %s", message)


def encode(files: Site) -> dict[str, str]:
    if len(files) > MAX_FILES or sum(map(len, files.values())) > MAX_SITE:
        raise HarnessError("Hugo-Projekt überschreitet das Größenlimit.")
    return {p: base64.b64encode(data).decode("ascii") for p, data in files.items()}


def decode(files: dict[str, str]) -> Site:
    result = {}
    for name, value in files.items():
        path = safe_relative_path(name)
        if str(path) != name or any(part.startswith(".") for part in path.parts):
            raise HarnessError("Ungültiger Hugo-Pfad.")
        result[name] = base64.b64decode(value, validate=True)
    return result


def _invoke(root: Path, args: list[str]) -> bytes:
    with TemporaryFile(dir=root) as errors:
        try:
            result = subprocess.run(  # nosec B603  # noqa: S603 - festes Binary und feste Argumente
                [BINARY, *args],
                cwd=root / "src",
                check=True,
                timeout=TIMEOUT,
                env={
                    "HOME": str(root),
                    "PATH": "/nonexistent",
                    "TMPDIR": str(root),
                    "GOMAXPROCS": "2",
                    "HUGO_SECURITY_EXEC_ALLOW": "none",
                    "HUGO_SECURITY_HTTP_URLS": "none",
                    "HUGO_SECURITY_FUNCS_GETENV": "none",
                },
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=errors,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            _log_output(root, errors, exc.output or b"")
            raise
    if len(result.stdout) > MAX_LIST:
        raise OutputLimitError(REASONS["limit"])
    return result.stdout


def _output(directory: Path) -> Site:
    result: Site = {}
    remaining = MAX_SITE
    for path in directory.rglob("*"):
        if path.is_symlink():
            raise HarnessError(FAILED)
        if path.is_file():
            remaining -= path.stat().st_size
            if remaining < 0 or len(result) >= MAX_FILES:
                raise OutputLimitError(REASONS["limit"])
            result[path.relative_to(directory).as_posix()] = path.read_bytes()
    return result


def html_urls(files: Site) -> set[str]:
    return {url_for_html_file(p) for p in files if p.lower().endswith((".html", ".htm"))}


def _pages(listing: bytes, sources: Site, files: Site) -> dict[str, str]:
    urls = html_urls(files)
    pages = {}
    for row in csv.DictReader(StringIO(listing.decode())):
        path = row["path"]
        url = unquote(urlsplit(row["permalink"]).path)
        if (
            row["draft"] == "false"
            and path in sources
            and project_source(path, "hugo")
            and url in urls
        ):
            if url in pages:
                raise HarnessError(FAILED)
            pages[url] = path
    return pages


def compile_site(files: Site) -> tuple[Site, dict[str, str]]:
    with TemporaryDirectory() as temp:
        root = Path(temp)
        for name, data in files.items():
            if not build_input(name):
                raise HarnessError(FAILED)
            path = root / "src" / safe_relative_path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as target:
                target.write(data)
        listing = _invoke(root, ["list", "all"])
        # Ohne --quiet, sonst verschweigt Hugo auch die Fehlerursache.
        _invoke(root, ["--destination", str(root / "out")])
        output = _output(root / "out")
        return output, _pages(listing, files, output)


class Handler(socketserver.StreamRequestHandler):
    timeout = runner.TIMEOUT

    def handle(self) -> None:
        try:
            request = runner.receive(self.rfile)
            output, pages = compile_site(decode(request["files"]))
            runner.send(self.wfile, {"kind": "result", "files": encode(output), "pages": pages})
        except subprocess.TimeoutExpired as exc:
            self._fail(exc, "timeout")
        except subprocess.CalledProcessError as exc:
            self._fail(exc, "killed" if exc.returncode < 0 else "invalid")
        except OutputLimitError as exc:
            self._fail(exc, "limit")
        except (
            HarnessError,
            InvalidArchiveError,
            subprocess.SubprocessError,
            csv.Error,
            OSError,
            ValueError,
            TypeError,
            KeyError,
            RecursionError,
        ) as exc:
            self._fail(exc, "error")

    def _fail(self, exc: Exception, reason: str) -> None:
        log_failure(logger, exc, "Hugo-Build fehlgeschlagen (%s)", reason)
        runner.send(self.wfile, {"kind": "result", "failure": reason})


def build(files: Site) -> tuple[Site, dict[str, str]]:
    job = {"files": encode(files)}
    try:
        result = runner.execute(settings.HUGO_SOCKET, job, lambda _: {})
    except (OSError, HarnessError) as exc:
        raise HarnessError(UNAVAILABLE) from exc
    if failure := result.get("failure"):
        if failure == "invalid":
            raise InvalidBuildError(INVALID)
        raise HarnessError(REASONS.get(failure, FAILED))
    try:
        output = decode(result["files"])
        pages = result["pages"]
    except (OSError, HarnessError, InvalidArchiveError, ValueError, KeyError, TypeError) as exc:
        raise HarnessError(FAILED) from exc
    if not pages or not all(p in files and project_source(p, "hugo") for p in pages.values()):
        raise InvalidBuildError("Keine Hugo-Inhaltsseiten mit passender HTML-Ausgabe gefunden.")
    return output, pages


def inspect_site(workspace: Workspace, assets: Site) -> dict[str, str]:
    sources = {p: workspace.read_file(p).content.encode() for p in workspace.list_files()}
    return build(assets | sources)[1]


if __name__ == "__main__":
    configure()
    os.umask(0o077)
    address = Path("/ipc/hugo.sock")
    address.unlink(missing_ok=True)
    with runner.Server(str(address), Handler) as server:
        server.serve_forever()
