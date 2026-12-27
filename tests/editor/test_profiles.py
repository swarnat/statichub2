"""Repository- und Inferenzzugänge bleiben an ihr Ziel gebunden."""

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.domains.models import Domain
from apps.editor.models import InferenceProfile, SourceRepository
from apps.editor.validators import validate_branch, validate_endpoint, validate_project
from apps.functions.crypto import decrypt, generate_key

pytestmark = pytest.mark.django_db

API = "https://model.example.org/v1"
ALT = "https://other.example.org/v1"
GIT = "https://git.example.org/api/v4"


@pytest.fixture(autouse=True)
def config(settings):
    settings.EDITOR_ENDPOINTS = [API, ALT, GIT]
    settings.SECRETS_KEY = generate_key()


def test_profile_secrets(admin_client, settings):
    url = reverse("admin:editor_inferenceprofile_add")
    data = {
        "name": "Test",
        "model": "test",
        "endpoint": API,
        "timeout": 90,
        "max_calls": 20,
        "max_context": 10000,
        "max_output": 500,
        "credential": "test-value",
    }
    assert admin_client.post(url, data).status_code == 302
    profile = InferenceProfile.objects.get()
    assert decrypt(profile.ciphertext) == "test-value"
    url = reverse("admin:editor_inferenceprofile_change", args=[profile.pk])
    html = admin_client.get(url).content.decode()
    assert "test-value" not in html
    assert profile.ciphertext not in html
    data.update(credential="", endpoint=ALT)
    assert "Bei Zielwechsel" in admin_client.post(url, data).content.decode()
    data.update(credential="replacement")
    assert admin_client.post(url, data).status_code == 302
    profile.refresh_from_db()
    assert decrypt(profile.ciphertext) == "replacement"
    data.update(remove_key="on")
    assert "Entweder ersetzen" in admin_client.post(url, data).content.decode()
    data.update(credential="")
    assert admin_client.post(url, data).status_code == 302
    profile.refresh_from_db()
    assert profile.ciphertext == ""
    settings.SECRETS_KEY = ""
    assert (
        "Installation prüfen"
        in admin_client.post(
            url, {**data, "credential": "example", "remove_key": ""}
        ).content.decode()
    )


def test_repository_activation(admin_client):
    site = Domain.objects.create(hostname="test.example.org")
    profile = InferenceProfile.objects.create(name="local", model="test", endpoint=API)
    url = reverse("admin:editor_sourcerepository_add")
    data = {
        "domain": site.pk,
        "endpoint": GIT,
        "project": "team/site",
        "provider": "gitlab",
        "webroot": "public",
        "branch": "main",
        "enabled": "on",
        "text_profile": profile.pk,
        "images_per_job": 3,
        "images_per_month": 0,
    }
    assert "Zugriffstoken erforderlich" in admin_client.post(url, data).content.decode()
    assert admin_client.post(url, {**data, "credential": "git-example"}).status_code == 302
    assert decrypt(SourceRepository.objects.get().ciphertext) == "git-example"


@pytest.mark.parametrize(
    "value",
    [
        "https://a.example.org",
        "https://[",
        "https://user@model.example.org/v1",
        API + "?a=b",
        API + "#a",
        "file:///tmp",
    ],
)
def test_endpoint(value):
    with pytest.raises(ValidationError):
        validate_endpoint(value)


@pytest.mark.parametrize(
    "value", ["group", "group/site.git", "group/../site", "/abs", "group/.secret"]
)
def test_project(value):
    with pytest.raises(ValidationError):
        validate_project(value)


def test_branch():
    validate_branch("release/2026")
    with pytest.raises(ValidationError):
        validate_branch("main.lock")
