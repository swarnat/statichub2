"""Statistik: serverseitige Filter, Rechteprüfung vor Cache und LogLynx, Ausfallverhalten."""

import json
import threading
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.test import Client

from apps.domains.models import Domain, DomainMembership
from apps.stats import client, services

NOW = datetime(2026, 12, 2, 9, 30, tzinfo=UTC)

User = get_user_model()
ROOT = Path(__file__).resolve().parents[2]


class FakeLogLynx(BaseHTTPRequestHandler):
    seen: ClassVar[list[tuple[str, dict[str, list[str]]]]] = []
    bodies: ClassVar[list[dict[str, Any]]] = []
    mode: ClassVar[str] = "ok"

    def log_message(self, *_a: Any) -> None:
        return

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        self.seen.append((parts.path, parse_qs(parts.query)))
        special = {
            "garbage": b"<html>nein</html>",
            "wrongtype": b'"text"',
            "null": b"null",
            "huge": b'{"a": "' + b"x" * (3 * 1024 * 1024) + b'"}',
        }
        if self.mode in special:
            self._send(special[self.mode])
            return
        body: Any
        if parts.path.endswith("/stats/summary"):
            body = {
                "total_requests": 1234,
                "unique_visitors": 56,
                "failed_requests": 7,
                "success_rate": 99.4,
                "total_bandwidth": 2048,
                "avg_response_time": 12.5,
                "top_country": "DE",
                "ip_list": ["203.0.113.9"],
            }
        elif parts.path.endswith("/stats/timeline"):
            body = [
                {"hour": "2026-12-01T10:00:00Z", "requests": 10},
                {"hour": "2026-12-01T11:00:00Z", "requests": 20},
                {"hour": "2026-12-02T09:00:00Z", "requests": 5},
                {"hour": "kaputt", "requests": 99},
                "kein objekt",
            ]
        elif parts.path.endswith("/stats/top/countries"):
            body = [
                {"country": "DE", "country_name": "", "hits": 1000, "unique_visitors": 40},
                {"country": "CH", "hits": 200, "unique_visitors": 10, "ip": "x"},
                {"country": "<b>", "hits": 5},
            ]
        elif parts.path.endswith("/stats/top/paths"):
            body = self._top_paths(parse_qs(parts.query))
        else:
            self.send_error(404)
            return
        self._send(json.dumps(body).encode())

    def do_POST(self) -> None:
        parts = urlsplit(self.path)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.seen.append((parts.path, parse_qs(parts.query)))
        self.bodies.append(body)
        if self.mode == "wrongtype":
            self._send(b'{"periods": [1]}')
            return
        self._send(json.dumps({"periods": [self._period(p) for p in body["periods"]]}).encode())

    def _period(self, period: dict[str, str]) -> dict[str, Any]:
        """Ein Zugriff je Tag, wie LogLynx gröber zusammengefasst bei langen Abschnitten."""
        start, end = (datetime.fromisoformat(period[key]) for key in ("start", "end"))
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        form = "%Y-%m-%dT%H:00:00Z" if len(days) <= 30 else "%Y-%m"
        return {
            "summary": {"total_requests": len(days), "unique_visitors": 1, "success_rate": 100},
            "timeline": [{"hour": day.strftime(form), "requests": 1} for day in days],
            "top_countries": [{"country": "AT", "hits": 1, "unique_visitors": 1}],
            "top_paths": [{"path": "/", "hits": 9}, {"path": "/a.css", "hits": 3}],
        }

    def _top_paths(self, query: dict[str, list[str]]) -> list[Any]:
        pages = [{"path": f"/seite-{i}/", "hits": 100 - i, "ip": "x"} for i in range(15)]
        files = [{"path": f"/img/bild-{i}.png", "hits": 200 - i} for i in range(12)]
        rows: list[Any] = [*files, *pages, {"path": "/kontakt.html?x=1", "hits": 1}, {"hits": 1}]
        status = query.get("status", [""])[0]
        if self.mode == "nostatus" or not status:  # Original-LogLynx ignoriert `status`
            return rows
        if status == "200":
            return [{**row, "status_code": 200} for row in rows if isinstance(row, dict)]
        if status == "404":
            return [
                {"path": "/alt.html", "hits": 7, "status_code": 404},
                {"path": None, "status_code": 404},
            ]
        if self.mode == "badstatus":
            return [{"path": "/api/form", "hits": 3, "status_code": 404}]
        return [
            {"path": "/api/form", "hits": 3, "status_code": 502},
            {"path": "/api/form", "hits": 1, "status_code": 500},
        ]

    def _send(self, data: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def loglynx(settings: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[ThreadingHTTPServer]:
    monkeypatch.setattr(services, "_now", lambda: NOW)
    FakeLogLynx.seen = []
    FakeLogLynx.bodies = []
    FakeLogLynx.mode = "ok"
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeLogLynx)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings.LOGLYNX_URL = f"http://127.0.0.1:{server.server_address[1]}/api/v1"
    cache.clear()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def domain(db: None) -> Domain:
    return Domain.objects.create(hostname="shop.example.de", loglynx_enabled=True)


@pytest.fixture
def viewer(domain: Domain) -> Any:
    user = User.objects.create_user("viewer", password="x")
    DomainMembership.objects.create(user=user, domain=domain, can_view_stats=True)
    return user


def login(user: Any) -> Client:
    c = Client()
    c.force_login(user)
    return c


def test_stats_are_cleaned_bucketed_and_filtered_by_server(
    loglynx: Any, domain: Domain, viewer: Any
) -> None:
    result = services.domain_stats(viewer, domain, "7d")
    assert result.status == "ok"
    assert result.summary["total_requests"] == 1234
    assert "ip_list" not in result.summary
    assert "top_country" not in result.summary
    assert [r["label"] for r in result.timeline] == [
        "25.11.",
        "26.11.",
        "27.11.",
        "28.11.",
        "29.11.",
        "30.11.",
        "01.12.",
        "02.12.",
    ]
    assert [r["requests"] for r in result.timeline] == [0, 0, 0, 0, 0, 0, 30, 5]
    assert result.peak_requests == 30
    assert result.chart is not None
    assert len(result.chart.bars) == 8
    assert len(result.top_pages) == 10
    assert result.top_pages[0] == {"path": "/seite-0/", "hits": 100}
    assert len(result.top_files) == 10
    assert result.top_files[0] == {"path": "/img/bild-0.png", "hits": 200}
    assert all(p["path"].endswith("/") for p in result.top_pages)
    assert all(p["path"].endswith(".png") for p in result.top_files)
    assert all("ip" not in p for p in result.top_pages)
    paths = [p for p, _q in FakeLogLynx.seen]
    assert sorted(paths) == [
        "/api/v1/stats/summary",
        "/api/v1/stats/timeline",
        "/api/v1/stats/top/countries",
        "/api/v1/stats/top/paths",
        "/api/v1/stats/top/paths",
        "/api/v1/stats/top/paths",
    ]
    expected = {"service": ["shop.example.de"], "service_type": ["host"], "hours": ["168"]}
    status_queries = []
    for path, query in FakeLogLynx.seen:
        if path.endswith("/top/paths"):
            status_queries.append((query["status"], query["limit"]))
            assert query == {**expected, "status": query["status"], "limit": query["limit"]} | {
                "by_status": ["true"]
            }
        elif path.endswith("/top/countries"):
            assert query == {**expected, "limit": ["300"]}
        else:
            assert query == expected
    assert sorted(status_queries) == [(["200"], ["500"]), (["404"], ["10"]), (["5xx"], ["10"])]
    assert result.status_filter is True
    assert result.not_found == [{"path": "/alt.html", "hits": 7, "status": 404}]
    assert result.server_errors == [
        {"path": "/api/form", "hits": 3, "status": 502},
        {"path": "/api/form", "hits": 1, "status": 500},
    ]


def test_hourly_buckets_for_24h(loglynx: Any, domain: Domain, viewer: Any) -> None:
    result = services.domain_stats(viewer, domain, "24h")
    filled = {r["label"]: r["requests"] for r in result.timeline}
    assert len(result.timeline) == 25
    assert result.timeline[0]["label"] == "01.12. 09:00"
    assert result.timeline[-1]["label"] == "02.12. 09:00"
    assert filled["01.12. 10:00"] == 10
    assert filled["01.12. 11:00"] == 20
    assert filled["02.12. 09:00"] == 5
    assert filled["01.12. 12:00"] == 0
    assert result.timeline[1]["tick"] == "10:00"
    assert FakeLogLynx.seen[0][1]["hours"] == ["24"]


def test_browser_input_cannot_choose_hosts_paths_or_filters(
    loglynx: Any, domain: Domain, viewer: Any
) -> None:
    other = Domain.objects.create(hostname="geheim.example.de", loglynx_enabled=True)
    response = login(viewer).get(
        f"/domains/{domain.uuid}/stats/",
        {
            "period": "30d",
            "service": other.hostname,
            "host": other.hostname,
            "hours": "9999",
            "path": "/stats/ip",
            "url": "http://evil.example/",
        },
    )
    assert response.status_code == 200
    assert "Zusammenfassung (30d)" in response.content.decode()
    assert FakeLogLynx.seen
    for path, query in FakeLogLynx.seen:
        assert path.startswith("/api/v1/stats/")
        assert query["service"] == ["shop.example.de"]
        assert query["hours"] == ["720"]
        allowed = {"service", "service_type", "hours"}
        if path.endswith("/top/paths"):
            assert query["status"] in (["200"], ["404"], ["5xx"])
            assert query["by_status"] == ["true"]
            allowed |= {"limit", "status", "by_status"}
        if path.endswith("/top/countries"):
            allowed |= {"limit"}
        assert set(query) == allowed
    assert "geheim.example.de" not in response.content.decode()


def test_unknown_period_falls_back_to_default(loglynx: Any, domain: Domain, viewer: Any) -> None:
    assert services.normalize_period("999") == "7d"
    assert services.normalize_period("") == "7d"
    assert services.normalize_period("30d") == "30d"
    services.domain_stats(viewer, domain, "<script>")
    assert FakeLogLynx.seen[0][1]["hours"] == ["168"]


def test_user_of_domain_a_gets_nothing_for_domain_b(
    loglynx: Any, domain: Domain, viewer: Any
) -> None:
    other = Domain.objects.create(hostname="b.example.de", loglynx_enabled=True)
    client_a = login(viewer)
    assert client_a.get(f"/domains/{other.uuid}/stats/").status_code == 404
    assert client_a.get(f"/domains/{other.uuid}/stats/?period=24h").status_code == 404
    assert not FakeLogLynx.seen


def test_permission_is_checked_before_cache_and_loglynx(
    loglynx: Any, domain: Domain, viewer: Any
) -> None:
    services.domain_stats(viewer, domain, "7d")  # füllt den Cache
    calls = len(FakeLogLynx.seen)
    reviewer = User.objects.create_user("rev", password="x")
    DomainMembership.objects.create(user=reviewer, domain=domain, can_review=True)
    with pytest.raises(PermissionDenied):
        services.domain_stats(reviewer, domain, "7d")  # trotz warmem Cache
    stranger = User.objects.create_user("s", password="x")
    with pytest.raises(PermissionDenied):
        services.domain_stats(stranger, domain, "7d")
    assert login(reviewer).get(f"/domains/{domain.uuid}/stats/").status_code == 403
    assert len(FakeLogLynx.seen) == calls
    assert "Statistik" not in login(reviewer).get(f"/domains/{domain.uuid}/").content.decode()


def test_platform_admin_can_see_stats(loglynx: Any, domain: Domain) -> None:
    admin = User.objects.create_superuser("root", password="x")
    assert login(admin).get(f"/domains/{domain.uuid}/stats/").status_code == 200


def test_cache_is_keyed_by_domain_and_period(loglynx: Any, domain: Domain, viewer: Any) -> None:
    services.domain_stats(viewer, domain, "7d")
    first = len(FakeLogLynx.seen)
    services.domain_stats(viewer, domain, "7d")
    assert len(FakeLogLynx.seen) == first
    services.domain_stats(viewer, domain, "24h")
    assert len(FakeLogLynx.seen) == first * 2
    other = Domain.objects.create(hostname="b.example.de", loglynx_enabled=True)
    DomainMembership.objects.create(user=viewer, domain=other, can_view_stats=True)
    services.domain_stats(viewer, other, "7d")
    assert {q["service"][0] for _p, q in FakeLogLynx.seen[-3:]} == {"b.example.de"}
    cache.clear()
    services.domain_stats(viewer, domain, "7d")
    assert len(FakeLogLynx.seen) == first * 4


def test_disabled_domain_never_queries_loglynx(loglynx: Any, domain: Domain, viewer: Any) -> None:
    Domain.objects.filter(pk=domain.pk).update(loglynx_enabled=False)
    domain.refresh_from_db()
    response = login(viewer).get(f"/domains/{domain.uuid}/stats/")
    assert "Erfassung abgeschaltet" in response.content.decode()
    assert not FakeLogLynx.seen


def test_portal_stays_usable_when_loglynx_is_down(
    domain: Domain, viewer: Any, settings: Any
) -> None:
    settings.LOGLYNX_URL = "http://127.0.0.1:9/api/v1"  # Port ist geschlossen
    settings.LOGLYNX_TIMEOUT = 1
    c = login(viewer)
    response = c.get(f"/domains/{domain.uuid}/stats/")
    assert response.status_code == 200
    assert "nicht erreichbar" in response.content.decode()
    assert response["Cache-Control"] == "no-store"
    assert c.get(f"/domains/{domain.uuid}/").status_code == 200
    assert c.get("/").status_code == 200


@pytest.mark.parametrize("mode", ["garbage", "wrongtype", "huge"])
def test_bad_loglynx_answers_are_treated_as_unavailable(
    loglynx: Any, domain: Domain, viewer: Any, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(FakeLogLynx, "mode", mode)
    assert services.domain_stats(viewer, domain, "7d").status == "unavailable"


def test_null_lists_from_loglynx_mean_no_data(
    loglynx: Any, domain: Domain, viewer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Die echte LogLynx-API liefert für Zeiträume ohne Zugriffe `null` statt `[]`."""
    monkeypatch.setattr(FakeLogLynx, "mode", "null")
    assert client.timeline("x", 1) == []
    assert client.top_paths("x", 1) == []
    with pytest.raises(client.StatsUnavailableError):
        client.summary("x", 1)  # die Zusammenfassung ist immer ein Objekt


def test_invalid_loglynx_url_is_unavailable(domain: Domain, viewer: Any, settings: Any) -> None:
    cache.clear()
    settings.LOGLYNX_URL = "file:///etc/passwd"
    assert services.domain_stats(viewer, domain, "7d").status == "unavailable"
    with pytest.raises(client.StatsUnavailableError, match="ungültig"):
        client.summary("x", 1)


def test_client_rejects_unexpected_shapes(loglynx: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(FakeLogLynx, "mode", "wrongtype")
    with pytest.raises(client.StatsUnavailableError):
        client.summary("x", 1)
    with pytest.raises(client.StatsUnavailableError):
        client.timeline("x", 1)
    with pytest.raises(client.StatsUnavailableError):
        client.top_paths("x", 1)


def test_function_configuration_has_no_access_to_loglynx() -> None:
    """Die allgemeine Funktionskonfiguration importiert den Statistikadapter nie."""
    for path in (ROOT / "apps" / "functions").rglob("*.py"):
        text = path.read_text().lower()
        assert "apps.stats" not in text, path
        assert "loglynx" not in text, path


def test_settings_toggle_requires_platform_admin(domain: Domain, viewer: Any) -> None:
    Domain.objects.filter(pk=domain.pk).update(loglynx_enabled=False)
    assert (
        login(viewer)
        .post(f"/domains/{domain.uuid}/settings/", {"mode": "direct", "loglynx_enabled": "on"})
        .status_code
        == 403
    )
    admin = User.objects.create_superuser("root", password="x")
    login(admin).post(
        f"/domains/{domain.uuid}/settings/", {"mode": "direct", "loglynx_enabled": "on"}
    )
    domain.refresh_from_db()
    assert domain.loglynx_enabled is True
    login(admin).post(f"/domains/{domain.uuid}/settings/", {"mode": "direct"})
    domain.refresh_from_db()
    assert domain.loglynx_enabled is False


@pytest.mark.usefixtures("loglynx")
def test_stats_tab_renders_chart_and_both_lists(viewer: Any, domain: Any) -> None:
    html = login(viewer).get(f"/domains/{domain.uuid}/stats/").content.decode()
    assert '<svg viewBox="0 0 720 240"' in html
    assert "<title>01.12.: 30 Anfragen</title>" in html
    assert "Häufigste Seiten" in html
    assert "Häufigste Dateien" in html
    assert "/img/bild-0.png" in html
    assert "/seite-0/" in html
    assert "style=" not in html.split('id="domain-content"', 1)[1]


@pytest.mark.parametrize("mode", ["nostatus", "badstatus"])
def test_loglynx_without_status_filter_falls_back(
    loglynx: Any, domain: Domain, viewer: Any, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Das Original-Image ignoriert `status`: keine falschen Fehlerlisten, alte Zählung."""
    monkeypatch.setattr(FakeLogLynx, "mode", mode)
    result = services.domain_stats(viewer, domain, "7d")
    assert result.status == "ok"
    assert result.status_filter is False
    assert result.not_found == []
    assert result.server_errors == []
    assert result.top_pages[0] == {"path": "/seite-0/", "hits": 100}
    assert result.top_files[0] == {"path": "/img/bild-0.png", "hits": 200}
    html = login(viewer).get(f"/domains/{domain.uuid}/stats/").content.decode()
    assert "brauchen eine LogLynx-Version mit Statusfilter" in html
    assert "404-Fehler</h3>" not in html


def test_stats_tab_renders_error_lists(loglynx: Any, viewer: Any, domain: Domain) -> None:
    html = login(viewer).get(f"/domains/{domain.uuid}/stats/").content.decode()
    assert "404-Fehler" in html
    assert "Serverfehler" in html
    assert "/alt.html" in html
    assert "<td>502</td>" in html
    assert "Status 200" in html


@pytest.mark.parametrize(
    ("code", "status", "ok"),
    [
        (200, "200", True),
        (201, "200", False),
        (404, "404", True),
        (502, "5xx", True),
        (599, "5xx", True),
        (404, "5xx", False),
        (600, "5xx", False),
        (True, "200", False),
        ("200", "200", False),
        (None, "404", False),
    ],
)
def test_status_matches(code: Any, status: str, ok: bool) -> None:
    assert client._status_matches(code, status) is ok


def test_requests_per_country(loglynx: Any, domain: Domain, viewer: Any) -> None:
    result = services.domain_stats(viewer, domain, "7d")
    assert [(r["name"], r["hits"], r["visitors"]) for r in result.countries] == [
        ("Deutschland", 1000, 40),
        ("Schweiz", 200, 10),
        ("Nicht zugeordnet", 34, None),
    ]
    assert sum(r["share"] for r in result.countries) == pytest.approx(100)
    html = login(viewer).get(f"/domains/{domain.uuid}/stats/").content.decode()
    assert "Deutschland" in html
    assert "81,0 %" in html
    assert "IP Geolocation by DB-IP" in html


def test_without_geoip_there_is_no_country_list(
    loglynx: Any, domain: Domain, viewer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client, "top_countries", lambda *_a: [])
    assert services.domain_stats(viewer, domain, "7d").countries == []
    html = login(viewer).get(f"/domains/{domain.uuid}/stats/").content.decode()
    assert "kein Land erfasst" in html


@pytest.mark.parametrize(
    ("days", "periods", "unit", "bars"),
    [(1, 2, "Stunde", 24), (30, 2, "Tag", 30), (31, 3, "Tag", 31), (90, 4, "Tag", 90)],
)
def test_custom_range(
    loglynx: Any, domain: Domain, viewer: Any, days: int, periods: int, unit: str, bars: int
) -> None:
    end = date(2026, 11, 20)
    period = services.DateRange(end - timedelta(days=days - 1), end)
    result = services.domain_stats(viewer, domain, period)
    assert (result.status, result.unit, len(result.timeline)) == ("ok", unit, bars)
    assert sum(row["requests"] for row in result.timeline) == days
    assert result.summary["total_requests"] == days
    assert result.top_pages == [{"path": "/", "hits": 9}]
    assert result.top_files == [{"path": "/a.css", "hits": 3}]
    ((path, query),) = FakeLogLynx.seen
    assert path == "/api/v1/stats/compare"
    assert query == {"service": ["shop.example.de"], "service_type": ["host"]}
    (body,) = FakeLogLynx.bodies
    assert len(body["periods"]) == periods
    assert body["periods"][0]["end"] == "2026-11-20T23:59:59.999000+00:00"
    services.domain_stats(viewer, domain, period)
    assert len(FakeLogLynx.seen) == 1  # aus dem Cache


def test_long_range_is_monthly(loglynx: Any, domain: Domain, viewer: Any) -> None:
    period = services.DateRange(date(2026, 8, 15), date(2026, 11, 20))
    result = services.domain_stats(viewer, domain, period)
    assert result.unit == "Monat"
    assert [(r["label"], r["requests"]) for r in result.timeline] == [
        ("08.2026", 17),
        ("09.2026", 30),
        ("10.2026", 31),
        ("11.2026", 20),
    ]


def test_custom_range_in_the_portal(loglynx: Any, domain: Domain, viewer: Any) -> None:
    url = f"/domains/{domain.uuid}/stats/"
    chosen = {"start": "2026-11-01", "end": "2026-11-20", "service": "fremd.example.de"}
    html = login(viewer).get(url, chosen).content.decode()
    assert "01.11.2026 bis 20.11.2026, Zeiten in UTC" in html
    assert 'value="2026-11-01"' in html
    assert "Österreich" in html
    assert "50 häufigsten Adressen" in html
    assert 'aria-current="page">7 Tage' not in html
    assert FakeLogLynx.seen[0][1]["service"] == ["shop.example.de"]


@pytest.mark.parametrize(
    ("start", "end", "message"),
    [
        ("2026-11-20", "2026-11-01", "Das Ende liegt vor dem Anfang."),
        ("2026-11-20", "2026-12-03", "Auswählbar ist 03.12.2025 bis 02.12.2026."),
        ("2025-12-02", "2026-11-20", "Auswählbar ist"),
        ("gestern", "2026-11-20", "msg-error"),
        ("", "2026-11-20", "msg-error"),
    ],
)
def test_invalid_range_shows_the_default(
    loglynx: Any, domain: Domain, viewer: Any, start: str, end: str, message: str
) -> None:
    response = login(viewer).get(f"/domains/{domain.uuid}/stats/", {"start": start, "end": end})
    html = response.content.decode()
    assert message in html
    assert "stattdessen die letzten 7 Tage" in html
    assert not FakeLogLynx.bodies


def test_range_with_unexpected_answer_is_unavailable(
    loglynx: Any, domain: Domain, viewer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    period = services.DateRange(date(2026, 11, 1), date(2026, 11, 2))
    for mode in ("wrongtype",):
        monkeypatch.setattr(FakeLogLynx, "mode", mode)
        assert services.domain_stats(viewer, domain, period).status == "unavailable"
