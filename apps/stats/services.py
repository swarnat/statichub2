"""Statistik pro Domain: Rechteprüfung zuerst, dann Cache, dann LogLynx."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.exceptions import PermissionDenied

from apps.domains.models import Domain
from apps.domains.permissions import DomainPermission, has_domain_permission

from . import client

_MAX_PATHS = 10
_MAX_BUCKETS = 31
_HOURLY_LIMIT = 48


@dataclass
class StatsResult:
    status: str  # ok | disabled | unavailable
    period: str
    summary: dict[str, Any] = field(default_factory=dict)
    timeline: list[dict[str, Any]] = field(default_factory=list)
    top_paths: list[dict[str, Any]] = field(default_factory=list)
    peak_requests: int = 0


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


def _bucket(rows: list[dict[str, Any]], hours: int) -> list[dict[str, Any]]:
    """Fasst Zeitreihen auf höchstens 31 Punkte zusammen (stündlich bis 48 h, sonst täglich)."""
    daily = hours > _HOURLY_LIMIT
    buckets: dict[str, int] = {}
    for row in rows:
        stamp = str(row.get("hour", ""))
        try:
            moment = datetime.fromisoformat(stamp)
        except ValueError:
            continue
        label = moment.strftime("%d.%m.") if daily else moment.strftime("%d.%m. %H:00")
        buckets[label] = buckets.get(label, 0) + int(_num(row.get("requests")))
    items = (
        list(buckets.items())[-_MAX_BUCKETS:] if daily else list(buckets.items())[-_HOURLY_LIMIT:]
    )
    return [{"label": label, "requests": count} for label, count in items]


def _clean_paths(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for row in rows[:_MAX_PATHS]:
        path = row.get("path")
        if isinstance(path, str):
            result.append({"path": path[:200], "hits": int(_num(row.get("hits")))})
    return result


def domain_stats(user: User, domain: Domain, period: str) -> StatsResult:
    """Liefert Statistik für genau diese Domain. Die Rechteprüfung steht vor jedem Zugriff."""
    if not has_domain_permission(user, domain, DomainPermission.STATS):
        raise PermissionDenied
    period = normalize_period(period)
    if not domain.loglynx_enabled:
        return StatsResult("disabled", period)
    key = f"stats:{domain.uuid}:{domain.hostname}:{period}"
    cached: StatsResult | None = cache.get(key)
    if cached is not None:
        return cached
    hours = client.PERIODS[period]
    try:
        summary = _clean_summary(client.summary(domain.hostname, hours))
        rows = _bucket(client.timeline(domain.hostname, hours), hours)
        paths = _clean_paths(client.top_paths(domain.hostname, hours))
    except client.StatsUnavailableError:
        return StatsResult("unavailable", period)
    result = StatsResult(
        "ok",
        period,
        summary=summary,
        timeline=rows,
        top_paths=paths,
        peak_requests=max((r["requests"] for r in rows), default=0),
    )
    cache.set(key, result, settings.STATS_CACHE_SECONDS)
    return result
