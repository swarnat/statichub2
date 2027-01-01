"""Vorschau-Modi ohne Produktionsaktionen und der Import einer routes.yaml."""

import io
import json
import smtplib
from datetime import timedelta
from typing import Any

import pytest
from django.core.exceptions import PermissionDenied
from django.test import Client

from apps.domains.models import DeployToken, Domain, DomainMembership
from apps.functions import routes, services, ssrf
from apps.functions.models import DeliveryProfile, FunctionAudit, FunctionEndpoint, MailJob
from apps.functions.secrets import set_secret
from apps.previews.services import create_link
from apps.releases.services import UploadMeta, accept_upload
from tests.previews.helpers import basic
from tests.releases.helpers import make_zip

from .conftest import GOOD, MAIL_CONFIG, deploy, mail_endpoint


@pytest.fixture
def approval(db: None, admin_user: Any) -> Domain:
    domain = Domain.objects.create(hostname="appr.example.de", mode=Domain.Mode.APPROVAL)
    DomainMembership.objects.create(
        user=admin_user, domain=domain, can_configure_functions=True, can_review=True
    )
    return domain


def host(domain: Domain) -> dict[str, str]:
    return {"Host": domain.draft_hostname}


def preview_client(approval: Domain, user: Any) -> Client:
    client = Client()
    _link, plaintext = create_link(user, approval, "t", timedelta(hours=1))
    client.defaults["HTTP_AUTHORIZATION"] = basic(plaintext)
    return client


def post(client: Client, approval: Domain, path: str, data: Any, **extra: str) -> Any:
    headers = {**host(approval), "Origin": f"https://{approval.draft_hostname}", **extra}
    return client.post(path, json.dumps(data), content_type="application/json", headers=headers)


def test_preview_form_test_sends_no_production_mail(
    approval: Domain, admin_user: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbid(*_a: Any, **_k: Any) -> None:
        raise AssertionError("In der Vorschau darf nichts versendet werden")

    monkeypatch.setattr(smtplib, "SMTP", forbid)
    mail_endpoint(admin_user, approval)
    deploy(approval)
    client = preview_client(approval, admin_user)
    response = post(client, approval, "/api/contact", GOOD)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "simulated"
    assert "keine E-Mail" in body["note"]
    assert body["message"]["to"] == ["info@shop.example.de"]
    job = MailJob.objects.get()
    assert (job.status, job.environment) == ("simulated", "preview")
    from apps.functions.worker import run_next_job  # noqa: PLC0415

    assert run_next_job() is False  # der Worker fasst Simulationen nie an
    assert response["X-Robots-Tag"] == "noindex, nofollow"


def test_live_preview_form_sends_no_production_mail(
    domain: Domain, admin_user: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbid(*_a: Any, **_k: Any) -> None:
        raise AssertionError("In der Vorschau darf nichts versendet werden")

    monkeypatch.setattr(smtplib, "SMTP", forbid)
    mail_endpoint(admin_user, domain)
    deploy(domain)  # Direktmodus: sofort live
    host_name = domain.live_preview_hostname
    response = preview_client(domain, admin_user).post(
        "/api/contact",
        json.dumps(GOOD),
        content_type="application/json",
        headers={"Host": host_name, "Origin": f"https://{host_name}"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "simulated"
    job = MailJob.objects.get()
    assert (job.status, job.environment) == ("simulated", "preview")


def test_preview_api_requires_a_share_link_and_own_origin(
    approval: Domain, admin_user: Any
) -> None:
    mail_endpoint(admin_user, approval)
    deploy(approval)
    anonymous = Client()
    assert post(anonymous, approval, "/api/contact", GOOD).status_code == 401
    client = preview_client(approval, admin_user)
    forged = client.post(
        "/api/contact",
        "{}",
        content_type="application/json",
        headers={**host(approval), "Origin": "https://evil.example"},
    )
    assert forged.status_code == 403
    assert not MailJob.objects.exists()
    assert client.get("/api/unbekannt", headers=host(approval)).status_code == 404


def test_preview_uses_the_drafts_configuration(approval: Domain, admin_user: Any) -> None:
    deploy(approval)  # Draft ohne Endpunkte
    mail_endpoint(admin_user, approval)  # später konfiguriert: gehört nicht zum Draft
    client = preview_client(approval, admin_user)
    assert post(client, approval, "/api/contact", GOOD).status_code == 404


def _http_config(**extra: Any) -> dict[str, Any]:
    return {
        "url": "https://api.example.org/p",
        "fields": ["preis"],
        "token_secret": "API_TOKEN",
        **extra,
    }


def test_preview_http_read_uses_fixed_response_without_network(
    approval: Domain, admin_user: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbid(*_a: Any, **_k: Any) -> None:
        raise AssertionError("kein Netzzugriff in der Vorschau")

    monkeypatch.setattr(ssrf, "fetch", forbid)
    monkeypatch.setattr("apps.functions.types.http_read.fetch", forbid)
    services.save_endpoint(
        admin_user,
        approval,
        method="GET",
        path="/api/preise",
        function="http_read.v1",
        access="public",
        config=_http_config(preview_response={"preis": 5, "geheim": 1}),
    )
    deploy(approval)
    client = preview_client(approval, admin_user)
    response = client.get("/api/preise", headers=host(approval))
    assert response.status_code == 200
    assert response.json() == {"preis": 5}


def test_preview_http_read_test_service_never_gets_the_production_token(
    approval: Domain, admin_user: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_fetch(url: str, **kwargs: Any) -> ssrf.FetchResult:
        seen.update(url=url, **kwargs)
        return ssrf.FetchResult(200, b'{"preis": 7}')

    monkeypatch.setattr("apps.functions.types.http_read.fetch", fake_fetch)
    set_secret(admin_user, approval, "production", "API_TOKEN", "prod-token")
    services.save_endpoint(
        admin_user,
        approval,
        method="GET",
        path="/api/preise",
        function="http_read.v1",
        access="public",
        config=_http_config(preview_url="https://test.example.org/p"),
    )
    deploy(approval)
    client = preview_client(approval, admin_user)
    response = client.get("/api/preise", headers=host(approval))
    assert response.json() == {"preis": 7}
    assert seen["url"] == "https://test.example.org/p"
    assert seen["headers"] == {}


def test_preview_http_read_without_any_preview_setup_is_a_clear_error(
    approval: Domain, admin_user: Any
) -> None:
    services.save_endpoint(
        admin_user,
        approval,
        method="GET",
        path="/api/preise",
        function="http_read.v1",
        access="public",
        config=_http_config(),
    )
    deploy(approval)
    client = preview_client(approval, admin_user)
    response = client.get("/api/preise", headers=host(approval))
    assert response.status_code == 503
    assert "Vorschau" in response.json()["message"]


ROUTES = """
version: 1
profiles:
  kontakt:
    sender: noreply@shop.example.de
    recipients: [info@shop.example.de]
endpoints:
  - path: /api/contact
    method: POST
    function: send_mail.v1
    rate_limit_per_minute: 5
    config:
      profile: kontakt
      subject: Kontaktformular
      fields: [name, email, message]
      required_fields: [email, message]
      reply_to_field: email
"""


def test_routes_import_applies_validated_configuration(domain: Domain, admin_user: Any) -> None:
    result = routes.import_routes(admin_user, domain, ROUTES)
    assert result == {"profiles": 1, "endpoints": 1}
    endpoint = FunctionEndpoint.objects.get()
    assert (endpoint.path, endpoint.rate_limit_per_minute, endpoint.access) == (
        "/api/contact",
        5,
        "same_origin",
    )
    assert DeliveryProfile.objects.get().name == "kontakt"
    assert FunctionAudit.objects.filter(action="endpoint_created").exists()
    routes.import_routes(admin_user, domain, ROUTES)  # idempotent
    assert FunctionEndpoint.objects.count() == 1


def test_routes_import_is_all_or_nothing(domain: Domain, admin_user: Any) -> None:
    bad = (
        ROUTES
        + "  - {path: /api/zwei, method: POST, function: send_mail.v1, config: {profile: x}}\n"
    )
    with pytest.raises(services.ConfigurationError):
        routes.import_routes(admin_user, domain, bad)
    assert not FunctionEndpoint.objects.exists()
    assert not DeliveryProfile.objects.exists()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a: [", "kein gültiges YAML"),
        ("[1, 2]", "Objekt"),
        ("version: 2", "version: 1"),
        ("secrets: {A: b}", "Unbekannte Schlüssel: secrets"),
        ("profiles: [x]", "Objekt, endpoints eine Liste"),
        ("profiles: {a: 5}", "Muss ein Objekt"),
        ("profiles: {a: {passwort: x}}", "Unbekannte Schlüssel passwort"),
        (
            "endpoints: [{path: /api/x, method: POST, function: send_mail.v1, config: {}, token: x}]",
            "Unbekannte Schlüssel token",
        ),
        ("endpoints: [5]", "Muss ein Objekt"),
        (
            "endpoints: [{path: /api/x, method: POST, function: nope.v1}]",
            "Unbekannter Funktionstyp",
        ),
        ("x: " + "a" * 70000, "zu groß"),
        ("!!python/object/apply:os.system ['echo x']", "kein gültiges YAML"),
    ],
)
def test_routes_import_rejects_invalid_input(
    domain: Domain, admin_user: Any, text: str, message: str
) -> None:
    with pytest.raises(services.ConfigurationError, match=message):
        routes.import_routes(admin_user, domain, text)
    assert not FunctionEndpoint.objects.exists()


def test_routes_import_needs_the_functions_right(domain: Domain, plain_user: Any) -> None:
    with pytest.raises(PermissionDenied):
        routes.import_routes(plain_user, domain, ROUTES)
    assert not FunctionEndpoint.objects.exists()


def test_ci_token_upload_never_evaluates_routes_yaml(domain: Domain) -> None:
    token, _ = DeployToken.issue(domain, "ci")
    data = make_zip({"index.html": b"x", "routes.yaml": ROUTES.encode()})
    accept_upload(token, io.BytesIO(data), UploadMeta())
    assert not FunctionEndpoint.objects.exists()
    assert not DeliveryProfile.objects.exists()


def test_shared_mail_config_constant_is_valid(domain: Domain, admin_user: Any) -> None:
    mail_endpoint(admin_user, domain)
    assert FunctionEndpoint.objects.get().config["fields"] == MAIL_CONFIG["fields"]
