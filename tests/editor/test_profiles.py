"""Repository- und Inferenzzugänge bleiben an ihr Ziel gebunden."""

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from apps.domains.models import Domain
from apps.editor.git import GitError, GitReader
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
        "max_session_calls": 500,
        "max_context": 10000,
        "max_output": 500,
        "trace_mode": "metadata",
        "trace_days": 7,
        "auto_compact": "on",
        "compact_percent": 75,
        "tool_tokens": 4000,
        "read_lines": 200,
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


@pytest.fixture
def repo_data():
    site = Domain.objects.create(hostname="git.example.org")
    profile = InferenceProfile.objects.create(name="local", model="test", endpoint=API)
    return {
        "domain": site.pk,
        "text_profile": profile.pk,
        "branch": "main",
        "project": "team/website",
        "images_per_job": 3,
        "images_per_month": 0,
        "credential": "example-token",
        "enabled": "on",
        "provider": "github",
    }


@pytest.mark.parametrize(
    ("provider", "endpoint"),
    [
        ("github", "https://api.github.com"),
        ("gitlab", "https://gitlab.com/api/v4"),
    ],
)
def test_public_git_defaults(admin_client, settings, repo_data, provider, endpoint):
    settings.EDITOR_ENDPOINTS = []
    add = reverse("admin:editor_sourcerepository_add")
    page = admin_client.get(add).content.decode()
    assert (
        page.index('id="id_provider"')
        < page.index('id="id_project"')
        < page.index('id="id_credential"')
        < page.index('id="id_branch"')
    )
    assert "API-Basisadresse" not in page
    assert "Eigener Git-Server (optional)" in page
    assert 'id="id_remove_key"' not in page
    assert "Seiten im geprüften Commit" not in page
    repo_data["provider"] = provider
    assert admin_client.post(add, repo_data).status_code == 302
    repo = SourceRepository.objects.get()
    assert repo.endpoint == endpoint
    reader = GitReader(repo)
    assert reader.endpoint.geturl() == endpoint
    edit = reverse("admin:editor_sourcerepository_change", args=[repo.pk])
    form = admin_client.get(edit).context["adminform"].form
    assert not form["endpoint"].value()
    assert not form["endpoint"].field.required
    repo_data.update(credential="", branch="release", endpoint="")
    assert admin_client.post(edit, repo_data).status_code == 302
    repo.refresh_from_db()
    assert decrypt(repo.ciphertext) == "example-token"
    assert repo.endpoint == endpoint
    assert repo.branch == "release"
    repo_data["provider"] = "gitlab" if provider == "github" else "github"
    assert "Bei Zielwechsel" in admin_client.post(edit, repo_data).content.decode()
    with pytest.raises(ValidationError):
        validate_endpoint(endpoint)


def test_custom_git_endpoint_keeps_its_token_bound(admin_client, repo_data, settings):
    add = reverse("admin:editor_sourcerepository_add")
    repo_data.update(provider="gitlab", endpoint=GIT)
    assert admin_client.post(add, repo_data).status_code == 302
    repo = SourceRepository.objects.get()
    edit = reverse("admin:editor_sourcerepository_change", args=[repo.pk])
    form = admin_client.get(edit).context["adminform"].form
    assert form["endpoint"].value() == GIT
    assert repo.custom_server
    repo_data.update(credential="", endpoint="")
    assert "Bei Zielwechsel" in admin_client.post(edit, repo_data).content.decode()
    settings.EDITOR_ENDPOINTS = []
    with pytest.raises(GitError, match="Konfiguration"):
        GitReader(repo)
    repo_data["credential"] = "new-example"
    assert admin_client.post(edit, repo_data).status_code == 302
    repo.refresh_from_db()
    assert repo.endpoint == "https://gitlab.com/api/v4"
    assert not repo.custom_server
    assert decrypt(repo.ciphertext) == "new-example"


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://api.github.com.example.org",
        "https://api.github.com/extra",
        "https://gitlab.com/api/v4",
        "https://gitlab.com",
        "https://api.github.com@other.example.org",
    ],
)
def test_endpoint_bypass_rejected(admin_client, repo_data, endpoint, settings):
    settings.EDITOR_ENDPOINTS = ["https://gitlab.com/api/v4"]
    add = reverse("admin:editor_sourcerepository_add")
    res = admin_client.post(add, {**repo_data, "endpoint": endpoint})
    assert "endpoint" in res.context["adminform"].form.errors
    assert not SourceRepository.objects.exists()


@pytest.mark.browser
def test_custom_server_collapsed_only_for_standard_repositories(admin_client, repo_data):
    add = reverse("admin:editor_sourcerepository_add")
    create_html = admin_client.get(add).content.decode()
    repo_data.update(provider="gitlab", endpoint=GIT)
    assert admin_client.post(add, repo_data).status_code == 302
    repo = SourceRepository.objects.get()
    edit = reverse("admin:editor_sourcerepository_change", args=[repo.pk])
    edit_html = admin_client.get(edit).content.decode()
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(java_script_enabled=False)
        page.set_content(create_html)
        expect(page.locator("#id_credential")).to_be_visible()
        expect(page.locator("#id_endpoint")).to_be_hidden()
        page.get_by_text("Eigener Git-Server (optional)", exact=True).click()
        expect(page.locator("#id_endpoint")).to_be_visible()
        page.set_content(edit_html)
        expect(page.locator("#id_endpoint")).to_be_visible()
        expect(page.locator("#id_endpoint")).to_have_value(GIT)
        expect(page.locator("#id_credential")).to_have_value("")
        browser.close()
