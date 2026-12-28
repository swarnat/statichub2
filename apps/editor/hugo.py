"""Festes Hugo-Profil im eigenen netzlosen Container. Kein Git- oder Modellzugang."""

import base64
import csv
import os
import socketserver
import subprocess  # nosec B404 - ausschließlich festes Hugo-Binary ohne Shell
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

from django.conf import settings

from apps.releases.archive import safe_relative_path
from apps.releases.errors import InvalidArchiveError
from apps.releases.inventory import url_for_html_file

from . import runner
from .harness import HarnessError
from .projects import build_input, project_source
from .workspace import Workspace

Site = dict[str, bytes]
BINARY = "/usr/local/bin/hugo"
MAX_SITE = 90 * 1024 * 1024
MAX_FILES = 20000
MAX_LIST = 4 * 1024 * 1024
FAILED = "Hugo-Build fehlgeschlagen. Konfiguration, lokale Themes und Build-Limits prüfen."


class InvalidBuildError(HarnessError):
    """Hugo hat die Quelldateien abgelehnt."""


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
    result = subprocess.run(  # nosec B603  # noqa: S603 - festes Binary und feste Argumente
        [BINARY, *args],
        cwd=root / "src",
        check=True,
        timeout=60,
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
        stderr=subprocess.DEVNULL,
    )
    if len(result.stdout) > MAX_LIST:
        raise HarnessError(FAILED)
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
                raise HarnessError(FAILED)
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
        _invoke(root, ["--quiet", "--destination", str(root / "out")])
        output = _output(root / "out")
        return output, _pages(listing, files, output)


class Handler(socketserver.StreamRequestHandler):
    timeout = runner.TIMEOUT

    def handle(self) -> None:
        try:
            request = runner.receive(self.rfile)
            output, pages = compile_site(decode(request["files"]))
            runner.send(self.wfile, {"kind": "result", "files": encode(output), "pages": pages})
        except subprocess.CalledProcessError:
            runner.send(self.wfile, {"kind": "result", "invalid_build": True})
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
        ):
            runner.send(self.wfile, {"kind": "error"})


def build(files: Site) -> tuple[Site, dict[str, str]]:
    try:
        result = runner.execute(settings.HUGO_SOCKET, {"files": encode(files)}, lambda _: {})
    except (OSError, HarnessError) as exc:
        raise HarnessError(FAILED) from exc
    if result.get("invalid_build"):
        raise InvalidBuildError(FAILED)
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
    os.umask(0o077)
    address = Path("/ipc/hugo.sock")
    address.unlink(missing_ok=True)
    with runner.Server(str(address), Handler) as server:
        server.serve_forever()
