"""Interner HTTP-Client für die LogLynx-API.

Der Client kennt nur feste Abfragen. Ziel, Pfad, Filter, Statuscodes und Limit setzt der Server:
Der Hostname kommt aus dem geprüften Domain-Objekt, der Zeitraum aus einer festen
Auswahl oder als geprüftes Datum.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from django.conf import settings

# Zeiträume, die der Benutzer wählen darf (Schlüssel -> Stunden).
PERIODS: dict[str, int] = {"24h": 24, "7d": 168, "30d": 720}
DEFAULT_PERIOD = "7d"
# So viele Pfade holt StaticHub, um daraus Seiten und Dateien zu trennen.
TOP_PATHS_LIMIT = 500
COUNTRY_LIMIT = 300
# Ein freier Zeitraum kostet LogLynx rund ein Dutzend Abfragen je Abschnitt.
_RANGE_TIMEOUT = 30.0
# So viele Tage liefert LogLynx je Abschnitt noch tageweise, darüber nur monatsweise.
CHUNK_DAYS = 30
# LogLynx verlangt zwei bis vier Abschnitte. Der erste ist immer der ganze Zeitraum.
_MAX_CHUNKS = 3
DAILY_LIMIT = CHUNK_DAYS * _MAX_CHUNKS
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


def _call(
    endpoint: str, host: str, params: dict[str, Any], body: dict[str, Any] | None = None
) -> Any:
    """Fragt einen festen Endpunkt für genau einen Host ab, mit `body` als POST."""
    base = settings.LOGLYNX_URL.rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise StatsUnavailableError("Die LogLynx-Adresse ist ungültig konfiguriert.")
    query = urllib.parse.urlencode({"service": host, "service_type": "host", **params})
    request = urllib.request.Request(  # noqa: S310 (Schema geprüft)
        f"{base}{endpoint}?{query}",
        data=None if body is None else json.dumps(body).encode(),
        headers={} if body is None else {"Content-Type": "application/json"},
    )
    timeout = settings.LOGLYNX_TIMEOUT
    if body is not None:
        timeout = max(timeout, _RANGE_TIMEOUT)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310  # noqa: S310 (Schema oben auf http/https geprüft)
            raw = response.read(_MAX_RESPONSE + 1)
    except (OSError, ValueError) as exc:  # URLError ist eine OSError
        raise StatsUnavailableError(f"LogLynx nicht erreichbar ({type(exc).__name__}).") from exc
    if len(raw) > _MAX_RESPONSE:
        raise StatsUnavailableError("Die Antwort von LogLynx ist zu groß.")
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise StatsUnavailableError("LogLynx lieferte kein gültiges JSON.") from exc


def _get(endpoint: str, host: str, hours: int, limit: int | None = None, **extra: str) -> Any:
    params: dict[str, Any] = {"hours": hours}
    if limit is not None:
        params["limit"] = limit
    return _call(endpoint, host, {**params, **extra})


def _rows(data: Any) -> list[dict[str, Any]]:
    if data is None:  # LogLynx liefert für Zeiträume ohne Zugriffe `null` statt `[]`
        return []
    if not isinstance(data, list):
        raise StatsUnavailableError(_UNEXPECTED)
    return [row for row in data if isinstance(row, dict)]


def summary(host: str, hours: int) -> dict[str, Any]:
    data = _get("/stats/summary", host, hours)
    if not isinstance(data, dict):
        raise StatsUnavailableError(_UNEXPECTED)
    return data


def timeline(host: str, hours: int) -> list[dict[str, Any]]:
    return _rows(_get("/stats/timeline", host, hours))


def top_countries(host: str, hours: int) -> list[dict[str, Any]]:
    return _rows(_get("/stats/top/countries", host, hours, COUNTRY_LIMIT))


def top_paths(host: str, hours: int, limit: int = TOP_PATHS_LIMIT) -> list[dict[str, Any]]:
    """Häufigste Pfade.

    Ohne `limit` liefert LogLynx nur 10, zu wenig zum Trennen von Seiten und Dateien.
    """
    return _rows(_get("/stats/top/paths", host, hours, limit))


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
    rows = _rows(_get("/stats/top/paths", host, hours, limit, status=status, by_status="true"))
    if any(not _status_matches(row.get("status_code"), status) for row in rows):
        raise StatusFilterUnsupportedError
    return rows


def _section(start: date, end: date) -> dict[str, str]:
    """Abschnitt mit beiden Tagen vollständig, in UTC. LogLynx schließt das Ende ein."""
    first = datetime.combine(start, time(), UTC)
    last = datetime.combine(end + timedelta(days=1), time(), UTC) - timedelta(milliseconds=1)
    return {"label": "x", "start": first.isoformat(), "end": last.isoformat()}


def _chunks(start: date, end: date) -> list[dict[str, str]]:
    """Abschnitte für den tageweisen Verlauf. Ab `DAILY_LIMIT` genügt der monatsweise."""
    days = (end - start).days + 1
    if days <= CHUNK_DAYS or days > DAILY_LIMIT:
        # Der zweite Abschnitt ist nur Pflicht, ein einzelner Tag belastet LogLynx kaum.
        return [_section(start, start)]
    step = timedelta(days=CHUNK_DAYS)
    starts = [start + step * i for i in range(-(-days // CHUNK_DAYS))]
    return [_section(s, min(s + step - timedelta(days=1), end)) for s in starts]


@dataclass(frozen=True)
class RangeData:
    summary: dict[str, Any]
    timeline: list[dict[str, Any]]
    countries: list[dict[str, Any]]
    paths: list[dict[str, Any]]


def date_range(host: str, start: date, end: date) -> RangeData:
    """Alle Zahlen für einen freien Zeitraum, beide Tage eingeschlossen.

    Die übrigen Endpunkte kennen nur Stunden bis jetzt. Den Statusfilter für Pfade gibt es
    hier nicht, und LogLynx liefert höchstens 50 Pfade und Länder.
    """
    chunks = _chunks(start, end)
    body = {"top_limit": 50, "periods": [_section(start, end), *chunks]}
    data = _call("/stats/compare", host, {}, body)
    periods = _rows(data.get("periods")) if isinstance(data, dict) else []
    if len(periods) != len(chunks) + 1 or not isinstance(periods[0].get("summary"), dict):
        raise StatsUnavailableError(_UNEXPECTED)
    whole = periods[0]
    # Erst mehrere Abschnitte ergeben zusammen den Zeitraum.
    sources = periods[1:] if len(chunks) > 1 else [whole]
    return RangeData(
        whole["summary"],
        [row for period in sources for row in _rows(period.get("timeline"))],
        _rows(whole.get("top_countries")),
        _rows(whole.get("top_paths")),
    )
