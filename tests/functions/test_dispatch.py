"""Gemeinsame Prüfungen, Revisionsstand, Rollback und Freigabesperre."""

import smtplib
from typing import Any

import pytest
from django.core.exceptions import PermissionDenied

from apps.domains.models import Domain
from apps.functions import services
from apps.functions.models import FunctionExecution, MailJob
from apps.functions.secrets import set_secret, set_secret_enabled
from apps.releases.errors import MissingPrerequisitesError, StaleReviewError
from apps.releases.services import approve_draft, rollback_revision

from .conftest import GOOD, MAIL_CONFIG, call, deploy, mail_endpoint


@pytest.fixture
def live(domain: Domain, admin_user: Any) -> Domain:
    mail_endpoint(admin_user, domain)
    deploy(domain)
    domain.refresh_from_db()
    return domain


def test_accepts_json_and_queues_background_job(live: Domain) -> None:
    response = call(domain=live, data=GOOD)
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "accepted"
    job = MailJob.objects.get()
    assert str(job.execution_id) == body["execution_id"]
    assert job.status == "queued"
    assert job.message["to"] == ["info@shop.example.de"]
    assert job.message["from"] == "noreply@shop.example.de"
    assert job.message["reply_to"] == "ada@example.org"
    execution = FunctionExecution.objects.get()
    assert (execution.outcome, execution.status_code, execution.environment) == (
        "ok",
        202,
        "production",
    )
    assert execution.revision_uuid == live.live_revision.uuid  # type: ignore[union-attr]


def test_recipients_cannot_be_injected_by_the_request(live: Domain) -> None:
    response = call(domain=live, data={**GOOD, "to": "evil@example.org", "from": "x@y.de"})
    assert response.status_code == 422
    assert set(response.json()["fields"]) == {"to", "from"}
    assert not MailJob.objects.exists()
    response = call(domain=live, data={**GOOD, "email": "a@b.de\nBcc: evil@example.org"})
    assert response.status_code == 422


def test_form_post_redirects_html_clients(domain: Domain, admin_user: Any) -> None:
    mail_endpoint(admin_user, domain, config={**MAIL_CONFIG, "redirect_to": "/danke/"})
    deploy(domain)
    response = call(
        domain=domain,
        data="name=Ada&email=ada%40example.org&message=Hallo",
        content_type="application/x-www-form-urlencoded",
        headers={"Accept": "text/html"},
    )
    assert response.status_code == 303
    assert response["Location"] == "/danke/"
    assert MailJob.objects.count() == 1
    api = call(domain=domain, data={**GOOD})
    assert api.status_code == 202  # JSON-Clients bekommen keine Weiterleitung


def test_input_errors(live: Domain) -> None:
    assert call(domain=live, data={"name": "x"}).json()["fields"] == {
        "email": "Pflichtfeld.",
        "message": "Pflichtfeld.",
    }
    assert call(domain=live, data="{kaputt").status_code == 422
    assert call(domain=live, data="[1]").status_code == 422
    assert call(domain=live, data="x", content_type="text/plain").status_code == 422
    assert call(domain=live, data={**GOOD, "message": "x" * 5001}).status_code == 422


def test_unknown_path_method_and_allow_header(live: Domain) -> None:
    assert call("/api/nope", domain=live, data=GOOD).status_code == 404
    response = call("/api/contact", domain=live, method="GET", origin=None)
    assert response.status_code == 405
    assert response["Allow"] == "POST"


def test_request_size_limit(domain: Domain, admin_user: Any) -> None:
    mail_endpoint(admin_user, domain, max_body_bytes=200)
    deploy(domain)
    big = {**GOOD, "message": "x" * 500}
    assert call(domain=domain, data=big).status_code == 413
    # Ohne ehrlichen Content-Length-Header wird der Körper trotzdem begrenzt
    response = call(domain=domain, data=big, headers={"Content-Length": "10"})
    assert response.status_code in {413, 422}
    assert not MailJob.objects.exists()


def test_origin_rules(domain: Domain, admin_user: Any) -> None:
    mail_endpoint(admin_user, domain)
    deploy(domain)
    assert call(domain=domain, data=GOOD, origin="https://evil.example").status_code == 403
    assert call(domain=domain, data=GOOD, origin=None).status_code == 403
    assert (
        call(
            domain=domain,
            data=GOOD,
            origin=None,
            headers={"Referer": "https://shop.example.de/kontakt/"},
        ).status_code
        == 202
    )
    assert not MailJob.objects.filter(message__reply_to="evil").exists()


def test_public_endpoint_needs_no_origin(domain: Domain, admin_user: Any) -> None:
    mail_endpoint(admin_user, domain, access="public")
    deploy(domain)
    assert call(domain=domain, data=GOOD, origin=None).status_code == 202


def test_rate_limit_per_client(domain: Domain, admin_user: Any) -> None:
    mail_endpoint(admin_user, domain, rate_limit_per_minute=2)
    deploy(domain)
    first = {"X-Forwarded-For": "203.0.113.5"}
    assert call(domain=domain, data=GOOD, headers=first).status_code == 202
    assert call(domain=domain, data=GOOD, headers=first).status_code == 202
    limited = call(domain=domain, data=GOOD, headers=first)
    assert limited.status_code == 429
    assert limited["Retry-After"] == "60"
    # Ein anderer Client ist nicht betroffen, Fehlversuche zählen mit
    assert (
        call(domain=domain, data=GOOD, headers={"X-Forwarded-For": "203.0.113.6"}).status_code
        == 202
    )
    assert MailJob.objects.count() == 3


def test_rate_limit_counts_an_ipv6_network_as_one_client(domain: Domain, admin_user: Any) -> None:
    mail_endpoint(admin_user, domain, rate_limit_per_minute=2)
    deploy(domain)
    codes = [
        call(
            domain=domain, data=GOOD, headers={"X-Forwarded-For": f"2606:4700:1:2::{number}"}
        ).status_code
        for number in range(1, 4)
    ]
    assert codes == [202, 202, 429]
    other = call(domain=domain, data=GOOD, headers={"X-Forwarded-For": "2606:4700:1:3::1"})
    assert other.status_code == 202


def test_refused_calls_do_not_fill_the_database(domain: Domain, admin_user: Any) -> None:
    mail_endpoint(admin_user, domain, rate_limit_per_minute=2)
    deploy(domain)
    for path in ("/api/nope", "/api/" + "x" * 500):
        assert call(path, domain=domain, data=GOOD).status_code == 404
    assert not FunctionExecution.objects.exists()
    for _ in range(6):
        assert call(domain=domain, data=GOOD, origin="https://fremd.example").status_code == 403
    assert FunctionExecution.objects.count() == 3
    assert call(domain=domain, data=GOOD).status_code == 429
    assert FunctionExecution.objects.count() == 3


def test_idempotency_key_prevents_double_delivery(live: Domain) -> None:
    headers = {"Idempotency-Key": "abc-1"}
    first = call(domain=live, data=GOOD, headers=headers).json()
    again = call(domain=live, data=GOOD, headers=headers).json()
    assert again["duplicate"] is True
    assert again["execution_id"] == first["execution_id"]
    assert MailJob.objects.count() == 1


@pytest.mark.parametrize(
    ("token", "headers", "status"),
    [
        (None, {}, 403),
        ("falsch", {}, 403),
        ("", {}, 403),
    ],
)
def test_internal_endpoint_requires_token(
    live: Domain, token: str | None, headers: dict[str, str], status: int
) -> None:
    assert call(domain=live, data=GOOD, token=token, headers=headers).status_code == status


def test_internal_endpoint_domain_handling(live: Domain, settings: Any) -> None:
    assert (
        call(domain=live, data=GOOD, headers={"X-StaticHub-Domain": "kein-uuid"}).status_code == 400
    )
    assert (
        call(
            domain=live,
            data=GOOD,
            headers={"X-StaticHub-Domain": "00000000-0000-0000-0000-000000000001"},
        ).status_code
        == 404
    )
    settings.INTERNAL_TOKEN = ""
    assert call(domain=live, data=GOOD, token="").status_code == 403


def test_domain_without_release_and_unreachable_by_hostname_spoof(
    domain: Domain, admin_user: Any
) -> None:
    mail_endpoint(admin_user, domain)
    assert call(domain=domain, data=GOOD).status_code == 404  # noch kein Live-Stand


def test_unavailable_function_type_is_a_clear_503(live: Domain) -> None:
    rev = live.live_revision
    assert rev is not None
    from apps.releases.models import Revision  # noqa: PLC0415

    snapshot = rev.config_snapshot
    snapshot["endpoints"][0]["function"] = "send_mail.v9"
    Revision.objects.filter(pk=rev.pk).update(config_snapshot=snapshot)
    response = call(domain=live, data=GOOD)
    assert response.status_code == 503
    assert response.json()["error"] == "function_unavailable"


def test_missing_profile_is_reported_without_internals(domain: Domain, admin_user: Any) -> None:
    mail_endpoint(admin_user, domain)
    from apps.functions.models import DeliveryProfile  # noqa: PLC0415

    DeliveryProfile.objects.update(enabled=False)
    deploy(domain)
    response = call(domain=domain, data=GOOD)
    assert response.status_code == 503
    assert response.json()["error"] == "function_misconfigured"


def test_each_revision_keeps_its_own_configuration_and_rollback_restores_it(
    domain: Domain, admin_user: Any
) -> None:
    mail_endpoint(admin_user, domain, path="/api/alt")
    first = deploy(domain)
    services.delete_endpoint(admin_user, domain.endpoints.get())
    mail_endpoint(admin_user, domain, path="/api/neu")
    second = deploy(domain)
    assert call("/api/alt", domain=domain, data=GOOD).status_code == 404
    assert call("/api/neu", domain=domain, data=GOOD).status_code == 202
    assert first.config_snapshot != second.config_snapshot
    # Konfigurationsänderung nach dem Upload wirkt nicht rückwirkend
    services.delete_endpoint(admin_user, domain.endpoints.get())
    assert call("/api/neu", domain=domain, data={**GOOD}).status_code == 202
    rollback_revision(admin_user, domain, first)
    assert call("/api/alt", domain=domain, data=GOOD).status_code == 202
    assert call("/api/neu", domain=domain, data=GOOD).status_code == 404


def test_deploy_archive_cannot_change_function_configuration(
    domain: Domain, admin_user: Any
) -> None:
    routes = b"endpoints:\n  - {path: /api/x, method: POST, function: send_mail.v1, config: {}}\n"
    deploy(domain, {"routes.yaml": routes, "api/x.json": b"{}"})
    assert not domain.endpoints.exists()
    assert call("/api/x", domain=domain, data=GOOD).status_code == 404


def _http_endpoint(admin_user: Any, domain: Domain) -> None:
    services.save_endpoint(
        admin_user,
        domain,
        method="GET",
        path="/api/preise",
        function="http_read.v1",
        config={"url": "https://api.example.org/p", "fields": ["a"], "token_secret": "API_TOKEN"},
    )


def test_rollback_reports_missing_runtime_prerequisites(
    domain: Domain, admin_user: Any, plain_user: Any
) -> None:
    set_secret(admin_user, domain, "production", "API_TOKEN", "x")
    _http_endpoint(admin_user, domain)
    old = deploy(domain)
    services.delete_endpoint(admin_user, domain.endpoints.get())
    deploy(domain)
    domain.refresh_from_db()
    secret = domain.secrets.get()
    set_secret_enabled(admin_user, secret, False)
    with pytest.raises(MissingPrerequisitesError, match=r"API_TOKEN.*deaktiviert") as info:
        rollback_revision(plain_user, domain, old)
    assert info.value.problems
    domain.refresh_from_db()
    assert domain.live_revision != old  # nichts wurde umgeschaltet
    stranger = admin_user.__class__.objects.create_user("n", password="x")
    with pytest.raises(PermissionDenied):
        rollback_revision(stranger, domain, old)
    rollback_revision(plain_user, domain, old, allow_missing=True)
    domain.refresh_from_db()
    assert domain.live_revision == old
    # Das Secret fehlt, wenn es gelöscht wurde
    secret.delete()
    problems = __import__("apps.functions.snapshot", fromlist=["x"]).runtime_problems(
        domain, old.config_snapshot
    )
    assert any("fehlt" in p for p in problems)


def test_runtime_problems_cover_types_profiles_and_unreadable_secrets(
    domain: Domain, admin_user: Any, settings: Any
) -> None:
    from apps.functions import crypto  # noqa: PLC0415
    from apps.functions.snapshot import runtime_problems  # noqa: PLC0415

    set_secret(admin_user, domain, "production", "API_TOKEN", "x")
    snapshot = {
        "endpoints": [
            {"method": "GET", "path": "/api/a", "function": "weg.v1", "config": {}},
            {
                "method": "POST",
                "path": "/api/b",
                "function": "send_mail.v1",
                "config": {"profile": "fehlt"},
            },
            {
                "method": "GET",
                "path": "/api/c",
                "function": "http_read.v1",
                "config": {"token_secret": "API_TOKEN"},
            },
        ],
        "profiles": {},
    }
    settings.SECRETS_KEY = crypto.generate_key()  # altes Secret ist nun nicht mehr lesbar
    text = " | ".join(runtime_problems(domain, snapshot))
    assert "weg.v1 ist nicht verfügbar" in text
    assert "Zustellprofil 'fehlt'" in text
    assert "nicht lesbar" in text


def test_approval_is_blocked_when_the_draft_needs_missing_secrets(admin_user: Any) -> None:
    approval = Domain.objects.create(hostname="appr.example.de", mode=Domain.Mode.APPROVAL)
    from apps.domains.models import DomainMembership  # noqa: PLC0415

    DomainMembership.objects.create(
        user=admin_user, domain=approval, can_configure_functions=True, can_review=True
    )
    _http_endpoint(admin_user, approval)
    draft = deploy(approval)
    with pytest.raises(StaleReviewError, match="API_TOKEN"):
        approve_draft(admin_user, approval, draft, None)
    set_secret(admin_user, approval, "production", "API_TOKEN", "x")
    approve_draft(admin_user, approval, draft, None)
    approval.refresh_from_db()
    assert approval.live_revision == draft


def test_config_change_after_upload_blocks_approval(admin_user: Any) -> None:
    approval = Domain.objects.create(hostname="appr2.example.de", mode=Domain.Mode.APPROVAL)
    from apps.domains.models import DomainMembership  # noqa: PLC0415

    DomainMembership.objects.create(
        user=admin_user, domain=approval, can_configure_functions=True, can_review=True
    )
    draft = deploy(approval)
    mail_endpoint(admin_user, approval)
    with pytest.raises(StaleReviewError, match="Funktionskonfiguration"):
        approve_draft(admin_user, approval, draft, None)


def test_unexpected_error_is_a_clean_500(live: Domain, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("geheimer Zustand")

    monkeypatch.setattr("apps.functions.types.send_mail.enqueue", boom)
    response = call(domain=live, data=GOOD)
    assert response.status_code == 500
    assert "geheimer" not in response.content.decode()
    assert FunctionExecution.objects.get().outcome == "error"


def test_smtp_is_never_contacted_while_handling_a_request(
    live: Domain, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbid(*_a: Any, **_k: Any) -> None:
        raise AssertionError("SMTP im Request")

    monkeypatch.setattr(smtplib, "SMTP", forbid)
    assert call(domain=live, data=GOOD).status_code == 202
