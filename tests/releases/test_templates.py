"""Echte Uploads mit dem ausgelieferten Go-Renderer."""

import hashlib
import io
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.http import FileResponse
from django.test import Client

from apps.domains.models import DeployToken, Domain
from apps.ops.restore import check
from apps.previews.services import create_link
from apps.releases import jobs, metadata, storage, templates
from apps.releases.errors import ReleaseError
from apps.releases.inventory import html_files
from apps.releases.services import (
    UploadMeta,
    accept_upload,
    approve_draft,
    reconcile,
    rollback_revision_as_operator,
)
from apps.reviews.models import ReviewJob
from apps.reviews.services import enqueue_review
from apps.reviews.worker import _root_for, run_next_job
from tests.previews.helpers import basic

from .helpers import make_zip

MANIFEST = "statichub.templates.json"


def package(source: bytes, manifest: str = MANIFEST) -> bytes:
    return make_zip(
        {
            manifest: b'{"version":1,"pages":{"index.html":{"name":"Welt"}}}',
            "_pages/index.html": source,
            "_data/site.json": b'{"title":"A & B"}',
            "_includes/header.html": b"<h1>{{.Site.title}}</h1>",
            "public/style.css": b"x{}",
            "private.txt": b"secret",
        }
    )


def test_template_live(token: tuple[DeployToken, str], domain: Domain, release_root: Path) -> None:
    data = package(b'{{include "_includes/header.html"}}Hallo {{.Page.name}}')
    meta = UploadMeta(idempotency_key="test")
    first = accept_upload(token[0], io.BytesIO(data), meta).revision
    live = storage.live_path(domain.uuid)
    assert (live / "index.html").read_bytes() == b"<h1>A &amp; B</h1>Hallo Welt"
    assert (live / "style.css").read_bytes() == b"x{}"
    assert first.file_count == 2
    assert first.renderer_version == templates.version()
    assert first.context_hashes == {
        MANIFEST: hashlib.sha256(
            b'{"version":1,"pages":{"index.html":{"name":"Welt"}}}'
        ).hexdigest(),
        "_data/site.json": hashlib.sha256(b'{"title":"A & B"}').hexdigest(),
    }
    assert len(first.input_hash) == 64
    assert first.input_hash != first.artifact_hash
    original = release_root / "originals" / domain.uuid.hex / first.archive_sha256
    assert original.read_bytes() == data
    assert check().ok
    assert not accept_upload(token[0], io.BytesIO(data), meta).created
    other = accept_upload(
        token[0], io.BytesIO(make_zip({"index.html": b"{{.Site.title}}"})), UploadMeta()
    ).revision
    assert not other.renderer_version
    assert (live / "index.html").read_bytes() == b"{{.Site.title}}"
    rollback_revision_as_operator(domain, first)
    assert (live / "index.html").read_bytes() == b"<h1>A &amp; B</h1>Hallo Welt"
    original.chmod(0o600)
    original.write_bytes(b"X" + data[1:])
    assert not check().ok
    original.unlink()
    assert not check().ok


def test_invalid_job(token: tuple[DeployToken, str], domain: Domain) -> None:
    first = accept_upload(
        token[0], io.BytesIO(make_zip({"index.html": b"ok"})), UploadMeta()
    ).revision
    job = jobs.enqueue(token[0], io.BytesIO(package(b'{{env "SECRET"}}')), UploadMeta(), None)
    assert jobs.run_next()
    job.refresh_from_db()
    assert job.state == "failed"
    assert "SECRET" not in str(job.result)
    assert storage.read_live_pointer(domain.uuid) == first.uuid
    archive = io.BytesIO(package(b"{{.Site.missing}}"))
    meta = UploadMeta()
    with pytest.raises(ReleaseError, match="Template"):
        accept_upload(token[0], archive, meta)


@pytest.mark.browser
def test_example_preview_review(
    client: Client, approval_domain: Domain, monkeypatch: pytest.MonkeyPatch
) -> None:
    domain = approval_domain
    token, _ = DeployToken.issue(domain, "ci")
    root = Path("examples/template-site")
    files = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    data = make_zip(files)
    job = jobs.enqueue(token, io.BytesIO(data), UploadMeta(idempotency_key="example"), len(data))
    assert jobs.run_next()
    job.refresh_from_db()
    assert job.state == "completed"
    domain.refresh_from_db()
    draft = domain.draft_revision
    assert draft
    review = enqueue_review(domain, draft)
    output = _root_for(review, draft)
    assert output
    assert [url for url, _ in html_files(output)] == ["/", "/kontakt/"]
    expected = (output / "index.html").read_bytes()
    assert b"Rad &amp; Tat" in expected
    assert b"{{" not in expected
    archive = io.BytesIO(package(b'{{include "_includes/../../other-domain/x.html"}}'))
    meta = UploadMeta()
    with pytest.raises(ReleaseError, match="Template"):
        accept_upload(token, archive, meta)
    domain.refresh_from_db()
    assert domain.draft_revision == draft
    monkeypatch.setattr(templates, "BINARY", root / "unavailable")
    user = get_user_model().objects.create_superuser("reviewer", password="x")
    _, password = create_link(user, domain, "Test", timedelta(hours=1))
    headers = {"Host": domain.draft_hostname, "Authorization": basic(password)}
    response = client.get("/", headers=headers)
    assert isinstance(response, FileResponse)
    assert b"".join(response.streaming_content) == expected
    for private in (
        templates.MANIFEST,
        "_pages/index.html",
        "_includes/header.html",
        "_data/site.json",
    ):
        assert client.get("/" + private, headers=headers).status_code == 404
    monkeypatch.setattr("django.conf.settings.REVIEW_ROOT", output.parent.parent / "test-reviews")
    assert run_next_job()
    review.refresh_from_db()
    assert review.status == ReviewJob.Status.DONE, review.error
    assert set(review.pages.values_list("url", flat=True)) == {"/", "/kontakt/"}
    approve_draft(user, domain, draft, None)
    assert (storage.live_path(domain.uuid) / "index.html").read_bytes() == expected


def test_timeout_and_environment(
    token: tuple[DeployToken, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    probe = tmp_path / "probe"
    probe.write_text('#!/bin/sh\n[ -z "$DJANGO_SECRET_KEY" ] || exit 14\nexec /bin/sleep 15\n')
    probe.chmod(0o700)
    monkeypatch.setenv("DJANGO_SECRET_KEY", "canary")
    monkeypatch.setattr(templates, "BINARY", probe)
    monkeypatch.setattr(templates, "TIMEOUT", 0.15)
    archive = io.BytesIO(package(b"test"))
    meta = UploadMeta()
    with pytest.raises(ReleaseError, match="Zeitlimit"):
        accept_upload(token[0], archive, meta)


@pytest.mark.parametrize(
    "name",
    [
        "public/_includes/header.html",
        "public/_data/site.json",
        "public/_pages/page.html",
        "public/" + MANIFEST,
        "public/.statichub/secret.json",
        "public/index.html",
    ],
)
def test_reserved_assets(token: tuple[DeployToken, str], name: str) -> None:
    data = make_zip(
        {
            MANIFEST: b'{"version":1,"pages":{"index.html":{}}}',
            "_pages/index.html": b"ok",
            "_data/site.json": b"{}",
            name: b"private",
        }
    )
    with pytest.raises(ReleaseError, match="Template"):
        accept_upload(token[0], io.BytesIO(data), UploadMeta())


def test_changed_spool_is_not_archived(token: tuple[DeployToken, str], domain: Domain) -> None:
    job = jobs.enqueue(token[0], io.BytesIO(package(b"original")), UploadMeta(), None)
    (jobs.spool() / job.uuid.hex).write_bytes(package(b"changed"))
    assert jobs.run_next()
    job.refresh_from_db()
    assert job.state == "failed"
    assert not domain.revisions.exists()


def test_dedup_and_recovery(
    token: tuple[DeployToken, str], domain: Domain, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = package(b"same")
    first = accept_upload(token[0], io.BytesIO(data), UploadMeta()).revision
    second = accept_upload(token[0], io.BytesIO(data), UploadMeta()).revision
    assert first.pk != second.pk
    assert first.artifact_hash == second.artifact_hash
    monkeypatch.setattr(templates, "BINARY", Path("/missing"))
    storage.live_path(domain.uuid).unlink()
    assert reconcile(domain) == "repaired"
    assert (storage.live_path(domain.uuid) / "index.html").read_bytes() == b"same"
    with pytest.raises(ReleaseError, match="nicht verfügbar"):
        accept_upload(token[0], io.BytesIO(data), UploadMeta())


@pytest.mark.parametrize("manifest", [MANIFEST, templates.MANIFEST])
def test_upgrade_replay(
    manifest: str,
    token: tuple[DeployToken, str],
    domain: Domain,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    data = package(b"old", manifest)
    meta = UploadMeta(idempotency_key="upgrade")
    first = accept_upload(token[0], io.BytesIO(data), meta).revision
    with monkeypatch.context() as patch:
        changed = tmp_path / "metadata.py"
        changed.write_text("# geänderte Auswahl")
        patch.setattr(metadata, "__file__", str(changed))
        assert templates.version() != first.renderer_version
    upgraded = tmp_path / "renderer"
    upgraded.write_bytes(templates.BINARY.read_bytes() + b"upgrade")
    upgraded.chmod(0o700)
    monkeypatch.setattr(templates, "BINARY", upgraded)
    assert templates.version() != first.renderer_version
    monkeypatch.setattr(templates, "BINARY", tmp_path / "missing")
    assert accept_upload(token[0], io.BytesIO(data), meta).revision == first
    conflict = jobs.enqueue(
        token[0],
        io.BytesIO(data),
        UploadMeta(idempotency_key="upgrade", pipeline_ref="changed"),
        None,
    )
    assert jobs.run_next()
    conflict.refresh_from_db()
    assert conflict.state == "failed"
    assert conflict.result["error"] == "idempotency_conflict"
    job = jobs.enqueue(token[0], io.BytesIO(data), meta, None)
    assert jobs.run_next()
    job.refresh_from_db()
    assert job.state == "completed"
    assert job.result["revision_id"] == first.pk
    assert job.result["created"] is False
    assert jobs.enqueue(token[0], io.BytesIO(data), meta, None) == job
    assert domain.revisions.get() == first


def test_bad_render_keeps_both(approval_domain: Domain) -> None:
    domain = approval_domain
    token, _ = DeployToken.issue(domain, "ci")
    user = get_user_model().objects.create_superuser("operator", password="x")
    live = accept_upload(token, io.BytesIO(package(b"live")), UploadMeta()).revision
    approve_draft(user, domain, live, None)
    draft = accept_upload(token, io.BytesIO(package(b"draft")), UploadMeta()).revision
    job = jobs.enqueue(token, io.BytesIO(package(b"{{.Site.bad}}")), UploadMeta(), None)
    assert jobs.run_next()
    job.refresh_from_db()
    assert job.state == "failed"
    domain.refresh_from_db()
    assert domain.live_revision == live
    assert domain.draft_revision == draft
    assert storage.read_live_pointer(domain.uuid) == live.uuid


@pytest.mark.parametrize("command", ["verify_restore", "scope_artifacts"])
@pytest.mark.parametrize(
    "damage",
    ["input", "empty", "manifest", "site", "missing", "corrupt", "version", "blank", "output"],
)
def test_original_provenance(
    command: str,
    damage: str,
    token: tuple[DeployToken, str],
    domain: Domain,
    release_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rev = accept_upload(token[0], io.BytesIO(package(b"ok")), UploadMeta()).revision
    monkeypatch.setattr(templates, "BINARY", Path("/missing"))
    call_command(command)
    original = release_root / "originals" / domain.uuid.hex / rev.archive_sha256
    if damage == "output":
        (storage.artifact_path(domain.uuid, rev.artifact_hash) / "index.html").unlink()
    elif damage == "missing":
        original.unlink()
    elif damage == "corrupt":
        original.chmod(0o600)
        original.write_bytes(b"bad")
    elif damage in {"input", "empty"}:
        rev.input_hash = "0" * 64 if damage == "input" else ""
    elif damage in {"version", "blank"}:
        rev.renderer_version = "bad" if damage == "version" else ""
    else:
        rev.context_hashes[MANIFEST if damage == "manifest" else "_data/site.json"] = "0" * 64
    domain.revisions.filter(pk=rev.pk).update(
        input_hash=rev.input_hash,
        renderer_version=rev.renderer_version,
        context_hashes=rev.context_hashes,
    )
    with pytest.raises(CommandError):
        call_command(command)
    assert not list((release_root / ".staging").iterdir())


def test_upload_header_example() -> None:
    doc = Path("pages/templates.md").read_bytes()
    line = next(line for line in doc.splitlines() if line.startswith(b"printf "))
    assert line.endswith(b" |")
    result = subprocess.run(
        ["/bin/sh", "-c", line[:-2].decode()],
        env={"STATICHUB_TOKEN": "synthetic-canary"},
        capture_output=True,
        check=True,
    )
    assert result.stdout == b"Authorization: Bearer synthetic-canary\n"


@pytest.mark.parametrize(
    "files",
    [
        {MANIFEST: b"{}", templates.MANIFEST: b"{}"},
        {templates.MANIFEST: b"{}", ".statichub/hugo.json": b"{}"},
        {"index.html": b"static", ".statichub/sources/private.json": b"{}"},
    ],
)
def test_incomplete_or_ambiguous_metadata(
    token: tuple[DeployToken, str], files: dict[str, bytes]
) -> None:
    with pytest.raises(ReleaseError, match="Manifest"):
        accept_upload(token[0], io.BytesIO(make_zip(files)), UploadMeta())


def test_static_upload_folders_stay_private(token: tuple[DeployToken, str], domain: Domain) -> None:
    data = make_zip({"index.html": b"home", ".statichub/uploads.yaml": b"folders: []"})
    revision = accept_upload(token[0], io.BytesIO(data), UploadMeta()).revision
    live = storage.live_path(domain.uuid)
    assert sorted(p.name for p in live.iterdir()) == ["index.html"]
    assert revision.file_count == 1
    assert check().ok
