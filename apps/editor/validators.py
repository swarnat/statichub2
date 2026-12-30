"""Freigegebene Editorziele und relative Git-Pfade."""

import re
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError

GIT_ENDPOINTS = {
    "github": "https://api.github.com",
    "gitlab": "https://gitlab.com/api/v4",
}


def validate_git_endpoint(provider: str, value: str) -> None:
    if value.removesuffix("/") == GIT_ENDPOINTS.get(provider):
        return
    if value.removesuffix("/") in GIT_ENDPOINTS.values():
        raise ValidationError("Die Git-API passt nicht zum gewählten Anbieter.")
    validate_endpoint(value)
    if urlsplit(value).scheme != "https":
        raise ValidationError("Der Git-Server benötigt HTTPS.")


def validate_endpoint(value: str) -> None:
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise ValidationError("Ungültiges API-Ziel.") from exc
    if (
        parts.scheme not in {"https", "http"}
        or not host
        or parts.username is not None
        or parts.fragment
        or parts.query
        or "\\" in value
        or port == 0
        or value not in settings.EDITOR_ENDPOINTS
    ):
        raise ValidationError(
            "Die genaue Basisadresse muss in STATICHUB_EDITOR_ENDPOINTS freigegeben sein."
        )


def raw_url(value: str) -> str:
    """Dateiansicht von GitHub oder GitLab in die direkte Adresse der Datei umwandeln."""
    parts = urlsplit(value)
    if parts.hostname == "github.com":
        match = re.fullmatch(r"/([^/]+/[^/]+)/(?:blob|raw)/(.+)", parts.path)
        if match:
            return f"https://raw.githubusercontent.com/{match[1]}/{match[2]}"
    if "/-/blob/" in parts.path:
        return parts._replace(
            path=parts.path.replace("/-/blob/", "/-/raw/", 1), query="", fragment=""
        ).geturl()
    return value


def validate_skill_url(value: str) -> None:
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise ValidationError("Ungültige Adresse.") from exc
    if parts.scheme != "https" or parts.username is not None or port not in {None, 443}:
        raise ValidationError("Erwartet wird eine HTTPS-Adresse ohne Zugangsdaten und Port.")


def validate_directory(value: str) -> None:
    for part in value.split("/"):
        if not re.fullmatch(r"\w[\w.-]*", part, re.ASCII) or ".." in part or part.endswith("."):
            raise ValidationError(
                "Erwartet wird ein relativer Pfad ohne abschließenden Schrägstrich."
            )


def validate_project(value: str) -> None:
    validate_directory(value)
    if "/" not in value or value.endswith(".git"):
        raise ValidationError("Projekt mit Eigentümer und ohne .git angeben.")


def validate_branch(value: str) -> None:
    validate_directory(value)
    if any(part.endswith(".lock") for part in value.split("/")) or value == "HEAD":
        raise ValidationError("Ungültiger Zielbranch.")
