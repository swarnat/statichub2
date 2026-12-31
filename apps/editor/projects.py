"""Projektprofile sind feste Regeln. Modellantworten können sie nicht ändern."""

import json
import re
import tomllib
from pathlib import PurePosixPath

import yaml

HUGO_CONFIGS = {
    f"{prefix}{stem}.{ext}"
    for prefix in ("", "config/_default/")
    for stem in ("hugo", "config")
    for ext in ("toml", "yaml", "yml", "json")
}
HTML = {".html", ".htm"}
CONTENT = HTML | {".md", ".markdown"}
CONFIG_TYPES = {".toml", ".yaml", ".yml", ".json"}
DATA = CONFIG_TYPES | {".csv"}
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
PROTECTED = {"security", "module"}
MAX_NODES = 50_000
MAX_DEPTH = 30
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
    return kind == "hugo" and (suffix in FOLDERS.get(root, set()) or hugo_config(name))


def hugo_config(name: str) -> bool:
    """Bearbeitbare Konfiguration. Sicherheitsregeln und Module bleiben beim Admin."""
    path = PurePosixPath(name)
    return name in HUGO_CONFIGS or (
        path.parts[0] == "config"
        and path.suffix.lower() in CONFIG_TYPES
        and path.stem.lower().split(".")[0] not in PROTECTED
    )


def _protected(value: object) -> list[str]:
    """Einstellungen, die Programme, Module oder Pfade außerhalb der Website betreffen."""
    found: list[str] = []
    pending: list[tuple[tuple[str, ...], bool, object]] = [((), False, value)]
    for _ in range(MAX_NODES):
        if not pending:
            return sorted(found)
        path, locked, current = pending.pop()
        if len(path) > MAX_DEPTH:
            break
        if isinstance(current, dict) and current:
            for key, item in current.items():
                name = str(key).lower()
                protected = locked or name in PROTECTED or name.endswith("dir")
                pending.append(((*path, name), protected, item))
        elif isinstance(current, list) and current:
            pending.extend(((*path, str(n)), locked, item) for n, item in enumerate(current))
        elif locked:
            found.append(f"{path!r}={current!r}")
    raise ValueError("Zu umfangreiche Hugo-Konfiguration.")


def _parse_config(name: str, text: str) -> object:
    suffix = PurePosixPath(name).suffix.lower()
    try:
        if suffix == ".toml":
            return tomllib.loads(text)
        return json.loads(text) if suffix == ".json" else yaml.safe_load(text)
    except (yaml.YAMLError, RecursionError) as exc:
        raise ValueError("Ungültige Hugo-Konfiguration.") from exc


def check_config(name: str, old: str | None, new: str) -> None:
    before = _protected(_parse_config(name, old)) if old is not None else []
    if _protected(_parse_config(name, new)) != before:
        raise ValueError("Geschützte Hugo-Einstellung.")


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
