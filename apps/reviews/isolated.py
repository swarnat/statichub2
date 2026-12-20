"""Ein Browser je Verbindung. JSON-Zeilen und größenbegrenzte PNGs über Unix-Socket."""

import json
import socket
import socketserver
from collections.abc import Iterator
from contextlib import contextmanager
from io import BufferedIOBase
from pathlib import Path

from django.conf import settings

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
        status, error, size = json.loads(self.stream.readline(LINE))
        if not isinstance(size, int) or not 0 <= size <= MAX_IMAGE:
            raise ValueError("Ungültige Bildgröße.")
        image = self.stream.read(size)
        if len(image) != size or (not image and not error):
            raise ValueError("Unvollständige Browserantwort.")
        return RenderResult(status=status, error=error, png=image or None)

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


class Handler(socketserver.StreamRequestHandler):
    timeout = 120

    def handle(self) -> None:
        paths = json.loads(self.rfile.readline(LINE))
        base = Path("/data/releases/artifacts")
        roots = {k: Path(v).resolve(strict=True) for k, v in paths.items()}
        if any(root.parent != base for root in roots.values()):
            raise ValueError("Ungültiges Artefakt.")
        with PlaywrightRenderer(roots, sandbox=True) as renderer:
            while line := self.rfile.readline(LINE):
                key, url, device = json.loads(line)
                result = renderer.render(key, url, device)
                image = result.png or b""
                send(self.wfile, [result.status, result.error, len(image)])
                self.wfile.write(image)


if __name__ == "__main__":
    import os

    settings.configure(
        REVIEW_ALLOWED_EXTERNAL_HOSTS=[],
        REVIEW_PAGE_TIMEOUT_MS=int(os.environ.get("STATICHUB_REVIEW_PAGE_TIMEOUT_MS", "20000")),
        REVIEW_MAX_SHOT_HEIGHT=int(os.environ.get("STATICHUB_REVIEW_MAX_SHOT_HEIGHT", "16000")),
    )
    address = Path("/ipc/render.sock")
    address.unlink(missing_ok=True)
    with socketserver.UnixStreamServer(str(address), Handler) as server:
        server.serve_forever()
