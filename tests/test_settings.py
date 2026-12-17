"""Tests für die Produktions-Einstellungen."""

import importlib

import pytest


def test_prod_settings_are_hardened(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DJANGO_SSL_REDIRECT", "true")
    prod = importlib.reload(importlib.import_module("config.settings.prod"))
    assert prod.DEBUG is False
    assert prod.SECURE_SSL_REDIRECT is True
    assert prod.SESSION_COOKIE_SECURE is True
    assert prod.SECURE_HSTS_SECONDS >= 31536000
