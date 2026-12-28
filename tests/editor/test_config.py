"""Domänengrenzen und Versionierung der Editor-Konfiguration."""

from importlib import import_module

import pytest
from django.apps import apps
from django.contrib.auth.models import Permission, User
from django.db import connection
from django.urls import reverse

from apps.domains.models import Domain, DomainMembership
from apps.domains.permissions import DomainPermission, has_domain_permission
from apps.editor.models import PromptVersion, Purpose, prompt_versions
from apps.portal.forms import MemberAddForm, MemberUpdateForm

pytestmark = pytest.mark.django_db


def test_rights_are_independent():
    user = User.objects.create_user("editor")
    site = Domain.objects.create(hostname="a.example.org")
    other = Domain.objects.create(hostname="b.example.org")
    form = MemberAddForm({"user": user.pk, "can_edit_source": "on"}, domain=site)
    assert form.is_valid()
    member = form.save()
    assert has_domain_permission(user, site, DomainPermission.EDIT_SOURCE)
    assert not has_domain_permission(user, other, DomainPermission.EDIT_SOURCE)
    assert not has_domain_permission(user, site, DomainPermission.PUBLISH_SOURCE)
    assert not has_domain_permission(user, site, DomainPermission.REVIEW)
    update = MemberUpdateForm({"can_publish_source": "on"}, instance=member)
    assert update.is_valid()
    update.save()
    assert has_domain_permission(user, site, DomainPermission.PUBLISH_SOURCE)
    assert not has_domain_permission(user, site, DomainPermission.EDIT_SOURCE)
    assert not has_domain_permission(user, site, DomainPermission.REVIEW)
    legacy = DomainMembership.objects.create(user=user, domain=other, can_review=True)
    assert not legacy.can_edit_source
    assert not legacy.can_publish_source


def test_global_and_domain_versions(admin_client, admin_user):
    site = Domain.objects.create(hostname="a.example.org")
    other = Domain.objects.create(hostname="b.example.org")
    initial = prompt_versions(site)
    assert set(initial) == set(Purpose.values)
    old = PromptVersion.objects.get(pk=initial["system"])
    url = reverse("admin:editor_promptversion_change", args=[old.pk])
    assert admin_client.get(url).status_code == 200
    data = {"purpose": "system", "text": "Preserve the layout.", "domain": site.pk}
    assert admin_client.post(url, data).status_code == 302
    local = PromptVersion.objects.get(pk=prompt_versions(site)["system"])
    assert local.author == admin_user
    assert local.text == data["text"]
    assert prompt_versions(other) == initial
    assert (
        admin_client.post(url, {**data, "domain": "", "text": "Respect the style."}).status_code
        == 302
    )
    assert prompt_versions(site)["system"] == local.pk
    assert prompt_versions(other)["system"] != old.pk
    assert PromptVersion.objects.get(pk=old.pk).text == old.text
    assert (
        admin_client.post(
            reverse("admin:editor_promptversion_delete", args=[old.pk]), {"post": "yes"}
        ).status_code
        == 403
    )


def test_staff_cannot_edit_prompts(client):
    user = User.objects.create_user("staff", is_staff=True)
    user.user_permissions.set(Permission.objects.filter(content_type__app_label="editor"))
    client.force_login(user)
    assert client.get(reverse("admin:editor_promptversion_changelist")).status_code == 403
    assert (
        client.post(
            reverse("admin:editor_promptversion_add"), {"purpose": "system", "text": "Test"}
        ).status_code
        == 403
    )


def test_incomplete_configuration():
    PromptVersion.objects.filter(purpose=Purpose.SYSTEM).delete()
    with pytest.raises(ValueError, match="Unvollständige"):
        prompt_versions(Domain.objects.create(hostname="site.example.org"))


def test_summary_migration_keeps_custom_prompts():
    migration = import_module("apps.editor.migrations.0013_editor_summary")
    summaries = PromptVersion.objects.filter(purpose=Purpose.SUMMARY, domain=None)
    assert summaries.latest("pk").text == migration.SUMMARY
    summaries.filter(text=migration.SUMMARY).delete()
    custom = PromptVersion.objects.create(purpose=Purpose.SUMMARY, text="Summarize in a sentence.")
    migration.update_default(apps, connection.schema_editor())
    assert summaries.latest("pk") == custom
    assert summaries.count() == 2
