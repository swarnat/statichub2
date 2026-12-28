"""Struktur- und Pixelvergleich (ohne Datenbank und Browser)."""

import difflib
import io
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageChops

_SKIP_TAGS = {"script", "style", "noscript", "template", "head"}
_META_REFRESH = re.compile(r"^\s*(\d+)\s*;\s*url\s*=\s*['\"]?([^'\"]+)", re.IGNORECASE)
_MAX_TEXT_LINES = 400
_MAX_DIFF_LINES = 60
_MAX_LIST = 50


@dataclass
class PageStructure:
    title: str = ""
    text: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    forms: list[str] = field(default_factory=list)
    redirect_to: str = ""
    base_href: str | None = None


class _StructureParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.result = PageStructure()
        self._skip = 0
        self._in_title = False
        self._buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {k: (v or "") for k, v in attrs}
        if tag == "base" and "href" in values and self.result.base_href is None:
            self.result.base_href = values["href"].strip()
        if tag == "title":
            self._in_title = True
        elif tag in _SKIP_TAGS and tag != "head":
            self._skip += 1
        elif tag == "a" and values.get("href"):
            self.result.links.append(values["href"].strip())
        elif tag == "form":
            method = (values.get("method") or "get").lower()
            self.result.forms.append(f"{method.upper()} {values.get('action', '').strip()}")
        elif tag == "meta" and values.get("http-equiv", "").lower() == "refresh":
            self._refresh(values.get("content", ""))
        if tag in {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section"}:
            self._flush()

    def _refresh(self, content: str) -> None:
        match = _META_REFRESH.match(content)
        if match and int(match.group(1)) == 0:
            self.result.redirect_to = match.group(2).strip()

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag in _SKIP_TAGS and tag != "head" and self._skip:
            self._skip -= 1
        self._flush() if tag in {"p", "div", "li", "tr", "h1", "h2", "h3", "section"} else None

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.result.title += data
        elif not self._skip:
            self._buffer.append(data)

    def _flush(self) -> None:
        text = " ".join("".join(self._buffer).split())
        self._buffer = []
        if text and len(self.result.text) < _MAX_TEXT_LINES:
            self.result.text.append(text)

    def close(self) -> None:
        super().close()
        self._flush()
        self.result.title = " ".join(self.result.title.split())


def parse_structure(html: str) -> PageStructure:
    parser = _StructureParser()
    parser.feed(html)
    parser.close()
    return parser.result


def read_structure(path: Path) -> PageStructure:
    return parse_structure(path.read_text(encoding="utf-8", errors="replace"))


def _norm_link(link: str) -> str:
    parts = urlsplit(link)
    return link if parts.scheme or parts.netloc else parts.geturl()


def diff_structure(old: PageStructure | None, new: PageStructure | None) -> dict[str, object]:
    """Vergleicht zwei Seiten. Leeres Ergebnis bedeutet: strukturell gleich."""
    if old is None or new is None:
        return {}
    result: dict[str, object] = {}
    if old.title != new.title:
        result["title"] = {"old": old.title, "new": new.title}
    if old.text != new.text:
        lines = list(difflib.unified_diff(old.text, new.text, lineterm="", n=0))
        changes = [ln for ln in lines if ln[:1] in {"+", "-"} and ln[:3] not in {"+++", "---"}]
        result["text"] = changes[:_MAX_DIFF_LINES]
    for key, before, after in (("links", old.links, new.links), ("forms", old.forms, new.forms)):
        b, a = {_norm_link(x) for x in before}, {_norm_link(x) for x in after}
        added, removed = sorted(a - b)[:_MAX_LIST], sorted(b - a)[:_MAX_LIST]
        if added or removed:
            result[key] = {"added": added, "removed": removed}
    if old.redirect_to != new.redirect_to:
        result["redirect"] = {"old": old.redirect_to, "new": new.redirect_to}
    return result


@dataclass(frozen=True)
class PixelDiff:
    pixels: int
    ratio: float
    image: bytes


def compare_images(baseline_png: bytes, draft_png: bytes, tolerance: int) -> PixelDiff:
    """Pixelvergleich auf der Vereinigung beider Bildgrößen (andere Höhe zählt als Änderung)."""
    a = Image.open(io.BytesIO(baseline_png)).convert("RGB")
    b = Image.open(io.BytesIO(draft_png)).convert("RGB")
    width, height = max(a.width, b.width), max(a.height, b.height)
    canvas_a = Image.new("RGB", (width, height), (255, 0, 255))
    canvas_b = Image.new("RGB", (width, height), (255, 0, 255))
    canvas_a.paste(a, (0, 0))
    canvas_b.paste(b, (0, 0))
    delta = ImageChops.difference(canvas_a, canvas_b).convert("L")
    mask = delta.point(lambda v: 255 if v > tolerance else 0)
    pixels = mask.histogram()[255]
    ratio = pixels / float(width * height) if width * height else 0.0
    faded = Image.blend(canvas_b, Image.new("RGB", (width, height), (255, 255, 255)), 0.65)
    red = Image.new("RGB", (width, height), (220, 20, 60))
    faded.paste(red, mask=mask)
    out = io.BytesIO()
    faded.save(out, format="PNG")
    return PixelDiff(pixels, ratio, out.getvalue())
