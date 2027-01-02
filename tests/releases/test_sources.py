"""Echte v2-Archive, Portal, isolierter Renderer und zeitgesteuerte Veröffentlichung."""

import io
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone

from apps.domains.models import DeployToken, Domain, DomainMembership
from apps.editor.review import _render
from apps.functions import ssrf
from apps.functions.services import save_profile
from apps.releases import refresh, services, sources, storage, templates
from apps.releases.configuration import apply_configuration, plan
from apps.releases.errors import ReleaseError
from apps.releases.models import DataSource, Revision
from apps.releases.provenance import original_matches

from .helpers import make_zip

ROOT = Path("examples/gottesdienste")
FILES = {str(p.relative_to(ROOT)): p.read_bytes() for p in ROOT.rglob("*") if p.is_file()}
PREVIEW = ".statichub/preview/gottesdienste.json"
CONFIG = ".statichub/sources/gottesdienste.json"


@pytest.fixture
def api(monkeypatch):
    mock = Mock(return_value=ssrf.FetchResult(200, FILES[PREVIEW]))
    monkeypatch.setattr(ssrf, "fetch", mock)
    return mock


def upload(token: tuple[DeployToken, str], files: dict[str, bytes] = FILES) -> Revision:
    return services.accept_upload(
        token[0], io.BytesIO(make_zip(files)), services.UploadMeta()
    ).revision


@pytest.fixture
def live(token, domain, api, admin_client):
    with pytest.raises(ReleaseError, match="freigeben"):
        upload(token)
    api.assert_not_called()
    source = domain.data_sources.get()
    url = f"/domains/{domain.uuid}/sources/"
    assert admin_client.get(url).status_code == 200
    response = admin_client.post(
        url, {"source": source.pk, "action": "approve"}, headers={"HX-Request": "true"}
    )
    assert b"Freigegeben" in response.content
    assert b"<html" not in response.content
    return upload(token)


def tick() -> None:
    DataSource.objects.update(next_run=timezone.now())
    assert refresh.run_due()


def test_refresh(live, domain, api, admin_client):
    path = storage.live_path(domain.uuid)
    assert original_matches(live)
    assert not (path / "_data").exists()
    assert "Familiengottesdienst" not in (path / "abend.html").read_text()
    assert "Abendgottesdienst" in (path / "abend.html").read_text()
    assert not refresh.run_due()
    tick()
    assert domain.revisions.count() == 1
    api.return_value = ssrf.FetchResult(200, FILES[PREVIEW].replace(b'"hour":10', b'"hour":11'))
    tick()
    assert domain.revisions.count() == 1
    api.return_value = ssrf.FetchResult(200, b'{"data":{"events":[]}}')
    tick()
    domain.refresh_from_db()
    assert domain.live_revision.refreshed_from == live
    assert original_matches(domain.live_revision)
    assert "Keine Termine" in (path / "index.html").read_text()
    services.rollback_revision_as_operator(domain, live)
    assert "Familiengottesdienst" in (path / "index.html").read_text()
    assert domain.data_sources.get().values == live.source_data["gottesdienste"]
    assert not refresh.run_due()
    url = f"/domains/{domain.uuid}/sources/"
    assert admin_client.post(url, {"action": "restart"}).status_code == 302
    assert refresh.run_due()


def test_approval_and_control(live, domain, admin_client, api, token):
    domain.mode = Domain.Mode.APPROVAL
    domain.save(update_fields=["mode"])
    api.return_value = ssrf.FetchResult(200, FILES[PREVIEW].replace(b"Kapelle", b"Kirche"))
    tick()
    domain.refresh_from_db()
    assert domain.draft_revision.refreshed_from == live
    assert domain.live_revision == live
    draft = upload(token)
    api.return_value = ssrf.FetchResult(200, b'{"data":{"events":[]}}')
    tick()
    domain.refresh_from_db()
    assert domain.draft_revision == draft
    assert domain.data_sources.get().values != []
    url = f"/domains/{domain.uuid}/sources/"
    assert admin_client.post(url, {"action": "automatic", "enabled": "on"}).status_code == 302
    source = domain.data_sources.get()
    for action in ["pause", "resume", "refresh"]:
        assert admin_client.post(url, {"action": action, "source": source.pk}).status_code == 302
        if action == "pause":
            assert not refresh.run_due()
    assert refresh.run_due()
    domain.refresh_from_db()
    assert domain.live_revision.refreshed_from == live
    assert domain.draft_revision == draft


def test_errors(live, api, domain, monkeypatch):
    for body in [
        b"{}",
        b"not-json",
        b'{"data":{"events":[{}]}}',
        FILES[PREVIEW].replace(b'"hour":18', b'"hour":"18"'),
    ]:
        api.return_value = ssrf.FetchResult(200, body)
        tick()
    api.return_value = ssrf.FetchResult(503, b"secret")
    tick()
    assert domain.data_sources.get().failures == 5
    assert "secret" not in str(domain.data_sources.get().history)
    monkeypatch.setattr(templates, "version", lambda: "upgrade")
    api.return_value = ssrf.FetchResult(200, b'{"data":{"events":[]}}')
    tick()
    assert "Renderer" in domain.data_sources.get().history[0]["message"]
    assert storage.read_live_pointer(domain.uuid) == live.uuid


def test_stale_job(live, token, domain, api):
    DataSource.objects.update(next_run=timezone.now())
    source = refresh.claim()
    assert source is not None
    assert refresh.claim() is None
    newer = upload(token, {"index.html": b"new"})
    api.return_value = ssrf.FetchResult(200, b'{"data":{"events":[]}}')
    refresh.execute(source, live)
    assert storage.read_live_pointer(domain.uuid) == newer.uuid


def test_permission(live, domain, token, api, admin_client):
    user = User.objects.create_user("observer")
    member = DomainMembership.objects.create(domain=domain, user=user, can_review=True)
    client = Client()
    client.force_login(user)
    url = f"/domains/{domain.uuid}/sources/"
    assert client.get(url).status_code == 403
    assert client.post(url, {"action": "pause"}).status_code == 403
    member.can_review = False
    member.can_configure_functions = True
    member.save()
    assert client.post(url, {"action": "automatic", "enabled": "on"}).status_code == 403
    other = Domain.objects.create(hostname="other.example.org")
    assert (
        admin_client.post(
            f"/domains/{other.uuid}/sources/",
            {"action": "approve", "source": domain.data_sources.get().pk},
        ).status_code
        == 404
    )
    changed = FILES | {CONFIG: FILES[CONFIG].replace(b"/events", b"/other")}
    with pytest.raises(ReleaseError, match="freigeben"):
        upload(token, changed)
    assert api.call_count == 1


def test_preview(api):
    assert b"Familiengottesdienst" in _render(FILES)["index.html"]
    api.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"interval": "1m"},
        {"type": "script.v1"},
        {"fields": []},
        {"url": "http://local"},
        {"token_secret": "bad!"},
        {"params": {"a": 42}},
        {"select": "a..b"},
    ],
)
def test_bad_definition(change, token, api):
    files = FILES | {CONFIG: json.dumps(json.loads(FILES[CONFIG]) | change).encode()}
    with pytest.raises(ReleaseError):
        upload(token, files)
    api.assert_not_called()


def test_secret_missing(domain, token, api):
    files = FILES | {
        CONFIG: json.dumps(json.loads(FILES[CONFIG]) | {"token_secret": "API"}).encode()
    }
    with pytest.raises(ReleaseError):
        upload(token, files)
    domain.data_sources.update(approved=True)
    with pytest.raises(ReleaseError, match="secret_missing"):
        upload(token, files)
    api.assert_not_called()
    assert not domain.revisions.exists()


def test_scalar_projection():
    assert sources.project([{"name": "a", "private": "x"}], {"fields": ["name"]}) == [{"name": "a"}]
    with pytest.raises(ValueError, match=r"^$"):
        sources.project([{"a": {"secret": 1}}], {"fields": ["a"]})


def test_multiple_sources_and_paused_cache(live, domain, token, api, admin_client):
    manifest = json.loads(FILES[templates.MANIFEST])
    manifest["sources"]["weitere"] = ".statichub/sources/weitere.json"
    files = FILES | {
        templates.MANIFEST: json.dumps(manifest).encode(),
        ".statichub/sources/weitere.json": FILES[CONFIG].replace(b"/events", b"/more"),
        "_pages/index.html": FILES["_pages/index.html"].replace(
            b"</body>", b"{{len .Data.weitere}}</body>"
        ),
    }
    with pytest.raises(ReleaseError, match="freigeben"):
        upload(token, files)
    extra = domain.data_sources.get(name="weitere")
    url = f"/domains/{domain.uuid}/sources/"
    admin_client.post(url, {"source": extra.pk, "action": "approve"})
    admin_client.post(url, {"source": extra.pk, "action": "pause"})
    with pytest.raises(ReleaseError, match="ohne Daten"):
        upload(token, files)
    admin_client.post(url, {"source": extra.pk, "action": "resume"})
    uploaded = upload(token, files)
    admin_client.post(url, {"source": extra.pk, "action": "pause"})
    api.return_value = ssrf.FetchResult(200, b'{"data":{"events":[]}}')
    tick()
    domain.refresh_from_db()
    assert domain.live_revision.source_data == {
        "gottesdienste": [],
        "weitere": uploaded.source_data["weitere"],
    }
    assert upload(token, files).source_data == domain.live_revision.source_data


def test_host_policy_after_approval(domain, token, settings):
    settings.FUNCTIONS_HTTP_ALLOWED_HOSTS = []
    with pytest.raises(ReleaseError, match="freigeben"):
        upload(token)
    domain.data_sources.update(approved=True)
    with pytest.raises(ReleaseError, match="target_blocked"):
        upload(token)
    assert not domain.revisions.exists()


def test_authentication_and_replay(domain, token, api, monkeypatch):
    secret = Mock(return_value="local-fixture")
    monkeypatch.setattr(sources, "read_secret", secret)
    files = FILES | {
        CONFIG: json.dumps(json.loads(FILES[CONFIG]) | {"token_secret": "CALENDAR"}).encode()
    }
    with pytest.raises(ReleaseError, match="freigeben"):
        upload(token, files)
    domain.data_sources.update(approved=True)
    meta = services.UploadMeta(idempotency_key="source-replay")
    data = make_zip(files)
    first = services.accept_upload(token[0], io.BytesIO(data), meta).revision
    secret.assert_called_once_with(domain, "production", "CALENDAR")
    assert api.call_args.kwargs["headers"] == {"Authorization": "Bearer local-fixture"}
    monkeypatch.setattr(templates, "version", lambda: "upgrade")
    assert services.accept_upload(token[0], io.BytesIO(data), meta).revision == first
    api.assert_called_once()
    assert "local-fixture" not in str(first.source_data)


def test_enable_automatic_after_data_draft(live, domain, api, admin_client):
    domain.mode = Domain.Mode.APPROVAL
    domain.save(update_fields=["mode"])
    api.return_value = ssrf.FetchResult(200, b'{"data":{"events":[]}}')
    tick()
    domain.refresh_from_db()
    draft = domain.draft_revision
    assert draft.refreshed_from == live
    tick()
    assert domain.revisions.count() == 2
    url = f"/domains/{domain.uuid}/sources/"
    admin_client.post(url, {"action": "automatic", "enabled": "on"})
    tick()
    domain.refresh_from_db()
    assert domain.live_revision.artifact_hash == draft.artifact_hash
    assert domain.live_revision != draft
    assert domain.draft_revision == draft
    assert not domain.dataschedule.pending
    tick()
    assert domain.revisions.count() == 3


@pytest.mark.parametrize(
    "target", ["http://api.example.org/events", "http://other.example.org/", "https://[bad"]
)
def test_redirect_requires_https(target, domain, monkeypatch):
    first = Mock(return_value=("api.example.org", 302, b"", target))
    monkeypatch.setattr(ssrf, "_request_once", first)
    monkeypatch.setattr(sources, "read_secret", Mock(return_value="local-fixture"))
    config = json.loads(FILES[CONFIG]) | {"token_secret": "CALENDAR"}
    source = DataSource(domain=domain, config=config)
    with pytest.raises(ReleaseError, match="target_blocked"):
        sources.fetch(source)
    first.assert_called_once()
    assert first.call_args.args[1] == {"Authorization": "Bearer local-fixture"}


def test_apply_configuration_without_rendering(live, domain, api, admin_user, monkeypatch):

    api.reset_mock()
    domain.refresh_from_db()
    source = domain.data_sources.get()
    source.values = [{"cached": "newer"}]
    source.save(update_fields=["values"])
    save_profile(
        admin_user, domain, name="kontakt", sender="from@example.org", recipients=["to@example.org"]
    )
    change = plan(domain)
    assert change is not None
    monkeypatch.setattr(templates, "install", Mock(side_effect=AssertionError))
    new = apply_configuration(admin_user, domain, change.stamp)
    assert new.configured_from == live
    assert new.renderer_version == live.renderer_version
    assert new.source_ids == live.source_ids
    assert new.source_data == live.source_data
    assert original_matches(new)
    source.refresh_from_db()
    assert source.values == [{"cached": "newer"}]
    api.assert_not_called()


def test_legacy_template_sources_still_render():
    legacy = {
        path.replace(".statichub/templates.json", "statichub.templates.json").replace(
            ".statichub/", "_data/"
        ): content.replace(b".statichub/", b"_data/")
        for path, content in FILES.items()
    }
    assert _render(legacy) == _render(FILES)
