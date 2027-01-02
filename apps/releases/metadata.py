"""StaticHub-Projektdateien. Alte Archivpfade bleiben lesbar."""

import re
from collections.abc import Collection
from pathlib import Path

from .errors import InvalidArchiveError

DIRECTORY = ".statichub"
TEMPLATES = (".statichub/templates.json", "statichub.templates.json")
HUGO = (".statichub/hugo.json", "statichub.hugo.json")
MANIFESTS = frozenset((*TEMPLATES, *HUGO))
OFFLINE_DATA = re.compile(r"\.statichub/(sources|preview)/[A-Za-z0-9_-]+\.json")


def manifest(files: Collection[str]) -> str:
    found = MANIFESTS.intersection(files)
    if len(found) > 1:
        raise InvalidArchiveError("Mehrere StaticHub-Manifeste schließen sich aus.")
    return next(iter(found), "")


def locate(root: Path, names: tuple[str, str]) -> str:
    return names[0] if (root / names[0]).is_file() else names[1]


def private(path: str) -> bool:
    return path.split("/", 1)[0] == DIRECTORY
