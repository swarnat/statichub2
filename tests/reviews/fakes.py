"""Attrappe für den Browser: erzeugt aus dem Dateiinhalt ein deterministisches Bild."""

import hashlib
import io
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path

from PIL import Image

from apps.releases.serve import resolve_revision_path
from apps.reviews.render import RenderResult


class FakeRenderer:
    def __init__(self, roots: dict[str, Path], failing: set[str] | None = None) -> None:
        self.roots = roots
        self.failing = failing or set()
        self.calls: list[tuple[str, str, str]] = []

    def render(self, revision_key: str, url: str, device: str) -> RenderResult:
        self.calls.append((revision_key, url, device))
        if url in self.failing:
            return RenderResult(error="Zeitüberschreitung")
        root = self.roots[revision_key]
        path = resolve_revision_path(root, url)
        data = path.read_bytes() if isinstance(path, Path) else b""
        css = b"".join(p.read_bytes() for p in sorted(root.resolve().rglob("*.css")))
        digest = hashlib.sha256(data + css + device.encode()).digest()
        image = Image.new("RGB", (120, 200 + digest[3] % 1), (digest[0], digest[1], digest[2]))
        out = io.BytesIO()
        image.save(out, format="PNG")
        return RenderResult(png=out.getvalue(), status=200)

    def close(self) -> None:
        return


def make_factory(
    failing: set[str] | None = None, holder: list[FakeRenderer] | None = None
) -> Callable[[dict[str, Path]], AbstractContextManager[FakeRenderer]]:
    @contextmanager
    def factory(roots: dict[str, Path]) -> Iterator[FakeRenderer]:
        renderer = FakeRenderer(roots, failing)
        if holder is not None:
            holder.append(renderer)
        yield renderer

    return factory
