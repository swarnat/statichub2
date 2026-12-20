"""Interner HTTP-Client für die LogLynx-API.

Der Client kennt nur feste Abfragen. Ziel, Pfad, Filter, Statuscodes und Limit setzt der Server:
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
# So viele Pfade holt StaticHub, um daraus Seiten und Dateien zu trennen.
TOP_PATHS_LIMIT = 500
_MAX_RESPONSE = 2 * 1024 * 1024
_UNEXPECTED = "Unerwartete Antwort von LogLynx."


# Statusfilter, die StaticHub anfragt (`status` der LogLynx-Erweiterung, siehe pages/statistik.md).
STATUS_OK = "200"
STATUS_NOT_FOUND = "404"
STATUS_SERVER_ERROR = "5xx"


class StatsUnavailableError(Exception):
    """LogLynx ist nicht erreichbar oder liefert Unbrauchbares."""


class StatusFilterUnsupportedError(Exception):
    """LogLynx ignoriert den Statusfilter (Image ohne die Erweiterung)."""


def _get(endpoint: str, host: str, hours: int, limit: int | None = None, **extra: str) -> Any:
    """Fragt einen festen Endpunkt für genau einen Host ab."""
    base = settings.LOGLYNX_URL.rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise StatsUnavailableError("Die LogLynx-Adresse ist ungültig konfiguriert.")
    params: dict[str, Any] = {"service": host, "service_type": "host", "hours": hours}
    if limit is not None:
        params["limit"] = limit
    params.update(extra)
    query = urllib.parse.urlencode(params)
    request = urllib.request.Request(f"{base}{endpoint}?{query}")  # noqa: S310 (Schema geprüft)
    try:
        with urllib.request.urlopen(request, timeout=settings.LOGLYNX_TIMEOUT) as response:  # nosec B310  # noqa: S310 (Schema oben auf http/https geprüft)
            raw = response.read(_MAX_RESPONSE + 1)
    except (OSError, ValueError) as exc:  # URLError ist eine OSError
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
        raise StatsUnavailableError(_UNEXPECTED)
    return data


def timeline(host: str, hours: int) -> list[dict[str, Any]]:
    data = _get("/stats/timeline", host, hours)
    if data is None:  # LogLynx liefert für Zeiträume ohne Zugriffe `null` statt `[]`
        return []
    if not isinstance(data, list):
        raise StatsUnavailableError(_UNEXPECTED)
    return [row for row in data if isinstance(row, dict)]


def top_paths(host: str, hours: int, limit: int = TOP_PATHS_LIMIT) -> list[dict[str, Any]]:
    """Häufigste Pfade.

    Ohne `limit` liefert LogLynx nur 10, zu wenig zum Trennen von Seiten und Dateien.
    """
    data = _get("/stats/top/paths", host, hours, limit)
    if data is None:  # siehe timeline
        return []
    if not isinstance(data, list):
        raise StatsUnavailableError(_UNEXPECTED)
    return [row for row in data if isinstance(row, dict)]


def _status_matches(code: Any, status: str) -> bool:
    if not isinstance(code, int) or isinstance(code, bool):
        return False
    if status.endswith("xx"):
        return int(status[0]) * 100 <= code < (int(status[0]) + 1) * 100
    return code == int(status)


def top_paths_by_status(host: str, hours: int, status: str, limit: int) -> list[dict[str, Any]]:
    """Häufigste Pfade mit genau diesem Status (`200`, `404`) oder dieser Klasse (`5xx`).

    Jede Zeile trägt `status_code`. Fehlt er oder passt er nicht, kennt LogLynx den
    Filter nicht und hätte alle Pfade geliefert. Dann gilt die Antwort als unbrauchbar.
    """
    data = _get("/stats/top/paths", host, hours, limit, status=status, by_status="true")
    if data is None:  # siehe timeline
        return []
    if not isinstance(data, list):
        raise StatsUnavailableError(_UNEXPECTED)
    rows = [row for row in data if isinstance(row, dict)]
    if any(not _status_matches(row.get("status_code"), status) for row in rows):
        raise StatusFilterUnsupportedError
    return rows
