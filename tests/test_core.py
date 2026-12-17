"""Tests für technische Endpunkte."""

import pytest
from django.test import Client


@pytest.mark.django_db
def test_health_ok(client: Client) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.django_db
def test_admin_login_page(client: Client) -> None:
    assert client.get("/admin/login/").status_code == 200
