"""Uploadordner aus .statichub/uploads.yaml im Projektverzeichnis.

Öffentliche Ordner speichert der Hub als URL mit „/“ am Anfang. Bei Hugo gibt es zusätzlich
Ordner unter „assets/“. Diese Dateien haben keine eigene URL, erst Hugo verarbeitet sie.
"""

import re

import yaml

from .projects import PRIVATE, PUBLIC_ROOTS

CONFIG_FILE = ".statichub/uploads.yaml"
MAX_CONFIG = 16 * 1024
MAX_FOLDERS = 50
MAX_TITLE = 80
MAX_PATH = 100
DEFAULT = "/media"
STANDARD = [{"title": "Medien", "path": DEFAULT}]
RESOURCES = "assets/"
# Diese Adressen beantwortet die Plattform selbst.
RESERVED = {"api", "internal"}
SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*", re.ASCII)

Folders = list[dict[str, str]]


class FolderError(ValueError):
    """Meldung für Prüfergebnis und Docker-Log."""


def target(value: str, kind: str) -> str:
    """Pfad im Projektverzeichnis in die gespeicherte Form übersetzen."""
    path = value.strip().removesuffix("/")
    root = PUBLIC_ROOTS.get(kind, "")
    resource = kind == "hugo" and path.startswith(RESOURCES)
    if not resource and not path.startswith(root):
        allowed = f"{root} oder {RESOURCES}" if kind == "hugo" else root
        raise FolderError(f"Ordner {path[:60]!r} muss unterhalb von {allowed} liegen.")
    public = path if resource else path.removeprefix(root)
    parts = public.split("/")
    if len(path) > MAX_PATH or not all(SEGMENT.fullmatch(part) for part in parts):
        raise FolderError(
            f"Ordner {path[:60]!r} ist ungültig. Erlaubt sind Buchstaben ohne Umlaute, "
            "Ziffern, Punkt, Binde- und Unterstrich."
        )
    if kind == "hugo" and not resource and parts[0] == "assets":
        # Als URL /assets/… nicht von einer Hugo-Ressource unter assets/ zu unterscheiden.
        raise FolderError(f"Ordner {path[:60]!r} ist mit {RESOURCES} verwechselbar.")
    if (not resource and parts[0].lower() in RESERVED) or PRIVATE.search(path):
        raise FolderError(f"Ordner {path[:60]!r} ist gesperrt.")
    return public if resource else "/" + public


def parse(data: bytes, kind: str) -> Folders:
    try:
        config = yaml.safe_load(data)
    except (yaml.YAMLError, UnicodeError, RecursionError, ValueError):
        raise FolderError("Kein gültiges YAML.") from None
    items = config.get("folders") if isinstance(config, dict) else None
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_FOLDERS:
        raise FolderError(f"Unter „folders“ 1 bis {MAX_FOLDERS} Ordner angeben.")
    result: Folders = []
    for item in items:
        if not isinstance(item, dict) or item.keys() != {"title", "path"}:
            raise FolderError("Jeder Ordner braucht genau „title“ und „path“.")
        title, path = item["title"], item["path"]
        if not isinstance(title, str) or not isinstance(path, str):
            raise FolderError("„title“ und „path“ müssen Text sein.")
        if not title.strip() or len(title) > MAX_TITLE or not title.isprintable():
            raise FolderError(f"Titel mit höchstens {MAX_TITLE} Zeichen angeben.")
        result.append({"title": title.strip(), "path": target(path, kind)})
    if len({item["path"] for item in result}) != len(result):
        raise FolderError("Ein Ordner ist mehrfach angegeben.")
    return result
