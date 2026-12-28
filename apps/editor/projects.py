"""Projektprofile sind feste Regeln. Modellantworten können sie nicht ändern."""

import re
from pathlib import PurePosixPath

HUGO_CONFIGS = {
    f"{prefix}{stem}.{ext}"
    for prefix in ("", "config/_default/")
    for stem in ("hugo", "config")
    for ext in ("toml", "yaml", "yml", "json")
}
CONTENT = {".md", ".markdown", ".html", ".htm"}
DATA = {".toml", ".yaml", ".yml", ".json", ".csv"}
ASSETS = {".css", ".scss", ".sass", ".js", ".ts"}
FOLDERS = {
    "content": CONTENT,
    "layouts": {".html", ".htm", ".xml", ".gohtml"},
    "assets": ASSETS,
    "data": DATA,
    "i18n": DATA,
    "static": {".css", ".js"},
}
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
        return (path.name == name and suffix in {".html", ".htm", ".css", ".js"}) or (
            suffix in CONTENT | DATA | ASSETS and root in {*FOLDERS, "src", "pages", "templates"}
        )
    return kind == "hugo" and suffix in FOLDERS.get(root, set())


def build_input(name: str) -> bool:
    """Nur Website-Bestandteile in die isolierte Hugo-Umgebung geben."""
    root = PurePosixPath(name).parts[0]
    return not PRIVATE.search(name) and (
        root in {*FOLDERS, "config", "themes"} or name in HUGO_CONFIGS
    )
