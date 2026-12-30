"""Konfigurationsänderungen ohne erneuten Upload, mit und ohne Freigabe."""

from typing import Any
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.domains.models import Domain, DomainMembership
from apps.functions import services
from apps.functions.models import MailJob
from apps.releases import storage
from apps.releases.models import ReleaseEvent
from apps.releases.services import approve_draft, rollback_revision
from apps.reviews.models import ReviewJob

from .conftest import GOOD, call, deploy, mail_endpoint

HX = {"HX-Request": "true"}


@pytest.fixture
def portal(client: Client, admin_user: User) -> Client:
    client.force_login(admin_user)
    return client


def tab(domain: Domain) -> str:
    return f"/domains/{domain.uuid}/functions/"


def stamp(portal: Client, domain: Domain) -> dict[str, str]:
    response = portal.get(tab(domain))
    plan = response.context["config_plan"]
    assert plan.changed
    assert "Konfiguration übernehmen" in response.content.decode()
    return {"stamp": plan.stamp}


def test_direct_revision_and_rollback(domain: Domain, admin_user: User, portal: Client) -> None:
    mail_endpoint(admin_user, domain)
    base = deploy(domain)
    assert "Konfiguration übernehmen" not in portal.get(tab(domain)).content.decode()
    services.save_profile(
        admin_user, domain, name="kontakt", sender="a@example.org", recipients=["neu@example.org"]
    )
    assert "Geändert · Zustellprofil kontakt" in portal.get(tab(domain)).content.decode()
    data = stamp(portal, domain)
    response = portal.post(tab(domain) + "apply/", data, headers=HX)
    assert "Revision 2 ist live" in response.content.decode()
    assert b"<html" not in response.content
    domain.refresh_from_db()
    new = domain.live_revision
    assert new is not None
    assert new.configured_from == base
    assert new.uploaded_by_token is None
    assert new.idempotency_key is None
    assert storage.read_live_pointer(domain.uuid) == new.uuid
    assert storage.live_path(domain.uuid).samefile(storage.revision_path(domain.uuid, base.uuid))
    assert new.report.data == base.report.data
    assert new.events.get().action == ReleaseEvent.Action.CONFIG_LIVE
    assert new.events.get().actor_user == admin_user
    assert call(domain=domain, data=GOOD).status_code == 202
    assert MailJob.objects.get().message["to"] == ["neu@example.org"]
    again = portal.post(tab(domain) + "apply/", data, follow=True)
    assert "bereits übernommen" in again.content.decode()
    assert domain.revisions.count() == 2
    rollback_revision(admin_user, domain, base)
    assert call(domain=domain, data=GOOD).status_code == 202
    assert MailJob.objects.latest("pk").message["to"] == ["info@shop.example.de"]
    rollback_revision(admin_user, domain, new)
    assert storage.read_live_pointer(domain.uuid) == new.uuid


@pytest.mark.parametrize("existing", ["live", "draft", "both"])
def test_approval_preserves_active_files(
    domain: Domain,
    admin_user: User,
    portal: Client,
    existing: str,
    django_capture_on_commit_callbacks: Any,
) -> None:
    live = deploy(domain) if existing != "draft" else None
    Domain.objects.filter(pk=domain.pk).update(mode=Domain.Mode.APPROVAL)
    draft = deploy(domain, {"index.html": b"Entwurf"}) if existing != "live" else None
    base = draft or live
    assert base is not None
    mail_endpoint(admin_user, domain)
    data = stamp(portal, domain)
    with django_capture_on_commit_callbacks(execute=True):
        response = portal.post(tab(domain) + "apply/", data, follow=True)
    assert "steht zur Prüfung bereit" in response.content.decode()
    domain.refresh_from_db()
    new = domain.draft_revision
    assert new is not None
    assert new.configured_from == base
    assert new.artifact_hash == base.artifact_hash
    assert new.events.get().actor_user == admin_user
    assert new.events.get().action == ReleaseEvent.Action.CONFIG_DRAFT
    assert ReviewJob.objects.filter(draft=new, baseline=live).exists()
    assert domain.live_revision == live
    assert storage.read_live_pointer(domain.uuid) == (live.uuid if live else None)
    approve_draft(admin_user, domain, new, live)
    assert storage.read_live_pointer(domain.uuid) == new.uuid
    assert call(domain=domain, data=GOOD).status_code == 202


def test_permissions_and_no_base(
    domain: Domain, portal: Client, admin_user: User, plain_user: User, client: Client
) -> None:
    path = tab(domain) + "apply/"
    assert portal.get(path).status_code == 405
    assert "zuerst eine Website" in portal.post(path, headers=HX).content.decode()
    deploy(domain)
    mail_endpoint(admin_user, domain)
    data = stamp(portal, domain)
    protected = Client(enforce_csrf_checks=True)
    protected.force_login(admin_user)
    assert protected.post(path, data).status_code == 403
    client.force_login(plain_user)
    assert client.post(path, data).status_code == 403
    DomainMembership.objects.filter(user=plain_user).update(
        can_review=False, can_configure_functions=True
    )
    assert client.post(path, data).status_code == 403
    assert "Freigaberecht erforderlich" in client.get(tab(domain)).content.decode()
    assert domain.revisions.count() == 1
    Domain.objects.filter(pk=domain.pk).update(mode=Domain.Mode.APPROVAL)
    assert client.post(path, stamp(client, domain)).status_code == 302
    domain.refresh_from_db()
    assert domain.draft_revision_id is not None
    assert domain.live_revision_id != domain.draft_revision_id


def test_stale_and_invalid_changes(domain: Domain, admin_user: User, portal: Client) -> None:
    base = deploy(domain)
    path = tab(domain) + "apply/"
    mail_endpoint(admin_user, domain)
    data = stamp(portal, domain)
    services.delete_profile(admin_user, domain.delivery_profiles.get())
    assert "erneut prüfen" in portal.post(path, data, headers=HX).content.decode()
    assert "Zustellprofil 'kontakt' fehlt" in portal.post(
        path, stamp(portal, domain), follow=True
    ).content.decode().replace("&#x27;", "'")
    assert storage.read_live_pointer(domain.uuid) == base.uuid
    assert domain.revisions.count() == 1
    mail_endpoint(admin_user, domain)
    data = stamp(portal, domain)
    deploy(domain)
    assert "bereits übernommen" in portal.post(path, data, headers=HX).content.decode()
    services.delete_endpoint(admin_user, domain.endpoints.get())
    assert "erneut prüfen" in portal.post(path, data, headers=HX).content.decode()
    assert domain.revisions.count() == 2


def test_missing_storage(domain: Domain, portal: Client, admin_user: User) -> None:
    base = deploy(domain)
    mail_endpoint(admin_user, domain)
    path = tab(domain) + "apply/"
    data = stamp(portal, domain)
    with patch.object(storage, "link_revision", side_effect=OSError):
        assert "Release-Speicher" in portal.post(path, data, headers=HX).content.decode()
    artifact = storage.artifact_path(domain.uuid, base.artifact_hash)
    artifact.rename(artifact.with_suffix(".missing"))
    assert "nicht verfügbar" in portal.post(path, data, headers=HX).content.decode()
    storage.live_path(domain.uuid).unlink()
    assert "Live-Zeiger" in portal.post(path, data, headers=HX).content.decode()
    assert domain.revisions.count() == 1


def test_remove_last_endpoint(domain: Domain, portal: Client, admin_user: User) -> None:
    mail_endpoint(admin_user, domain)
    deploy(domain)
    services.delete_endpoint(admin_user, domain.endpoints.get())
    services.delete_profile(admin_user, domain.delivery_profiles.get())
    assert "Entfernt · POST /api/contact" in portal.get(tab(domain)).content.decode()
    assert portal.post(tab(domain) + "apply/", stamp(portal, domain)).status_code == 302
    assert call(domain=domain, data=GOOD).status_code == 404


def test_other_domain_cannot_supply_the_base(
    domain: Domain, portal: Client, admin_user: User
) -> None:
    other = Domain.objects.create(hostname="another.example.org")
    DomainMembership.objects.create(
        domain=other, user=admin_user, can_configure_functions=True, can_review=True
    )
    for site in (domain, other):
        deploy(site)
        mail_endpoint(admin_user, site)
    assert (
        "erneut prüfen"
        in portal.post(tab(other) + "apply/", stamp(portal, domain), headers=HX).content.decode()
    )
    assert other.revisions.count() == 1
    assert domain.revisions.count() == 1
