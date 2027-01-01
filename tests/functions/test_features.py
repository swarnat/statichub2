"""Profile steuern Portal, Routen, Hintergrundarbeit und die Freigabe gemeinsam."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django.urls import reverse

from apps.domains.models import Domain
from apps.ops.caddy import render_caddyfile
from apps.releases import refresh, services, sources
from apps.releases.errors import InvalidArchiveError
from apps.releases.management.commands import run_deployment_worker as worker
from apps.reviews.models import ReviewJob
from config.features import Features, features

from .conftest import GOOD, call, deploy, mail_endpoint

MINIMAL = features(slim=True, profiles="", workers="deployment,purge")


def test_profiles():
    assert features(slim=False, profiles=None, workers="") == Features(True, True, True, True)
    assert features(slim=False, profiles="", workers="") == Features(False, False, False, False)
    assert features(slim=False, profiles="review,funktionen", workers="") == Features(
        True, False, False, True
    )
    assert features(slim=False, profiles="editor,statistik", workers="") == Features(
        False, True, True, False
    )
    assert features(slim=False, profiles="hugo", workers="") == Features(
        False, False, False, False, hugo=True
    )
    assert (
        features(slim=True, profiles="review,editor,funktionen,hugo", workers="deployment,purge")
        == MINIMAL
    )
    assert features(slim=True, profiles="statistik", workers="deployment,functions") == Features(
        False, False, True, True
    )
    for profiles, workers in [("typo", "deployment"), ("", "functions"), ("", "deployment,review")]:
        with pytest.raises(ImproperlyConfigured):
            features(slim=True, profiles=profiles, workers=workers)


def test_portal_and_api(settings, domain, admin_user, admin_client):
    admin_client.force_login(User.objects.create_superuser("root"))
    mail_endpoint(admin_user, domain)
    deploy(domain)
    domain.loglynx_enabled = True
    domain.save(update_fields=["loglynx_enabled"])
    settings.FEATURES = MINIMAL
    root = f"/domains/{domain.uuid}/"
    html = admin_client.get(root).content.decode()
    assert "Vorschau und Freigabe" in html
    for name in ("review", "editor", "functions", "sources", "stats"):
        url = reverse(f"portal:{name}", args=[domain.uuid])
        assert url not in html
        assert admin_client.get(url).status_code == 404
    assert admin_client.post(root + "review/start/").status_code == 404
    assert call(domain=domain, data=GOOD).status_code == 404
    assert (
        admin_client.get("/api/contact", headers={"Host": domain.draft_hostname}).status_code == 404
    )
    assert b"loglynx_enabled" not in admin_client.get(root + "settings/").content
    assert b"can_configure_functions" not in admin_client.get(root + "members/").content
    assert b"KI-Editor" not in admin_client.get("/admin/").content
    member = domain.memberships.get(user=admin_user)
    url = reverse("portal:member_update", args=[domain.uuid, member.pk])
    admin_client.post(url, {f"m{member.pk}-can_edit_source": "on"})
    member.refresh_from_db()
    assert member.can_configure_functions
    assert not member.can_edit_source
    assert not member.can_review
    admin_client.post(root + "settings/", {"mode": "approval"})
    domain.refresh_from_db()
    assert domain.loglynx_enabled
    assert domain.mode == Domain.Mode.APPROVAL
    assert "output file" not in render_caddyfile()
    assert "internal/functions" not in render_caddyfile()
    settings.FEATURES = features(slim=True, profiles="statistik", workers="deployment,functions")
    assert "output file" in render_caddyfile()
    assert "internal/functions" in render_caddyfile()
    assert b"Funktionen" in admin_client.get(root).content


def test_manual_approval(settings, domain, admin_user, django_capture_on_commit_callbacks):
    settings.REVIEW_GATE_ENABLED = True
    settings.FEATURES = features(slim=False, profiles="funktionen", workers="")
    mail_endpoint(admin_user, domain)
    domain.mode = Domain.Mode.APPROVAL
    domain.save()
    old_draft = deploy(domain)
    settings.FEATURES = MINIMAL
    assert "deaktivierte Funktionen" in services.review_blockers(domain, old_draft, None)[0]
    with django_capture_on_commit_callbacks(execute=True):
        draft = deploy(domain)
    assert not draft.config_snapshot
    assert not ReviewJob.objects.exists()
    settings.FEATURES = features(slim=False, profiles="review", workers="")
    assert services.review_blockers(domain, draft, None)
    settings.FEATURES = MINIMAL
    services.approve_draft(admin_user, domain, draft, None)
    domain.refresh_from_db()
    assert domain.live_revision == draft


def test_no_sources(settings, domain):
    settings.FEATURES = MINIMAL
    assert not refresh.run_due()
    root = Path("examples/gottesdienste")
    with pytest.raises(InvalidArchiveError, match="deaktiviert"):
        sources.prepare(domain, root)


def test_daily_purge(settings, monkeypatch):
    settings.FEATURES = MINIMAL
    purge = Mock()
    monkeypatch.setattr(worker, "purge", purge)
    monkeypatch.setattr(worker, "close_old_connections", Mock())
    monkeypatch.setattr(worker, "run_next", Mock(side_effect=[True, StopIteration]))
    command = worker.Command()
    with pytest.raises(StopIteration):
        command.handle()
    purge.assert_called_once_with(30)
