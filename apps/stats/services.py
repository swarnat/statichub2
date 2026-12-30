"""Statistik pro Domain: Rechteprüfung zuerst, dann Cache, dann LogLynx."""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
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

logger = logging.getLogger(__name__)

_MAX_PATHS = 10
_MAX_BUCKETS = 31
_HOURLY_LIMIT = 48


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
    buckets: dict[datetime, int] = {}
    moment = start
    while moment <= end:
        buckets[moment] = 0
        moment += step
    for row in rows:
        try:
            moment = datetime.fromisoformat(str(row.get("hour", "")))
        except ValueError:
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        moment = moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        if daily:
            moment = moment.replace(hour=0)
        if moment in buckets:
            buckets[moment] += int(_num(row.get("requests")))
    limit = _MAX_BUCKETS if daily else _HOURLY_LIMIT
    return [
        {
            "label": moment.strftime("%d.%m.") if daily else moment.strftime("%d.%m. %H:00"),
            "tick": moment.strftime("%d.%m.") if daily else moment.strftime("%H:00"),
            "requests": count,
        }
        for moment, count in list(buckets.items())[-limit:]
    ]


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


def domain_stats(user: User, domain: Domain, period: str) -> StatsResult:
    """Liefert Statistik für genau diese Domain. Die Rechteprüfung steht vor jedem Zugriff."""
    if not has_domain_permission(user, domain, DomainPermission.STATS):
        raise PermissionDenied
    period = normalize_period(period)
    if not domain.loglynx_enabled:
        return StatsResult("disabled", period)
    key = f"stats:v3:{domain.uuid}:{domain.hostname}:{period}"
    cached: StatsResult | None = cache.get(key)
    if cached is not None:
        return cached
    hours = client.PERIODS[period]
    try:
        summary = _clean_summary(client.summary(domain.hostname, hours))
        rows = _bucket(client.timeline(domain.hostname, hours), hours)
        paths = _paths(domain.hostname, hours)
    except client.StatsUnavailableError as exc:
        log_failure(logger, exc, "Statistik nicht verfügbar")
        return StatsResult("unavailable", period)
    result = StatsResult(
        "ok",
        period,
        summary=summary,
        timeline=rows,
        top_pages=paths.pages,
        top_files=paths.files,
        not_found=paths.not_found,
        server_errors=paths.server_errors,
        status_filter=paths.status_filter,
        peak_requests=max((r["requests"] for r in rows), default=0),
        chart=build_chart(rows),
    )
    cache.set(key, result, settings.STATS_CACHE_SECONDS)
    return result
