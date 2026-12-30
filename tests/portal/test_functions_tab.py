"""Portal: Tab "Funktionen" mit Rechten, Secrets ohne Wertausgabe und Rollback-Hinweis."""

import uuid
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from apps.domains.models import Domain, DomainMembership
from apps.functions import services
from apps.functions.models import DeliveryProfile, FunctionAudit, FunctionEndpoint, Secret
from apps.functions.secrets import set_secret
from tests.functions.conftest import (  # noqa: F401 (Fixtures wiederverwendet)
    MAIL_CONFIG,
    admin_user,
    deploy,
    domain,
    function_settings,
    plain_user,
)

User = get_user_model()
HX = {"HX-Request": "true"}


def url(domain: Domain, suffix: str = "") -> str:
    return f"/domains/{domain.uuid}/functions/{suffix}"


@pytest.fixture
def client(admin_user: Any) -> Client:
    c = Client()
    c.force_login(admin_user)
    return c


@pytest.fixture
def other_client(plain_user: Any) -> Client:
    c = Client()
    c.force_login(plain_user)
    return c


def test_tab_visibility_and_access(domain: Domain, client: Client, other_client: Client) -> None:
    assert "Funktionen" in client.get(f"/domains/{domain.uuid}/").content.decode()
    assert "Funktionen" not in other_client.get(f"/domains/{domain.uuid}/").content.decode()
    assert client.get(url(domain)).status_code == 200
    assert other_client.get(url(domain)).status_code == 403
    for suffix in ("endpoints/", "profiles/", "secrets/", "routes/"):
        assert other_client.post(url(domain, suffix), {}).status_code == 403
    assert Client().get(url(domain)).status_code == 302  # nicht angemeldet


def test_endpoint_profile_flow_and_validation_messages(domain: Domain, client: Client) -> None:
    profile = client.post(
        url(domain, "profiles/"),
        {
            "name": "kontakt",
            "sender": "noreply@shop.example.de",
            "recipients": "a@b.de, c@d.de\ne@f.de",
            "enabled": "on",
        },
        headers=HX,
    )
    assert profile.status_code == 200
    assert DeliveryProfile.objects.get().recipients == ["a@b.de", "c@d.de", "e@f.de"]
    bad_profile = client.post(
        url(domain, "profiles/"),
        {"name": "x", "sender": "kaputt", "recipients": "a@b.de"},
        follow=True,
    )
    assert "ungültig" in bad_profile.content.decode()
    page = client.get(url(domain, "?new=send_mail.v1"), headers=HX).content.decode()
    assert "Betreff" in page
    assert "Abfrageparameter" not in page
    data = {
        "function": "send_mail.v1",
        "path": "/api/contact",
        "access": "same_origin",
        "rate_limit": "5",
        "max_body": "2000",
        "enabled": "on",
        "profile": "kontakt",
        "subject": "Anfrage",
        "fields": "email, name",
        "reply_to_field": "email",
    }
    ok = client.post(url(domain, "endpoints/"), data, headers=HX)
    assert "wirkt mit der nächsten Revision" in ok.content.decode()
    endpoint = FunctionEndpoint.objects.get()
    assert (endpoint.rate_limit_per_minute, endpoint.max_body_bytes) == (5, 2000)
    assert endpoint.path.startswith("/api/")
    assert uuid.UUID(endpoint.path[5:]).version == 4
    edit = client.get(url(domain, f"?edit={endpoint.pk}")).content.decode()
    assert "email, name" in edit
    data["endpoint"] = str(endpoint.pk)
    bad = client.post(
        url(domain, "endpoints/"), dict(data, required_fields="unbekannt"), headers=HX
    )
    assert "Pflichtfelder" in bad.content.decode()
    assert "Anfrage" in bad.content.decode()
    client.post(url(domain, "endpoints/"), dict(data, subject="Neu"))
    assert FunctionEndpoint.objects.get().config["subject"] == "Neu"
    page = client.get(url(domain)).content.decode()
    assert endpoint.path in page
    assert "kontakt" in page
    assert (
        client.post(url(domain, f"endpoints/{endpoint.pk}/delete/"), headers=HX).status_code == 200
    )
    assert not FunctionEndpoint.objects.exists()
    pk = DeliveryProfile.objects.get().pk
    client.post(url(domain, f"profiles/{pk}/delete/"))  # Non-HTMX: Redirect
    assert not DeliveryProfile.objects.exists()


def test_secret_values_are_never_rendered(domain: Domain, client: Client) -> None:
    response = client.post(
        url(domain, "secrets/"),
        {"name": "API_TOKEN", "environment": "production", "value": "super-geheimer-wert"},
        headers=HX,
    )
    assert response.status_code == 200
    assert response["Cache-Control"] == "no-store"
    assert "super-geheimer-wert" not in response.content.decode()
    page = client.get(url(domain))
    assert "super-geheimer-wert" not in page.content.decode()
    assert "API_TOKEN" in page.content.decode()
    assert page["Cache-Control"] == "no-store"
    secret = Secret.objects.get()
    assert "super-geheimer-wert" not in secret.ciphertext
    assert "super-geheimer-wert" not in " ".join(
        FunctionAudit.objects.values_list("target", flat=True)
    )
    client.post(url(domain, f"secrets/{secret.pk}/toggle/"), headers=HX)
    secret.refresh_from_db()
    assert not secret.enabled
    again = client.post(url(domain, f"secrets/{secret.pk}/toggle/"), headers=HX)
    secret.refresh_from_db()
    assert secret.enabled
    assert "aktiviert" in again.content.decode()
    invalid = client.post(
        url(domain, "secrets/"),
        {"name": "1bad", "environment": "production", "value": "x"},
        follow=True,
    )
    assert "darf nur Buchstaben" in invalid.content.decode()
    client.post(url(domain, f"secrets/{secret.pk}/delete/"), headers=HX)
    assert not Secret.objects.exists()


def test_secret_actions_are_scoped_to_the_domain(
    domain: Domain, client: Client, admin_user: Any
) -> None:
    foreign = Domain.objects.create(hostname="other.example.de")
    DomainMembership.objects.create(user=admin_user, domain=foreign, can_configure_functions=True)
    secret = set_secret(admin_user, foreign, "production", "X", "wert")
    assert client.post(url(domain, f"secrets/{secret.pk}/delete/")).status_code == 404
    assert client.post(url(domain, f"secrets/{secret.pk}/toggle/")).status_code == 404
    assert Secret.objects.filter(pk=secret.pk).exists()
    endpoint = services.save_endpoint(
        admin_user,
        foreign,
        method="POST",
        path="/api/a",
        function="send_mail.v1",
        config=MAIL_CONFIG,
    )
    assert client.post(url(domain, f"endpoints/{endpoint.pk}/delete/")).status_code == 404
    assert FunctionEndpoint.objects.filter(pk=endpoint.pk).exists()


def test_routes_import_via_portal(domain: Domain, client: Client) -> None:
    text = "profiles:\n  k: {sender: a@b.de, recipients: [c@d.de]}\n"
    ok = client.post(url(domain, "routes/"), {"routes": text}, headers=HX)
    assert "1 Profil(e) importiert" in ok.content.decode()
    bad = client.post(url(domain, "routes/"), {"routes": "secrets: {A: b}"}, headers=HX)
    assert "Unbekannte Schlüssel" in bad.content.decode()
    assert not Secret.objects.exists()


def test_rollback_with_missing_prerequisites_asks_for_confirmation(
    domain: Domain, client: Client, admin_user: Any
) -> None:
    set_secret(admin_user, domain, "production", "API_TOKEN", "x")
    services.save_endpoint(
        admin_user,
        domain,
        method="GET",
        path="/api/p",
        function="http_read.v1",
        config={"url": "https://api.example.org/p", "fields": ["a"], "token_secret": "API_TOKEN"},
    )
    old = deploy(domain)
    services.delete_endpoint(admin_user, domain.endpoints.get())
    deploy(domain)
    Secret.objects.all().delete()
    refused = client.post(f"/domains/{domain.uuid}/revisions/{old.uuid}/rollback/", headers=HX)
    html = refused.content.decode()
    assert "API_TOKEN" in html
    assert "Fehlende Voraussetzungen ignorieren" in html
    domain.refresh_from_db()
    assert domain.live_revision != old
    forced = client.post(
        f"/domains/{domain.uuid}/revisions/{old.uuid}/rollback/", {"allow_missing": "1"}, headers=HX
    )
    assert forced.status_code == 200
    domain.refresh_from_db()
    assert domain.live_revision == old


def test_http_wizard(domain: Domain, client: Client, admin_user: Any) -> None:
    set_secret(admin_user, domain, "production", "TOKEN", "hidden-value")
    html = client.get(url(domain, "?new=http_read.v1")).content.decode()
    assert "Abfrageparameter" in html
    assert "Betreff" not in html
    assert "hidden-value" not in html
    data = {
        "function": "http_read.v1",
        "access": "public",
        "rate_limit": "10",
        "max_body": "65536",
        "fields": "preis, name",
        "url": "https://api.example.org/data",
        "token_secret": "TOKEN",
        "params": "lang=de",
        "preview_response": '{"preis":0}',
        "timeout_seconds": "3",
    }
    bad = client.post(url(domain, "endpoints/"), dict(data, params="lang"))
    assert "Je Zeile" in bad.content.decode()
    for _ in range(2):
        assert client.post(url(domain, "endpoints/"), data).status_code == 302
    first, second = domain.endpoints.all()
    assert first.path != second.path
    assert first.method == "GET"
    assert first.config["preview_response"] == {"preis": 0}
    assert first.config["params"] == {"lang": "de"}
    assert first.config["timeout_seconds"] == 3
    assert "lang=de" in client.get(url(domain, f"?edit={first.pk}")).content.decode()
    other = Domain.objects.create(hostname="another.example.org")
    DomainMembership.objects.create(user=admin_user, domain=other, can_configure_functions=True)
    assert client.post(url(other, "endpoints/"), dict(data, endpoint=first.pk)).status_code == 404


def test_smtp_provider(
    domain: Domain, client: Client, other_client: Client, admin_user: Any, settings: Any
) -> None:
    data = {
        "name": "shop",
        "host": "smtp.example.org",
        "port": "587",
        "username": "smtp-user",
        "password": "private-value",
    }
    address = url(domain, "providers/")
    assert other_client.post(address, data).status_code == 403
    for invalid in ({"host": "localhost"}, {"port": "25"}, {"username": "ü"}):
        response = client.post(address, {**data, **invalid}, headers=HX)
        assert "private-value" not in response.content.decode()
        assert not domain.smtp_providers.exists()
    response = client.post(address, data, headers=HX)
    provider = domain.smtp_providers.get()
    assert "private-value" not in response.content.decode()
    assert "smtp-user" not in response.content.decode()
    assert "smtp.example.org" not in provider.ciphertext
    assert "private-value" not in provider.ciphertext
    assert "private-value" not in str(list(FunctionAudit.objects.values()))
    profile = {
        "name": "kontakt",
        "provider": provider.pk,
        "sender": "x@example.org",
        "recipients": "y@example.org",
        "enabled": "on",
    }
    other = Domain.objects.create(hostname="another.example.org")
    DomainMembership.objects.create(user=admin_user, domain=other, can_configure_functions=True)
    assert client.post(url(other, "profiles/"), profile).status_code == 404
    assert client.post(url(other, f"providers/{provider.pk}/toggle/")).status_code == 404
    assert client.post(url(domain, "profiles/"), profile).status_code == 302
    assert domain.delivery_profiles.get().provider == provider
    client.post(
        url(domain, "routes/"),
        {"routes": "profiles:\n  kontakt: {sender: a@b.de, recipients: [c@d.de]}"},
    )
    assert domain.delivery_profiles.get().provider == provider
    client.post(url(domain, f"providers/{provider.pk}/toggle/"))
    assert not domain.smtp_providers.get().enabled
    client.post(address, dict(data, password="rotated"))
    assert domain.smtp_providers.get().ciphertext != provider.ciphertext
    settings.SECRETS_KEY = ""
    assert "SECRETS_KEY" in client.post(address, data, headers=HX).content.decode()
