"""Projektprofile sind feste Regeln. Modellantworten können sie nicht ändern."""

import re
from pathlib import PurePosixPath

HUGO_CONFIGS = {
    f"{prefix}{stem}.{ext}"
    for prefix in ("", "config/_default/")
    for stem in ("hugo", "config")
    for ext in ("toml", "yaml", "yml", "json")
}
HTML = {".html", ".htm"}
CONTENT = HTML | {".md", ".markdown"}
DATA = {".toml", ".yaml", ".yml", ".json", ".csv"}
ASSETS = {".css", ".scss", ".sass", ".js", ".ts"}
FOLDERS = {
    "content": CONTENT,
    "layouts": {*HTML, ".xml", ".gohtml"},
    "assets": ASSETS,
    "data": DATA,
    "i18n": DATA,
    "static": {".css", ".js"},
}
# Bilder und Dokumente aus der Medienverwaltung. Nie zugleich bearbeitbare Quellen.
MEDIA_TYPES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".pdf"}
# Öffentlicher Ordner im Projekt. Statische Websites liegen direkt im Projektverzeichnis.
PUBLIC_ROOTS = {"hugo": "static/", "templates": "public/"}
# Für die KI lesbare Textdateien, auch außerhalb der bearbeitbaren Quellen.
READABLE = (
    CONTENT
    | DATA
    | ASSETS
    | {
        ".py",
        ".sh",
        ".mjs",
        ".cjs",
        ".jsx",
        ".tsx",
        ".go",
        ".gohtml",
        ".xml",
        ".j2",
        ".jinja",
        ".jinja2",
        ".twig",
        ".njk",
        ".liquid",
        ".astro",
        ".vue",
        ".php",
    }
)
EXCLUDED = {"media", "node_modules", "vendor", "credentials", "ci"}
PRIVATE = re.compile(
    r"(?:^|[._/-])(?:secrets?|credentials?|tokens?|passwords?|private|env|keys?)(?:[._/-]|$)",
    re.IGNORECASE,
)


def project_source(name: str, kind: str) -> bool:
    path = PurePosixPath(name)
    if (
        PRIVATE.search(name)
        or name.lower().startswith("static/media/")
        or any(p.startswith(".") for p in path.parts)
    ):
        return False
    root = path.parts[0]
    suffix = path.suffix.lower()
    if kind == "custom":
        return (path.name == name and suffix in {*HTML, ".css", ".js"}) or (
            suffix in CONTENT | DATA | ASSETS and root in {*FOLDERS, "src", "pages", "templates"}
        )
    return kind == "hugo" and suffix in FOLDERS.get(root, set())


def media_file(name: str) -> bool:
    return PurePosixPath(name).suffix.lower() in MEDIA_TYPES


def build_input(name: str) -> bool:
    """Nur Website-Bestandteile in die isolierte Hugo-Umgebung geben."""
    root = PurePosixPath(name).parts[0]
    return not PRIVATE.search(name) and (
        root in {*FOLDERS, "config", "themes"} or name in HUGO_CONFIGS
    )


def readable(name: str) -> bool:
    path = PurePosixPath(name)
    return (
        not PRIVATE.search(name)
        and not any(p.startswith(".") or p.lower() in EXCLUDED for p in path.parts)
        and (path.suffix.lower() in READABLE or path.name in {"Makefile", "go.mod"})
    )
