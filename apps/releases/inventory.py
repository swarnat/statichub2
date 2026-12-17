"""URL-Inventar und Analyse der HTML-Dateien einer Revision."""

import posixpath
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

_MAX_FINDINGS = 200
_MAX_HTML_BYTES = 5 * 1024 * 1024
_URL_ATTRS = {
    "a": "href",
    "link": "href",
    "script": "src",
    "img": "src",
    "source": "src",
    "iframe": "src",
    "form": "action",
    "video": "src",
    "audio": "src",
}


def url_for_html_file(relative: str) -> str:
    """Bildet einen Dateipfad auf die URL ab: `kontakt/index.html` wird zu `/kontakt/`."""
    path = posixpath.normpath(relative)
    if path == "index.html":
        return "/"
    if path.endswith("/index.html"):
        return "/" + path.removesuffix("index.html")
    return "/" + path


def html_files(root: Path) -> Iterator[tuple[str, Path]]:
    """Alle HTML-Dateien als (URL, Pfad), stabil sortiert."""
    found = sorted(
        (str(p.relative_to(root)), p)
        for p in root.rglob("*")
        if p.is_file() and p.suffix.lower() in {".html", ".htm"}
    )
    for relative, path in found:
        yield url_for_html_file(relative), path


class _Collector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[tuple[str, str, str]] = []  # (tag, kind, url)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {k: (v or "") for k, v in attrs}
        if tag == "meta" and values.get("property") == "og:url" and values.get("content"):
            self.refs.append((tag, "og:url", values["content"]))
            return
        attr = _URL_ATTRS.get(tag)
        if attr and values.get(attr):
            kind = values.get("rel", "").lower() if tag == "link" else ""
            self.refs.append((tag, kind, values[attr]))


def _host_of(url: str) -> str | None:
    """Host einer absoluten URL, sonst `None` (relative und Root-relative URLs)."""
    parts = urlsplit(url.strip())
    if parts.scheme in {"http", "https"} or url.strip().startswith("//"):
        return (parts.hostname or "").lower()
    return None


def analyze_site(root: Path, own_hosts: set[str]) -> dict[str, object]:
    """Findet Canonical-URLs, absolute Links auf die eigene Domain und externe Abhängigkeiten."""
    canonical: list[dict[str, str]] = []
    own_links: list[dict[str, str]] = []
    external: dict[str, dict[str, object]] = {}
    for page, path in html_files(root):
        if path.stat().st_size > _MAX_HTML_BYTES:
            continue
        collector = _Collector()
        collector.feed(path.read_text(encoding="utf-8", errors="replace"))
        for tag, kind, url in collector.refs:
            host = _host_of(url)
            if host is None:
                continue
            if kind in {"canonical", "og:url"} and len(canonical) < _MAX_FINDINGS:
                canonical.append({"page": page, "url": url})
            elif host in own_hosts:
                if len(own_links) < _MAX_FINDINGS:
                    own_links.append({"page": page, "tag": tag, "url": url})
            else:
                entry = external.setdefault(host, {"host": host, "count": 0, "examples": []})
                entry["count"] = int(entry["count"]) + 1  # type: ignore[call-overload]
                examples = entry["examples"]
                if isinstance(examples, list) and len(examples) < 3:  # noqa: PLR2004
                    examples.append({"page": page, "tag": tag, "url": url})
    return {
        "canonical": canonical,
        "production_links": own_links,
        "external": sorted(external.values(), key=lambda e: str(e["host"]))[:50],
    }
