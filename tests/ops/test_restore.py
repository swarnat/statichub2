"""Konsistenzprüfung nach einem Restore."""

import io
import shutil
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.domains.models import DeployToken, Domain, DomainMembership
from apps.editor.models import ImageGenerationProfile, InferenceProfile, SourceRepository
from apps.functions import crypto
from apps.functions.secrets import set_secret
from apps.ops import restore
from apps.releases import storage
from apps.releases.services import UploadMeta, accept_upload
from tests.releases.helpers import make_zip


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, settings: Any) -> None:
    settings.RELEASE_ROOT = tmp_path / "releases"
    settings.MIN_FREE_BYTES = 0
    settings.SECRETS_KEY = crypto.generate_key()


@pytest.fixture
def domain(db: None) -> Domain:
    d = Domain.objects.create(hostname="shop.example.de")
    token, _ = DeployToken.issue(d, "ci")
    accept_upload(token, io.BytesIO(make_zip({"index.html": b"<h1>x</h1>"})), UploadMeta())
    d.refresh_from_db()
    return d


def test_consistent_state_passes(domain: Domain) -> None:
    user = get_user_model().objects.create_user("u", password="x")
    DomainMembership.objects.create(user=user, domain=domain, can_configure_functions=True)
    set_secret(user, domain, "production", "API_TOKEN", "x")
    out = StringIO()
    call_command("verify_restore", stdout=out)
    assert "1 Domain(s), 1 Revision(en), 1 Secret(s) geprüft." in out.getvalue()
    assert "Alles konsistent." in out.getvalue()


def test_empty_installation_passes(db: None) -> None:
    assert restore.check().ok


def test_missing_artifact_is_reported(domain: Domain) -> None:
    revision = domain.live_revision
    assert revision is not None
    shutil.rmtree(storage.artifact_path(domain.uuid, revision.artifact_hash))
    report = restore.check()
    assert not report.ok
    assert any("Artefakt von Revision 1 fehlt" in p for p in report.problems)
    assert any("zeigt ins Leere" in p for p in report.problems)
    with pytest.raises(CommandError, match="Problem"):
        call_command("verify_restore", stderr=StringIO(), stdout=StringIO())


def test_pointer_problems_are_reported(domain: Domain) -> None:
    live = storage.live_path(domain.uuid)
    live.unlink()
    assert any("Live-Zeiger fehlt" in p for p in restore.check().problems)
    other = Domain.objects.create(hostname="leer.example.de")
    _ = other
    revision = domain.live_revision
    assert revision is not None
    storage.set_live_pointer(domain.uuid, revision.uuid)
    assert restore.check().ok
    Domain.objects.filter(pk=domain.pk).update(live_revision=None)
    assert any("kein Live-Stand in der Datenbank" in p for p in restore.check().problems)


def test_pointer_mismatch_is_reported(domain: Domain) -> None:
    token, _ = DeployToken.issue(domain, "ci2")
    accept_upload(token, io.BytesIO(make_zip({"index.html": b"zwei"})), UploadMeta())
    domain.refresh_from_db()
    first = domain.revisions.get(number=1)
    storage.set_live_pointer(domain.uuid, first.uuid)  # Zeiger weicht von der DB ab
    assert any("weicht von der Datenbank ab" in p for p in restore.check().problems)


def test_unreadable_secrets_after_restore_with_wrong_key(domain: Domain, settings: Any) -> None:
    user = get_user_model().objects.create_user("u", password="x")
    DomainMembership.objects.create(user=user, domain=domain, can_configure_functions=True)
    set_secret(user, domain, "production", "API_TOKEN", "streng-geheim")
    settings.SECRETS_KEY = (
        crypto.generate_key()
    )  # falscher Schlüssel wie bei einem Restore ohne Schlüssel
    report = restore.check()
    assert any(
        "production/API_TOKEN ist nicht lesbar (secret_unreadable)" in p for p in report.problems
    )
    assert "streng-geheim" not in " ".join(report.problems)


def test_modified_artifact_detected(domain: Domain) -> None:
    page = storage.live_path(domain.uuid) / "index.html"
    page.chmod(0o644)
    page.write_bytes(b"changed")
    assert any("Prüfsummenfehler" in problem for problem in restore.check().problems)


def test_editor_credentials(domain: Domain, settings: Any) -> None:
    profile = InferenceProfile.objects.create(
        name="local", model="model", endpoint="https://local.example.org"
    )
    image = ImageGenerationProfile.objects.create(
        name="pictures",
        model="model",
        endpoint="https://images.example.org",
        ciphertext=crypto.encrypt("image-example"),
    )
    assert str(image) == "pictures"
    repo = SourceRepository.objects.create(
        domain=domain,
        provider="github",
        project="example/site",
        endpoint="https://git.example.org",
        text_profile=profile,
        image_profile=image,
        ciphertext=crypto.encrypt("git-example"),
    )
    report = restore.check()
    assert report.ok
    assert report.secrets == 2
    settings.SECRETS_KEY = crypto.generate_key()
    errors = restore.check().problems
    assert len(errors) == 2
    assert any("Quellrepository" in item for item in errors)
    assert any("Bildprofil" in item for item in errors)
    for value in (repo.ciphertext, image.ciphertext, "image-example", "git-example"):
        assert value not in str(errors)
