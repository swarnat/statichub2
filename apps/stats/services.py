"""Statistik pro Domain: Rechteprüfung zuerst, dann Cache, dann LogLynx."""

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.exceptions import PermissionDenied

from apps.domains.models import Domain
from apps.domains.permissions import DomainPermission, has_domain_permission
from config.errorlog import log_failure

from . import client
from .chart import Chart, build_chart
from .countries import COUNTRIES

logger = logging.getLogger(__name__)

_MAX_PATHS = 10
_MAX_BUCKETS = 31
_HOURLY_LIMIT = 48
# So lange bewahrt LogLynx die Zugriffe auf (`DB_RETENTION_DAYS` in den Compose-Dateien).
MAX_RANGE_DAYS = 365
_UNITS = {"hour": "Stunde", "day": "Tag", "month": "Monat"}


@dataclass(frozen=True)
class DateRange:
    """Freier Zeitraum in UTC, beide Tage eingeschlossen."""

    start: date
    end: date

    @property
    def key(self) -> str:
        return f"{self.start.isoformat()}_{self.end.isoformat()}"

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def unit(self) -> str:
        if self.days == 1:
            return "hour"
        return "day" if self.days <= client.DAILY_LIMIT else "month"


@dataclass
class StatsResult:
    status: str  # ok | disabled | unavailable
    period: str
    summary: dict[str, Any] = field(default_factory=dict)
    timeline: list[dict[str, Any]] = field(default_factory=list)
    top_pages: list[dict[str, Any]] = field(default_factory=list)
    top_files: list[dict[str, Any]] = field(default_factory=list)
    not_found: list[dict[str, Any]] = field(default_factory=list)
    server_errors: list[dict[str, Any]] = field(default_factory=list)
    status_filter: bool = True
    peak_requests: int = 0
    chart: Chart | None = None
    unit: str = ""
    # Freie Zeiträume liefert LogLynx ohne Statusfilter.
    custom: bool = False
    countries: list[dict[str, Any]] = field(default_factory=list)


def today() -> date:
    return _now().astimezone(UTC).date()


def normalize_period(period: str) -> str:
    return period if period in client.PERIODS else client.DEFAULT_PERIOD


def _num(value: Any, default: float = 0) -> float:
    return (
        float(value) if isinstance(value, int | float) and not isinstance(value, bool) else default
    )


def _clean_summary(raw: dict[str, Any]) -> dict[str, Any]:
    keys = ("total_requests", "unique_visitors", "total_bandwidth", "avg_response_time")
    cleaned: dict[str, Any] = {key: _num(raw.get(key)) for key in keys}
    cleaned["success_rate"] = _num(raw.get("success_rate"))
    cleaned["failed_requests"] = _num(raw.get("failed_requests"))
    return cleaned


def _now() -> datetime:
    return datetime.now(UTC)


def _bucket(rows: list[dict[str, Any]], hours: int) -> list[dict[str, Any]]:
    """Ordnet die Zeitreihe in lückenlose Zeitfenster (UTC): stündlich bis 48 h, sonst täglich.

    LogLynx liefert Zeitfenster ohne Zugriffe nicht mit. Für das Diagramm werden sie
    mit 0 ergänzt, sonst rückten die Säulen zusammen und verfälschten den Verlauf.
    """
    daily = hours > _HOURLY_LIMIT
    end = _now().astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(hours=hours)
    if daily:
        end = end.replace(hour=0)
        start = start.replace(hour=0)
    step = timedelta(days=1) if daily else timedelta(hours=1)
    moments = [start + step * i for i in range((end - start) // step + 1)]
    limit = _MAX_BUCKETS if daily else _HOURLY_LIMIT
    return _fill(rows, moments, "day" if daily else "hour")[-limit:]


def _floor(moment: datetime, unit: str) -> datetime:
    moment = moment.replace(minute=0, second=0, microsecond=0)
    if unit == "hour":
        return moment
    return moment.replace(hour=0) if unit == "day" else moment.replace(hour=0, day=1)


_FORMATS = {
    "hour": ("%d.%m. %H:00", "%H:00"),
    "day": ("%d.%m.", "%d.%m."),
    "month": ("%m.%Y", "%m.%Y"),
}


def _fill(rows: list[dict[str, Any]], moments: list[datetime], unit: str) -> list[dict[str, Any]]:
    """Zählt die Zeilen in die Zeitfenster, Fenster ohne Zugriffe bleiben bei 0."""
    buckets = dict.fromkeys(moments, 0)
    for row in rows:
        text = str(row.get("hour", ""))
        try:
            # Monatsweise liefert LogLynx nur Jahr und Monat.
            moment = datetime.fromisoformat(f"{text}-01" if unit == "month" else text)
        except ValueError:
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        moment = _floor(moment.astimezone(UTC), unit)
        if moment in buckets:
            buckets[moment] += int(_num(row.get("requests")))
    label, tick = _FORMATS[unit]
    return [
        {"label": m.strftime(label), "tick": m.strftime(tick), "requests": count}
        for m, count in buckets.items()
    ]


def _range_timeline(rows: list[dict[str, Any]], period: DateRange) -> list[dict[str, Any]]:
    start = datetime(period.start.year, period.start.month, period.start.day, tzinfo=UTC)
    step = timedelta(hours=1) if period.unit == "hour" else timedelta(days=1)
    count = 24 if period.unit == "hour" else min(period.days, MAX_RANGE_DAYS)
    moments = [_floor(start + step * i, period.unit) for i in range(count)]
    return _fill(rows, moments, period.unit)


def _clean_countries(rows: list[dict[str, Any]], total: float) -> list[dict[str, Any]]:
    """Anfragen und Besucher je Land. Ohne ein einziges erkanntes Land bleibt die Liste leer."""
    result: list[dict[str, Any]] = []
    for row in rows:
        name = COUNTRIES.get(str(row.get("country", "")))
        if name:
            hits = int(_num(row.get("hits")))
            visitors = int(_num(row.get("unique_visitors")))
            result.append({"name": name, "hits": hits, "visitors": visitors})
    rest = int(total) - sum(row["hits"] for row in result)
    if result and rest > 0:
        result.append({"name": "Nicht zugeordnet", "hits": rest, "visitors": None})
    for row in result:
        row["share"] = row["hits"] / total * 100 if total else 0
    return result


def is_page(path: str) -> bool:
    """Seite: Verzeichnis (`/`), HTML-Datei oder Pfad ohne Endung. Sonst eine Datei."""
    last = path.split("?", 1)[0].split("#", 1)[0].rsplit("/", 1)[-1].lower()
    return last == "" or "." not in last or last.endswith((".html", ".htm"))


def _split_paths(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    pages: list[dict[str, Any]] = []
    files: list[dict[str, Any]] = []
    for row in rows:
        path = row.get("path")
        if not isinstance(path, str):
            continue
        target = pages if is_page(path) else files
        if len(target) < _MAX_PATHS:
            target.append({"path": path[:200], "hits": int(_num(row.get("hits")))})
    return pages, files


def _clean_errors(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for row in rows[:_MAX_PATHS]:
        path = row.get("path")
        if isinstance(path, str):
            result.append(
                {
                    "path": path[:200],
                    "hits": int(_num(row.get("hits"))),
                    "status": int(row["status_code"]),
                }
            )
    return result


@dataclass
class _PathLists:
    pages: list[dict[str, Any]]
    files: list[dict[str, Any]]
    not_found: list[dict[str, Any]] = field(default_factory=list)
    server_errors: list[dict[str, Any]] = field(default_factory=list)
    status_filter: bool = True


def _paths(host: str, hours: int) -> _PathLists:
    """Seiten und Dateien mit Status 200, dazu 404- und 5xx-Pfade.

    Ohne Statusfilter in LogLynx bleiben die Fehlerlisten leer und Seiten und
    Dateien zählen alle Aufrufe wie bisher.
    """
    try:
        ok = client.top_paths_by_status(host, hours, client.STATUS_OK, client.TOP_PATHS_LIMIT)
        missing = client.top_paths_by_status(host, hours, client.STATUS_NOT_FOUND, _MAX_PATHS)
        failed = client.top_paths_by_status(host, hours, client.STATUS_SERVER_ERROR, _MAX_PATHS)
    except client.StatusFilterUnsupportedError:
        pages, files = _split_paths(client.top_paths(host, hours))
        return _PathLists(pages, files, status_filter=False)
    pages, files = _split_paths(ok)
    return _PathLists(pages, files, _clean_errors(missing), _clean_errors(failed))


def _period_stats(host: str, period: str) -> StatsResult:
    hours = client.PERIODS[period]
    summary = _clean_summary(client.summary(host, hours))
    paths = _paths(host, hours)
    return StatsResult(
        "ok",
        period,
        summary=summary,
        timeline=_bucket(client.timeline(host, hours), hours),
        top_pages=paths.pages,
        top_files=paths.files,
        not_found=paths.not_found,
        server_errors=paths.server_errors,
        status_filter=paths.status_filter,
        unit=_UNITS["day" if hours > _HOURLY_LIMIT else "hour"],
        countries=_clean_countries(client.top_countries(host, hours), summary["total_requests"]),
    )


def _range_stats(host: str, period: DateRange) -> StatsResult:
    data = client.date_range(host, period.start, period.end)
    summary = _clean_summary(data.summary)
    pages, files = _split_paths(data.paths)
    return StatsResult(
        "ok",
        period.key,
        summary=summary,
        timeline=_range_timeline(data.timeline, period),
        top_pages=pages,
        top_files=files,
        status_filter=False,
        unit=_UNITS[period.unit],
        custom=True,
        countries=_clean_countries(data.countries, summary["total_requests"]),
    )


def domain_stats(user: User, domain: Domain, period: str | DateRange) -> StatsResult:
    """Liefert Statistik für genau diese Domain. Die Rechteprüfung steht vor jedem Zugriff."""
    if not has_domain_permission(user, domain, DomainPermission.STATS):
        raise PermissionDenied
    if isinstance(period, str):
        period = normalize_period(period)
    name = period if isinstance(period, str) else period.key
    if not domain.loglynx_enabled:
        return StatsResult("disabled", name)
    key = f"stats:v4:{domain.uuid}:{domain.hostname}:{name}"
    cached: StatsResult | None = cache.get(key)
    if cached is not None:
        return cached
    try:
        if isinstance(period, str):
            result = _period_stats(domain.hostname, period)
        else:
            result = _range_stats(domain.hostname, period)
    except client.StatsUnavailableError as exc:
        log_failure(logger, exc, "Statistik nicht verfügbar")
        return StatsResult("unavailable", name)
    result.peak_requests = max((r["requests"] for r in result.timeline), default=0)
    result.chart = build_chart(result.timeline)
    cache.set(key, result, settings.STATS_CACHE_SECONDS)
    return result
