"""Caddys On-Demand-Abfrage im Container-Betrieb (Host = Upstream, nur HTTP).

Caddy ruft `http://django:8000/internal/tls/ask` direkt auf. Scheitert die Abfrage
(400 wegen Host-Header oder 301 wegen HTTPS-Weiterleitung), bestellt Caddy kein
Zertifikat und der Browser meldet ERR_SSL_PROTOCOL_ERROR.
"""

import importlib
from typing import Any

import pytest
from django.test import Client

from apps.domains.models import Domain
from config.platform_hosts import upstream_host


@pytest.fixture
def prod_like(settings: Any) -> None:
    prod = importlib.import_module("config.settings.prod")
    settings.INTERNAL_TOKEN = "geheim"
    settings.SECURE_SSL_REDIRECT = True
    settings.SECURE_REDIRECT_EXEMPT = prod.SECURE_REDIRECT_EXEMPT
    settings.ALLOWED_HOSTS = [
        "admin.example.net",
        "api.example.net",
        ".preview.example.net",
        upstream_host("django:8000"),
    ]


def test_ask_from_caddy_container_reaches_view(db: None, prod_like: None) -> None:
    domain = Domain.objects.create(hostname="a.example.de")
    client = Client(HTTP_HOST="django:8000")
    query = {"token": "geheim", "domain": domain.draft_hostname}
    assert client.get("/internal/tls/ask", query).status_code == 200
    assert client.get("/internal/tls/ask", {**query, "token": "falsch"}).status_code == 403
    unknown = {**query, "domain": "fremd.preview.example.net"}
    assert client.get("/internal/tls/ask", unknown).status_code == 404


def test_other_paths_on_upstream_host_still_redirect(db: None, prod_like: None) -> None:
    response = Client(HTTP_HOST="django:8000").get("/healthz")
    assert response.status_code == 301


def test_unknown_host_still_rejected(db: None, prod_like: None) -> None:
    query = {"token": "geheim", "domain": "a.example.de"}
    assert Client(HTTP_HOST="evil.example").get("/internal/tls/ask", query).status_code == 400


@pytest.mark.parametrize(
    ("upstream", "host"),
    [
        ("django:8000", "django"),
        ("127.0.0.1:8000", "127.0.0.1"),
        ("[::1]:8000", "[::1]"),
        (" django ", "django"),
    ],
)
def test_upstream_host(upstream: str, host: str) -> None:
    assert upstream_host(upstream) == host


def test_settings_allow_upstream_host(settings: Any) -> None:
    assert upstream_host(settings.DJANGO_UPSTREAM) in settings.ALLOWED_HOSTS
