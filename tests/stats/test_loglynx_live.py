"""Integration gegen eine echte LogLynx-Instanz.

Läuft nur, wenn `STATICHUB_TEST_LOGLYNX_URL` gesetzt ist (zum Beispiel
`http://127.0.0.1:18080/api/v1`) und LogLynx Zugriffe für `STATICHUB_TEST_LOGLYNX_HOST`
importiert hat. Ablauf siehe `pages/statistik.md`. Ohne die Variable wird der Test übersprungen.
"""

import os
from datetime import timedelta
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache

from apps.domains.models import Domain
from apps.stats import services

URL = os.environ.get("STATICHUB_TEST_LOGLYNX_URL", "")
HOST = os.environ.get("STATICHUB_TEST_LOGLYNX_HOST", "www.example.org")

pytestmark = pytest.mark.skipif(not URL, reason="STATICHUB_TEST_LOGLYNX_URL nicht gesetzt")


def test_real_loglynx_returns_only_the_requested_host(db: None, settings: Any) -> None:
    settings.LOGLYNX_URL = URL
    cache.clear()
    admin = get_user_model().objects.create_user("admin", password="x", is_superuser=True)
    own = Domain.objects.create(hostname=HOST, loglynx_enabled=True)
    foreign = Domain.objects.create(hostname="fremd.example.org", loglynx_enabled=True)

    result = services.domain_stats(admin, own, "24h")
    assert result.status == "ok"
    assert result.summary["total_requests"] >= 1
    assert result.top_pages or result.top_files
    assert sum(row["requests"] for row in result.timeline) >= 1
    assert result.chart is not None
    assert all(row["status"] == 404 for row in result.not_found)
    assert all(500 <= row["status"] < 600 for row in result.server_errors)
    if os.environ.get("STATICHUB_TEST_LOGLYNX_STATUS"):  # Image mit Statusfilter
        assert result.status_filter

    today = services.today()
    week = services.DateRange(today - timedelta(days=6), today)
    ranged = services.domain_stats(admin, own, week)
    assert ranged.status == "ok"
    assert len(ranged.timeline) == 7
    assert sum(row["requests"] for row in ranged.timeline) == ranged.summary["total_requests"]
    assert ranged.summary["total_requests"] >= result.summary["total_requests"]
    if os.environ.get("STATICHUB_TEST_LOGLYNX_GEOIP"):  # mit Länderdatenbank
        assert sum(row["hits"] for row in ranged.countries) == ranged.summary["total_requests"]
        assert ranged.countries[0]["name"] != "Nicht zugeordnet"
    for days in (1, 45, 90, 200):  # stündlich, mehrere Abschnitte und monatsweise
        period = services.DateRange(today - timedelta(days=days), today - timedelta(days=1))
        longer = services.domain_stats(admin, own, period)
        assert longer.status == "ok"
        total = longer.summary["total_requests"]
        assert sum(row["requests"] for row in longer.timeline) == total

    other = services.domain_stats(admin, foreign, "24h")
    assert other.status == "ok"
    assert other.summary["total_requests"] == 0
    assert other.top_pages == []
    assert other.top_files == []
    assert other.chart is None
