"""Gemeinsame Test-Website für Editor und Medien."""

import pytest
from django.contrib.auth.models import User
from django.utils import timezone

from apps.domains.models import Domain, DomainMembership
from apps.editor.models import InferenceProfile, RepositoryCheck, SourceRepository


@pytest.fixture
def site(db, client):
    user = User.objects.create_user("editor")
    domain = Domain.objects.create(hostname="test.example.org")
    DomainMembership.objects.create(domain=domain, user=user, can_edit_source=True)
    profile = InferenceProfile.objects.create(
        name="local", model="test", endpoint="https://test.example.org"
    )
    repo = SourceRepository.objects.create(
        domain=domain, text_profile=profile, provider="gitlab", project="example/site", enabled=True
    )
    client.force_login(user)
    return repo


@pytest.fixture
def data(site):
    job = RepositoryCheck.objects.create(
        repository=site,
        finished=timezone.now(),
        commit="f" * 40,
        pages={"/": "index.html", "/contact/": "contact/index.html"},
    )
    return {
        "scope": "page",
        "path": "/contact/",
        "instruction": "Öffnungszeiten ergänzen",
        "inventory": job.pk,
    }
