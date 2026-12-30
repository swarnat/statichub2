"""Ein Browser je Verbindung. JSON-Zeilen und größenbegrenzte PNGs über Unix-Socket."""

import json
import socket
import socketserver
from collections.abc import Iterator
from contextlib import contextmanager
from io import BufferedIOBase
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings

from apps.releases.archive import safe_relative_path

from .render import PlaywrightRenderer, Renderer, RenderResult

LINE = 16384
MAX_IMAGE = 96 * 1024 * 1024


def send(stream: BufferedIOBase, data: object) -> None:
    stream.write(json.dumps(data).encode() + b"\n")
    stream.flush()


class Remote:
    def __init__(self, stream: BufferedIOBase) -> None:
        self.stream = stream

    def render(self, revision_key: str, url: str, device: str) -> RenderResult:
        send(self.stream, [revision_key, url, device])
        status, error, size, *issues = json.loads(self.stream.readline(LINE))
        if not isinstance(size, int) or not 0 <= size <= MAX_IMAGE:
            raise ValueError("Ungültige Bildgröße.")
        image = self.stream.read(size)
        if len(image) != size or (not image and not error):
            raise ValueError("Unvollständige Browserantwort.")
        return RenderResult(status=status, error=error, png=image or None, issues=issues)

    def close(self) -> None:
        self.stream.close()


@contextmanager
def remote_renderer(roots: dict[str, Path]) -> Iterator[Renderer]:
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(120)
        client.connect(settings.RENDER_SOCKET)
        with client.makefile("rwb") as stream:
            send(stream, {key: str(path) for key, path in roots.items()})
            yield Remote(stream)


MAX_SITE = 180 * 1024 * 1024
KEY_LENGTH = 32
VERSIONS = 2
MAX_FILES = 21000


@contextmanager
def editor_renderer(sites: dict[str, dict[str, bytes]]) -> Iterator[Renderer]:
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(120)
        client.connect(settings.RENDER_SOCKET)
        with client.makefile("rwb") as stream:
            send(stream, ["editor", list(sites)])
            for key, files in sites.items():
                for path, data in files.items():
                    send(stream, [key, path, len(data)])
                    stream.write(data)
            send(stream, None)
            yield Remote(stream)


def receive_sites(stream: BufferedIOBase, base: Path, keys: list[str]) -> dict[str, Path]:
    if (
        len(keys) != VERSIONS
        or len(set(keys)) != VERSIONS
        or any(len(key) != KEY_LENGTH or not key.isascii() or not key.isalnum() for key in keys)
    ):
        raise ValueError("Ungültige Vergleichskennung.")
    roots = {key: base / key for key in keys}
    remaining = MAX_SITE * 2
    for _ in range(MAX_FILES * 2 + 1):
        header = json.loads(stream.readline(LINE))
        if header is None:
            return roots
        key, name, size = header
        path = safe_relative_path(name)
        if str(path) != name or not isinstance(size, int) or not 0 <= size <= remaining:
            raise ValueError("Ungültige Vergleichsdatei.")
        remaining -= size
        target = roots[key] / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as file:
            data = stream.read(size)
            if len(data) != size:
                raise ValueError("Unvollständige Vergleichsdatei.")
            file.write(data)
    raise ValueError("Zu viele Vergleichsdateien.")


class Handler(socketserver.StreamRequestHandler):
    timeout = 120

    def handle(self) -> None:
        paths = json.loads(self.rfile.readline(LINE))
        if isinstance(paths, list) and paths[0] == "editor":
            with TemporaryDirectory() as directory:
                self._render(receive_sites(self.rfile, Path(directory), paths[1]), editor=True)
            return
        base = Path("/data/releases/artifacts")
        roots = {k: Path(v).resolve(strict=True) for k, v in paths.items()}
        if any(root.parent != base for root in roots.values()):
            raise ValueError("Ungültiges Artefakt.")
        self._render(roots, editor=False)

    def _render(self, roots: dict[str, Path], *, editor: bool) -> None:
        with PlaywrightRenderer(roots, sandbox=True) as renderer:
            while line := self.rfile.readline(LINE):
                key, url, device = json.loads(line)
                result = renderer.render(key, url, device)
                image = result.png or b""
                issues = result.issues if editor else []
                send(self.wfile, [result.status, result.error, len(image), *issues])
                self.wfile.write(image)


if __name__ == "__main__":
    import os

    from config.errorlog import configure

    configure()
    settings.configure(
        REVIEW_ALLOWED_EXTERNAL_HOSTS=[],
        REVIEW_PAGE_TIMEOUT_MS=int(os.environ.get("STATICHUB_REVIEW_PAGE_TIMEOUT_MS", "20000")),
        REVIEW_MAX_SHOT_HEIGHT=int(os.environ.get("STATICHUB_REVIEW_MAX_SHOT_HEIGHT", "16000")),
    )
    address = Path("/ipc/render.sock")
    address.unlink(missing_ok=True)
    with socketserver.UnixStreamServer(str(address), Handler) as server:
        server.serve_forever()
