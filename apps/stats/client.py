"""Interner HTTP-Client für die LogLynx-API.

Der Client kennt nur drei feste Abfragen. Ziel, Pfad und Filter setzt der Server:
Der Hostname kommt aus dem geprüften Domain-Objekt, der Zeitraum aus einer festen
Auswahl. Browser-Eingaben erreichen diese Datei nicht.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from django.conf import settings

# Zeiträume, die der Benutzer wählen darf (Schlüssel -> Stunden).
PERIODS: dict[str, int] = {"24h": 24, "7d": 168, "30d": 720}
DEFAULT_PERIOD = "7d"
_MAX_RESPONSE = 2 * 1024 * 1024


class StatsUnavailableError(Exception):
    """LogLynx ist nicht erreichbar oder liefert Unbrauchbares."""


def _get(endpoint: str, host: str, hours: int) -> Any:
    """Fragt einen festen Endpunkt für genau einen Host ab."""
    base = settings.LOGLYNX_URL.rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise StatsUnavailableError("Die LogLynx-Adresse ist ungültig konfiguriert.")
    query = urllib.parse.urlencode({"service": host, "service_type": "host", "hours": hours})
    request = urllib.request.Request(f"{base}{endpoint}?{query}")  # noqa: S310 (Schema geprüft)
    try:
        with urllib.request.urlopen(request, timeout=settings.LOGLYNX_TIMEOUT) as response:  # nosec B310  # noqa: S310 (Schema oben auf http/https geprüft)
            raw = response.read(_MAX_RESPONSE + 1)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise StatsUnavailableError(f"LogLynx nicht erreichbar ({type(exc).__name__}).") from exc
    if len(raw) > _MAX_RESPONSE:
        raise StatsUnavailableError("Die Antwort von LogLynx ist zu groß.")
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise StatsUnavailableError("LogLynx lieferte kein gültiges JSON.") from exc


def summary(host: str, hours: int) -> dict[str, Any]:
    data = _get("/stats/summary", host, hours)
    if not isinstance(data, dict):
        raise StatsUnavailableError("Unerwartete Antwort von LogLynx.")
    return data


def timeline(host: str, hours: int) -> list[dict[str, Any]]:
    data = _get("/stats/timeline", host, hours)
    if data is None:  # LogLynx liefert für Zeiträume ohne Zugriffe `null` statt `[]`
        return []
    if not isinstance(data, list):
        raise StatsUnavailableError("Unerwartete Antwort von LogLynx.")
    return [row for row in data if isinstance(row, dict)]


def top_paths(host: str, hours: int) -> list[dict[str, Any]]:
    data = _get("/stats/top/paths", host, hours)
    if data is None:  # siehe timeline
        return []
    if not isinstance(data, list):
        raise StatsUnavailableError("Unerwartete Antwort von LogLynx.")
    return [row for row in data if isinstance(row, dict)]
