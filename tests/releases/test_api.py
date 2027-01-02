"""Tests der Deploy-API: Rechte, Idempotenz, Direkt- und Freigabemodus."""

import hashlib
import os
import shutil
import time
from pathlib import Path
from typing import Any

import pytest
from django.test import Client

from apps.domains.models import DeployToken, Domain
from apps.releases import jobs, storage
from apps.releases.models import DeploymentJob, ReleaseEvent, Revision

from .helpers import SITE, make_tar, make_zip

URL = "/api/v1/deployments/"


def post(client: Client, plaintext: str | None, data: bytes, **headers: str) -> Any:
    sent = dict(headers)
    if plaintext:
        sent["Authorization"] = f"Bearer {plaintext}"
    return client.post(URL, data=data, content_type="application/octet-stream", headers=sent)


def test_requires_valid_token(client: Client, domain: Domain) -> None:
    assert post(client, None, make_zip(SITE)).status_code == 401
    assert post(client, "sh_falsch", make_zip(SITE)).status_code == 401
    assert client.get(URL).status_code == 405
    assert Revision.objects.count() == 0


def test_revoked_token_rejected(client: Client, token: tuple[DeployToken, str]) -> None:
    tok, plaintext = token
    tok.revoke()
    assert post(client, plaintext, make_zip(SITE)).status_code == 401


def test_direct_upload_goes_live(
    client: Client, domain: Domain, token: tuple[DeployToken, str], release_root: Path
) -> None:
    response = post(client, token[1], make_zip(SITE), **{"X-StaticHub-Commit": "abc123"})
    assert response.status_code == 201
    body = response.json()
    assert body["revision"] == 1
    assert body["state"] == "live"
    domain.refresh_from_db()
    assert domain.live_revision is not None
    assert domain.live_revision.git_commit == "abc123"
    live = storage.live_path(domain.uuid)
    assert (live / "index.html").read_bytes() == b"<h1>Start</h1>"
    assert (live / "kontakt" / "index.html").exists()
    assert ReleaseEvent.objects.get().action == ReleaseEvent.Action.UPLOAD_LIVE
    assert not list((release_root / ".staging").iterdir())


def test_second_upload_replaces_live_and_keeps_history(
    client: Client, domain: Domain, token: tuple[DeployToken, str], release_root: Path
) -> None:
    post(client, token[1], make_zip(SITE))
    new_site = {**SITE, "index.html": b"<h1>Neu</h1>"}
    assert post(client, token[1], make_tar(new_site)).json()["revision"] == 2
    domain.refresh_from_db()
    assert domain.live_revision is not None
    assert domain.live_revision.number == 2
    assert (storage.live_path(domain.uuid) / "index.html").read_bytes() == b"<h1>Neu</h1>"
    assert Revision.objects.filter(domain=domain).count() == 2
    old = Revision.objects.get(domain=domain, number=1)
    assert (
        storage.revision_path(domain.uuid, old.uuid) / "index.html"
    ).read_bytes() == b"<h1>Start</h1>"


def test_identical_content_is_deduplicated(
    client: Client, domain: Domain, token: tuple[DeployToken, str], release_root: Path
) -> None:
    post(client, token[1], make_zip(SITE))
    post(client, token[1], make_tar(SITE))
    assert Revision.objects.count() == 2
    assert len(list((release_root / "artifacts").iterdir())) == 1


def test_invalid_archive_changes_nothing(
    client: Client, domain: Domain, token: tuple[DeployToken, str], release_root: Path
) -> None:
    post(client, token[1], make_zip(SITE))
    before = Domain.objects.get(pk=domain.pk).live_revision_id
    pointer = storage.read_live_pointer(domain.uuid)
    for bad in (b"kein archiv", make_zip({"../x.html": b"x"}), make_zip(SITE)[:60]):
        response = post(client, token[1], bad)
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_archive"
    assert Domain.objects.get(pk=domain.pk).live_revision_id == before
    assert storage.read_live_pointer(domain.uuid) == pointer
    assert Revision.objects.count() == 1
    assert not list((release_root / ".staging").iterdir())


def test_token_of_domain_a_cannot_write_to_domain_b(
    client: Client, domain: Domain, token: tuple[DeployToken, str]
) -> None:
    other = Domain.objects.create(hostname="anderer.example.de")
    response = post(client, token[1], make_zip(SITE), **{"X-StaticHub-Domain": other.hostname})
    assert response.status_code == 201
    assert Revision.objects.filter(domain=other).count() == 0
    assert Revision.objects.filter(domain=domain).count() == 1
    other.refresh_from_db()
    assert other.live_revision is None


def test_approval_mode_sets_draft_not_live(client: Client, approval_domain: Domain) -> None:
    _tok, plaintext = DeployToken.issue(approval_domain, "ci")
    response = post(client, plaintext, make_zip(SITE))
    assert response.status_code == 201
    assert response.json()["state"] == "draft_or_superseded"
    approval_domain.refresh_from_db()
    assert approval_domain.live_revision is None
    assert approval_domain.draft_revision is not None
    assert storage.read_live_pointer(approval_domain.uuid) is None
    second = post(client, plaintext, make_zip({**SITE, "index.html": b"v2"}))
    approval_domain.refresh_from_db()
    assert approval_domain.draft_revision is not None
    assert approval_domain.draft_revision.number == second.json()["revision"] == 2
    event = ReleaseEvent.objects.first()
    assert event is not None
    assert event.previous_revision is not None
    assert event.previous_revision.number == 1


def test_idempotent_replay_returns_same_revision(
    client: Client, domain: Domain, token: tuple[DeployToken, str]
) -> None:
    data = make_zip(SITE)
    first = post(
        client, token[1], data, **{"Idempotency-Key": "pipe-1", "X-StaticHub-Commit": "c1"}
    )
    again = post(
        client, token[1], data, **{"Idempotency-Key": "pipe-1", "X-StaticHub-Commit": "c1"}
    )
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["revision_id"] == again.json()["revision_id"]
    assert again.json()["state"] == "live"
    assert Revision.objects.count() == 1


def test_idempotency_key_with_other_data_conflicts(
    client: Client, domain: Domain, token: tuple[DeployToken, str]
) -> None:
    post(client, token[1], make_zip(SITE), **{"Idempotency-Key": "k"})
    other_data = post(client, token[1], make_zip({"x.html": b"y"}), **{"Idempotency-Key": "k"})
    assert other_data.status_code == 409
    other_commit = post(
        client, token[1], make_zip(SITE), **{"Idempotency-Key": "k", "X-StaticHub-Commit": "zzz"}
    )
    assert other_commit.status_code == 409
    assert Revision.objects.count() == 1


def test_idempotency_key_too_long(client: Client, token: tuple[DeployToken, str]) -> None:
    assert (
        post(client, token[1], make_zip(SITE), **{"Idempotency-Key": "k" * 200}).status_code == 400
    )


def test_checksum_verified(client: Client, token: tuple[DeployToken, str]) -> None:
    data = make_zip(SITE)
    good = post(client, token[1], data, **{"X-StaticHub-SHA256": hashlib.sha256(data).hexdigest()})
    assert good.status_code == 201
    bad = post(client, token[1], data, **{"X-StaticHub-SHA256": "0" * 64})
    assert bad.status_code == 400
    assert bad.json()["error"] == "checksum_mismatch"


def test_upload_size_limit(client: Client, token: tuple[DeployToken, str], settings: Any) -> None:
    settings.UPLOAD_MAX_BYTES = 50
    response = post(client, token[1], make_zip(SITE))
    assert response.status_code == 413
    assert Revision.objects.count() == 0


def test_chunked_body_without_length_is_capped(domain: Domain, settings: Any) -> None:
    import io  # noqa: PLC0415

    from apps.releases.errors import UploadTooLargeError  # noqa: PLC0415
    from apps.releases.services import UploadMeta, accept_upload  # noqa: PLC0415

    settings.UPLOAD_MAX_BYTES = 50
    tok, _ = DeployToken.issue(domain, "ci")
    with pytest.raises(UploadTooLargeError):
        accept_upload(tok, io.BytesIO(make_zip(SITE)), UploadMeta(), None)


def test_insufficient_storage_rejected_with_clear_message(
    client: Client, domain: Domain, token: tuple[DeployToken, str], settings: Any
) -> None:
    post(client, token[1], make_zip(SITE))
    settings.MIN_FREE_BYTES = 10**18
    response = post(client, token[1], make_zip({"x.html": b"new"}))
    assert response.status_code == 507
    assert "Speicherplatz" in response.json()["message"]
    domain.refresh_from_db()
    assert domain.live_revision is not None
    assert domain.live_revision.number == 1


def test_jobs(
    client: Client, token: tuple[DeployToken, str], approval_domain: Domain, settings: Any
) -> None:
    settings.ASYNC_DEPLOYMENTS = True
    plain = token[1]
    archive = make_zip(SITE)
    headers = {"Idempotency-Key": "unique"}
    response = post(client, plain, archive, **headers)
    assert response.status_code == 202
    path = response["Location"]
    assert post(client, plain, archive, **headers)["Location"] == path
    assert post(client, plain, b"other", **headers).status_code == 409
    assert not Revision.objects.exists()
    assert client.get(path).status_code == 401
    foreign = DeployToken.issue(approval_domain, "other")[1]
    assert client.get(path, HTTP_AUTHORIZATION=f"Bearer {foreign}").status_code == 404
    assert client.get(path, HTTP_AUTHORIZATION=f"Bearer {plain}").json()["status"] == "queued"
    assert jobs.run_next()
    assert not jobs.run_next()
    result = client.get(path, HTTP_AUTHORIZATION=f"Bearer {plain}").json()
    assert result["status"] == "completed"
    assert result["state"] == "live"
    assert Revision.objects.count() == 1
    assert post(client, plain, archive, **headers)["Location"] == path
    assert not jobs.run_next()


def test_job_errors(client: Client, token: tuple[DeployToken, str], settings: Any) -> None:
    settings.ASYNC_DEPLOYMENTS = True
    tok, plain = token
    assert post(client, plain, b"abc", **{"X-StaticHub-SHA256": "bad"}).status_code == 400
    assert post(client, plain, b"bad").status_code == 202
    assert jobs.run_next()
    assert DeploymentJob.objects.get().state == "failed"
    for _ in range(4):
        assert post(client, plain, make_zip(SITE)).status_code == 202
    assert post(client, plain, make_zip(SITE)).status_code == 507
    tok.revoke()
    assert jobs.run_next()
    assert DeploymentJob.objects.filter(state="failed").count() == 2
    assert not Revision.objects.exists()


def test_job_that_keeps_killing_the_worker_is_given_up(
    client: Client,
    token: tuple[DeployToken, str],
    approval_domain: Domain,
    settings: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings.ASYNC_DEPLOYMENTS = True
    other = DeployToken.issue(approval_domain, "other")[1]
    assert post(client, token[1], make_zip(SITE)).status_code == 202
    assert post(client, other, make_zip(SITE)).status_code == 202

    def killed(*_args: Any) -> None:
        raise SystemExit

    with monkeypatch.context() as patched:
        patched.setattr(jobs, "_execute", killed)
        for _ in range(3):
            with pytest.raises(SystemExit):
                jobs.run_next()
        assert DeploymentJob.objects.earliest("pk").state == "running"
        assert jobs.run_next()
    first = DeploymentJob.objects.earliest("pk")
    assert first.state == "failed"
    assert first.result["error"] == "worker_aborted"
    assert not (jobs.spool() / first.uuid.hex).exists()
    assert jobs.run_next()
    assert DeploymentJob.objects.latest("pk").state == "completed"


def test_old_staging_folders_are_removed(
    settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: Any
) -> None:
    settings.RELEASE_ROOT = tmp_path
    storage.ensure_layout()
    for name, age in (("alt", 25), ("neu", 23)):
        folder = tmp_path / ".staging" / name
        folder.mkdir()
        (folder / "datei").write_bytes(b"x")
        stamp = time.time() - age * 3600
        os.utime(folder, (stamp, stamp))

    def refuse(_path: Path) -> None:
        raise PermissionError(13, "Permission denied")

    with monkeypatch.context() as patched:
        patched.setattr(shutil, "rmtree", refuse)
        assert storage.purge_staging() == 0
    assert "Permission denied" in caplog.text
    assert storage.purge_staging() == 1
    assert [path.name for path in (tmp_path / ".staging").iterdir()] == ["neu"]


def test_job_restart_and_mode(client: Client, approval_domain: Domain, settings: Any) -> None:
    settings.ASYNC_DEPLOYMENTS = True
    plain = DeployToken.issue(approval_domain, "other")[1]
    assert post(client, plain, make_zip(SITE)).status_code == 202
    DeploymentJob.objects.update(state="running")
    assert jobs.run_next()
    approval_domain.refresh_from_db()
    assert approval_domain.draft_revision_id
    assert post(client, plain, make_zip(SITE)).status_code == 202
    approval_domain.mode = Domain.Mode.DIRECT
    approval_domain.save()
    assert jobs.run_next()
    assert DeploymentJob.objects.latest("pk").state == "failed"
    assert not storage.read_live_pointer(approval_domain.uuid)
