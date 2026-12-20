"""Tests für Hostnamen-Normalisierung und reservierte Hosts."""

import pytest
from django.core.exceptions import ImproperlyConfigured, ValidationError

from apps.domains.hostnames import normalize_hostname, validate_production_hostname
from config.platform_hosts import platform_hosts


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Verein.Example.DE", "verein.example.de"),
        ("  verein.example.de. ", "verein.example.de"),
        ("bücher.example.de", "xn--bcher-kva.example.de"),
    ],
)
def test_normalize(raw: str, expected: str) -> None:
    assert normalize_hostname(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "localhost",
        "https://a.example.de",
        "a.example.de:8080",
        "*.example.de",
        "a_b.example.de",
        "-a.example.de",
        "a..example.de",
        "a.example.de/x",
        "x" * 64 + ".de",
    ],
)
def test_normalize_rejects(raw: str) -> None:
    with pytest.raises(ValidationError):
        normalize_hostname(raw)


@pytest.mark.parametrize(
    "raw",
    [
        "admin.example.net",
        "API.example.net",
        "preview.example.net",
        "d-abc123.preview.example.net",
    ],
)
def test_reserved_hosts_rejected(raw: str) -> None:
    with pytest.raises(ValidationError):
        validate_production_hostname(raw)


def test_production_host_allowed() -> None:
    assert validate_production_hostname("verein.example.de") == "verein.example.de"


def test_idna_failure() -> None:
    with pytest.raises(ValidationError):
        normalize_hostname("a" * 70 + "\u00e4.example.de")


def test_platform_names() -> None:
    assert platform_hosts({"STATICHUB_BASE_DOMAIN": "Hub.Example.de"}) == (
        "admin.hub.example.de",
        "api.hub.example.de",
        "preview.hub.example.de",
    )
    assert platform_hosts(
        {
            "STATICHUB_BASE_DOMAIN": "example.de",
            "STATICHUB_ADMIN_HOST": "portal.test.de",
            "STATICHUB_API_HOST": "",
        }
    ) == ("portal.test.de", "api.example.de", "preview.example.de")
    with pytest.raises(ImproperlyConfigured):
        platform_hosts({"STATICHUB_ADMIN_HOST": "abc.preview.example.net"})
