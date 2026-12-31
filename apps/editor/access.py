"""Darf das hinterlegte Token Vorschläge einreichen und übernehmen? Ohne etwas zu ändern."""

import json
import logging
from http import HTTPStatus
from typing import Any

from config.errorlog import log_failure

from .git import GitError, GitReader

logger = logging.getLogger(__name__)
DEVELOPER = 30
MAINTAINER = 40
UNKNOWN = "Schreibrechte ließen sich nicht feststellen. Details stehen im Log."
OK = "Token darf Änderungen einreichen und übernehmen."
MISSING = "Dem Token fehlt: "


def check(reader: GitReader) -> tuple[bool | None, str]:
    """`None` bedeutet unbekannt. Dann entscheidet erst die Übernahme selbst."""
    try:
        missing = _github(reader) if reader.github else _gitlab(reader)
    except (GitError, ValueError, TypeError, KeyError, AttributeError) as exc:
        log_failure(logger, exc, "Prüfung der Token-Rechte")
        return None, UNKNOWN
    return (False, MISSING + ", ".join(missing)) if missing else (True, OK)


def _github(reader: GitReader) -> list[str]:
    """GitHub nennt die Rechte eines Tokens nicht.

    Mit dem Recht lehnt es diese absichtlich ungültigen Anfragen als fehlerhaft ab (422),
    ohne das Recht als verboten. Anlegen können sie nichts.
    """
    probes: tuple[tuple[str, str, dict[str, str]], ...] = (
        ("Contents: Read and write", "/git/refs", {"ref": "statichub", "sha": "0" * 40}),
        ("Pull requests: Read and write", "/pulls", {}),
    )
    return [label for label, path, body in probes if not _allowed(reader, path, body)]


def _allowed(reader: GitReader, path: str, body: dict[str, str]) -> bool:
    status, _, data = reader.exchange("POST", reader.base + path, json.dumps(body).encode())
    if status == HTTPStatus.UNPROCESSABLE_ENTITY:
        return True
    # Auch ein ausgeschöpftes Anfragelimit meldet GitHub mit 403.
    limited = b"rate limit" in data.lower()
    if status in {HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND} and not limited:
        return False
    raise GitError(f"Unerwartete Antwort bei der Rechteprüfung (HTTP {status}).")


def _gitlab(reader: GitReader) -> list[str]:
    prefix = reader.endpoint.path.rstrip("/")
    token = _get(reader, f"{prefix}/personal_access_tokens/self")
    project = _get(reader, reader.base.removesuffix("/repository"))
    branch = _get(reader, f"{reader.base}/branches/{reader.branch}")
    missing = []
    if "api" not in token["scopes"]:
        missing.append("Scope api")
    levels = [
        entry["access_level"]
        for entry in (project.get("permissions") or {}).values()
        if isinstance(entry, dict)
    ]
    if not levels:
        raise GitError("GitLab nennt keine Rolle für dieses Token.")
    level = max(levels)
    if level < DEVELOPER:
        missing.append("Rolle Developer")
    elif branch["protected"] and not branch["developers_can_merge"] and level < MAINTAINER:
        missing.append("Merge-Recht im geschützten Branch (Rolle Maintainer)")
    return missing


def _get(reader: GitReader, path: str) -> dict[str, Any]:
    status, _, data = reader.exchange("GET", path)
    if status != HTTPStatus.OK:
        raise GitError(f"Rechte nicht abrufbar (HTTP {status}).")
    result = json.loads(data)
    if not isinstance(result, dict):
        raise GitError("Ungültige Antwort bei der Rechteprüfung.")
    return result
