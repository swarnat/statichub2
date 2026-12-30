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


_OG_URL = "og:url"


class _Collector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[tuple[str, str, str]] = []  # (tag, kind, url)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {k: (v or "") for k, v in attrs}
        if tag == "meta" and values.get("property") == _OG_URL and values.get("content"):
            self.refs.append((tag, _OG_URL, values["content"]))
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


_MAX_EXAMPLES = 3


class _Findings:
    """Sammelt die Funde einer Analyse mit festen Obergrenzen."""

    def __init__(self, own_hosts: set[str]) -> None:
        self.own_hosts = own_hosts
        self.canonical: dict[tuple[str, str], dict[str, str]] = {}
        self.own_links: list[dict[str, str]] = []
        self.external: dict[str, dict[str, object]] = {}

    def add(self, page: str, tag: str, kind: str, url: str) -> None:
        host = _host_of(url)
        if host is None:
            return
        if kind in {"canonical", _OG_URL}:
            if len(self.canonical) < _MAX_FINDINGS:
                self.canonical[page, url] = {"page": page, "url": url}
        elif host in self.own_hosts:
            if len(self.own_links) < _MAX_FINDINGS:
                self.own_links.append({"page": page, "tag": tag, "url": url})
        else:
            self._add_external(host, {"page": page, "tag": tag, "url": url})

    def _add_external(self, host: str, example: dict[str, str]) -> None:
        entry = self.external.setdefault(host, {"host": host, "count": 0, "examples": []})
        entry["count"] = int(entry["count"]) + 1  # type: ignore[call-overload]
        examples = entry["examples"]
        if isinstance(examples, list) and len(examples) < _MAX_EXAMPLES:
            examples.append(example)

    def result(self) -> dict[str, object]:
        return {
            "canonical": list(self.canonical.values()),
            "production_links": self.own_links,
            "external": sorted(self.external.values(), key=lambda e: str(e["host"]))[:50],
        }


def analyze_site(root: Path, own_hosts: set[str]) -> dict[str, object]:
    """Findet Canonical-URLs, absolute Links auf die eigene Domain und externe Abhängigkeiten."""
    findings = _Findings(own_hosts)
    for page, path in html_files(root):
        if path.stat().st_size > _MAX_HTML_BYTES:
            continue
        collector = _Collector()
        collector.feed(path.read_text(encoding="utf-8", errors="replace"))
        for tag, kind, url in collector.refs:
            findings.add(page, tag, kind, url)
    return findings.result()
