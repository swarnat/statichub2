"""Portalseite der Auslieferungsknoten."""

from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from apps.nodes.models import Node

User = get_user_model()


@pytest.fixture(autouse=True)
def enabled(settings: Any, db: None) -> None:
    settings.NODES_ENABLED = True


def test_only_admins(client: Client) -> None:
    node, _ = Node.issue("fra-1")
    assert client.get("/nodes/").status_code == 302
    client.force_login(User.objects.create_user("anna"))
    assert client.get("/nodes/").status_code == 403
    assert client.post("/nodes/", {"name": "x"}).status_code == 403
    assert client.post(f"/nodes/{node.pk}/revoke/").status_code == 403
    assert Node.objects.get().is_active


def test_create_shows_token_once_and_revoke(admin_client: Client) -> None:
    assert "/nodes/" in admin_client.get("/").content.decode()
    response = admin_client.post("/nodes/", {"name": "fra-1"}, headers={"HX-Request": "true"})
    page = response.content.decode()
    token = page.split('class="token">')[1].split("<")[0]
    assert "<html" not in page
    assert response.headers["Cache-Control"] == "no-store"
    node = Node.authenticate(token)
    assert node is not None
    again = admin_client.get("/nodes/").content.decode()
    assert token not in again
    assert "noch nie verbunden" in again
    assert admin_client.post("/nodes/", {"name": ""}).status_code == 200
    assert admin_client.post(f"/nodes/{node.pk}/revoke/").status_code == 302
    assert Node.authenticate(token) is None
    node.refresh_from_db()
    node.revoke()  # wiederholtes Widerrufen ändert nichts
    hx = admin_client.post(f"/nodes/{node.pk}/revoke/", headers={"HX-Request": "true"})
    assert "widerrufen" in hx.content.decode()


def test_hidden_when_disabled(admin_client: Client, settings: Any) -> None:
    settings.NODES_ENABLED = False
    assert admin_client.get("/nodes/").status_code == 404
    assert "/nodes/" not in admin_client.get("/").content.decode()
