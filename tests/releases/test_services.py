"""Tests für Rollback, Wiederherstellung, Unveränderlichkeit und Konkurrenz."""

import io
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection

from apps.domains.models import DeployToken, Domain, DomainMembership
from apps.releases import blobs, storage
from apps.releases.errors import RollbackError
from apps.releases.models import ImmutableRevisionError, ReleaseEvent, Revision
from apps.releases.services import (
    UploadMeta,
    accept_upload,
    reconcile,
    rollback_revision,
    rollback_revision_as_operator,
)

from .helpers import SITE, make_zip

User = get_user_model()


def upload(token: DeployToken, html: bytes, key: str | None = None) -> Revision:
    data = make_zip({**SITE, "index.html": html})
    return accept_upload(token, io.BytesIO(data), UploadMeta(idempotency_key=key)).revision


@pytest.fixture
def two_revisions(domain: Domain, token: tuple[DeployToken, str]) -> tuple[Revision, Revision]:
    return upload(token[0], b"v1"), upload(token[0], b"v2")


def test_revisions_are_immutable(two_revisions: tuple[Revision, Revision]) -> None:
    first, _ = two_revisions
    first.git_commit = "x"
    with pytest.raises(ImmutableRevisionError):
        first.save()
    with pytest.raises(ImmutableRevisionError):
        first.delete()
    assert str(first).endswith("#1")


def test_rollback_restores_files(
    domain: Domain, two_revisions: tuple[Revision, Revision], release_root: Path
) -> None:
    first, second = two_revisions
    admin = User.objects.create_superuser("root", password="x")
    rollback_revision(admin, domain, first)
    domain.refresh_from_db()
    assert domain.live_revision == first
    assert (storage.live_path(domain.uuid) / "index.html").read_bytes() == b"v1"
    event = ReleaseEvent.objects.first()
    assert event is not None
    assert event.action == ReleaseEvent.Action.ROLLBACK
    assert event.actor_user == admin
    assert event.previous_revision == second
    assert Revision.objects.count() == 2


def test_rollback_requires_permission(
    domain: Domain, two_revisions: tuple[Revision, Revision]
) -> None:
    plain = User.objects.create_user("u", password="x")
    with pytest.raises(PermissionDenied):
        rollback_revision(plain, domain, two_revisions[0])
    DomainMembership.objects.create(user=plain, domain=domain, can_view_stats=True)
    with pytest.raises(PermissionDenied):
        rollback_revision(plain, domain, two_revisions[0])
    DomainMembership.objects.filter(user=plain).update(can_review=True)
    rollback_revision(plain, domain, two_revisions[0])


def test_rollback_errors(domain: Domain, two_revisions: tuple[Revision, Revision]) -> None:
    with pytest.raises(RollbackError, match="bereits live"):
        rollback_revision_as_operator(domain, two_revisions[1])
    other = Domain.objects.create(hostname="b.example.de")
    other_token, _ = DeployToken.issue(other, "ci")
    foreign = upload(other_token, b"x")
    with pytest.raises(RollbackError, match="gehört nicht"):
        rollback_revision_as_operator(domain, foreign)


def test_rollback_command(domain: Domain, two_revisions: tuple[Revision, Revision]) -> None:
    call_command("rollback_domain", "verein.example.de", "1")
    domain.refresh_from_db()
    assert domain.live_revision == two_revisions[0]
    with pytest.raises(CommandError):
        call_command("rollback_domain", "verein.example.de", "1")
    with pytest.raises(CommandError):
        call_command("rollback_domain", "nope.example.de", "1")


def test_reconcile_unchanged(domain: Domain, two_revisions: tuple[Revision, Revision]) -> None:
    assert reconcile(domain) == "unchanged"
    fresh = Domain.objects.create(hostname="leer.example.de")
    assert reconcile(fresh) == "unchanged"


def test_reconcile_after_crash_between_switch_and_commit(
    domain: Domain, two_revisions: tuple[Revision, Revision]
) -> None:
    """Zeiger zeigt schon auf Revision 1, die Datenbank kennt noch Revision 2."""
    first, second = two_revisions
    storage.set_live_pointer(domain.uuid, first.uuid)
    domain.refresh_from_db()
    assert domain.live_revision == second
    assert reconcile(domain) == "recovered"
    domain.refresh_from_db()
    assert domain.live_revision == first
    assert ReleaseEvent.objects.first().action == ReleaseEvent.Action.RECOVERED  # type: ignore[union-attr]


def test_reconcile_repairs_missing_or_unknown_pointer(
    domain: Domain, two_revisions: tuple[Revision, Revision], release_root: Path
) -> None:
    _first, second = two_revisions
    storage.live_path(domain.uuid).unlink()
    assert reconcile(domain) == "repaired"
    assert storage.read_live_pointer(domain.uuid) == second.uuid
    storage.set_live_pointer(domain.uuid, uuid.uuid4())
    assert reconcile(domain) == "repaired"
    assert storage.read_live_pointer(domain.uuid) == second.uuid


def test_reconcile_command(
    domain: Domain, two_revisions: tuple[Revision, Revision], capsys: pytest.CaptureFixture[str]
) -> None:
    call_command("reconcile_releases")
    assert "verein.example.de: unchanged" in capsys.readouterr().out


def test_failed_switch_restores_pointer(
    domain: Domain,
    token: tuple[DeployToken, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = upload(token[0], b"v1")

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("DB-Ausfall")

    monkeypatch.setattr(ReleaseEvent.objects, "create", boom)
    with pytest.raises(RuntimeError):
        upload(token[0], b"v2")
    assert storage.read_live_pointer(domain.uuid) == first.uuid
    domain.refresh_from_db()
    assert domain.live_revision == first
    assert Revision.objects.count() == 1


def test_read_live_pointer_without_link(domain: Domain) -> None:
    assert storage.read_live_pointer(uuid.uuid4()) is None


def test_artifact_path_validates_hash() -> None:
    with pytest.raises(ValueError, match="Hash"):
        storage.artifact_path(uuid.uuid4(), "../etc")


@pytest.mark.django_db(transaction=True)
def test_concurrent_uploads_are_serialized(domain: Domain) -> None:
    tok, _ = DeployToken.issue(domain, "ci")

    def run(i: int) -> int:
        try:
            return upload(tok, f"v{i}".encode()).number
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=5) as pool:
        numbers = sorted(pool.map(run, range(5)))
    assert numbers == [1, 2, 3, 4, 5]
    domain.refresh_from_db()
    assert domain.live_revision is not None
    assert domain.live_revision.number == 5
    assert storage.read_live_pointer(domain.uuid) == domain.live_revision.uuid


def test_layout_uses_uuids_per_domain_and_survives_hostname_change(
    domain: Domain, two_revisions: tuple[Revision, Revision], release_root: Path
) -> None:
    first, second = two_revisions
    other = Domain.objects.create(hostname="b.example.de")
    other_token, _ = DeployToken.issue(other, "ci")
    upload(other_token, b"andere")
    domain_dir = release_root / "domains" / str(domain.uuid)
    assert sorted(p.name for p in (domain_dir / "revisions").iterdir()) == sorted(
        [str(first.uuid), str(second.uuid)]
    )
    assert (
        release_root / "domains" / str(other.uuid) / "live" / "index.html"
    ).read_bytes() == b"andere"
    assert domain.hostname not in {p.name for p in release_root.rglob("*")}

    domain.refresh_from_db()
    domain.hostname = "neu.example.de"
    domain.save()
    assert (storage.live_path(domain.uuid) / "index.html").read_bytes() == b"v2"
    assert reconcile(domain) == "unchanged"
    rollback_revision_as_operator(domain, first)
    assert (storage.live_path(domain.uuid) / "index.html").read_bytes() == b"v1"


def test_reconcile_relinks_all_revisions(
    domain: Domain, two_revisions: tuple[Revision, Revision], release_root: Path
) -> None:
    first, _second = two_revisions
    storage.revision_path(domain.uuid, first.uuid).unlink()
    assert reconcile(domain) == "unchanged"
    assert (storage.revision_path(domain.uuid, first.uuid) / "index.html").read_bytes() == b"v1"


def test_domain_scoped_links(
    domain: Domain, token: tuple[DeployToken, str], approval_domain: Domain
) -> None:
    one = upload(token[0], b"v1")
    two = upload(token[0], b"v2")
    other = upload(DeployToken.issue(approval_domain, "ci")[0], b"v1")
    assert one.artifact_hash == other.artifact_hash
    old = storage.revision_path(domain.uuid, one.uuid)
    new = storage.revision_path(domain.uuid, two.uuid)
    foreign = storage.revision_path(approval_domain.uuid, other.uuid)
    assert (old / "a.css").samefile(new / "a.css")
    assert not (old / "index.html").samefile(new / "index.html")
    assert not (old / "a.css").samefile(foreign / "a.css")
    assert not (old / "a.css").stat().st_mode & 0o222


@pytest.mark.parametrize("damage", ["symlink", "bytes", "writable"])
def test_damaged_pool_rejected(domain: Domain, token: tuple[DeployToken, str], damage: str) -> None:
    rev = upload(token[0], b"v1")
    original = storage.live_path(domain.uuid) / "a.css"
    digest = blobs.checksum(original)
    blob = storage.root() / "blobs" / domain.uuid.hex / digest[:2] / digest
    blob.unlink()
    if damage == "symlink":
        blob.symlink_to(original)
    else:
        blob.write_bytes(b"y{}" if damage == "bytes" else b"x{}")
        if damage == "bytes":
            blob.chmod(0o444)
    with pytest.raises(blobs.ArtifactIntegrityError):
        upload(token[0], b"v2")
    assert storage.read_live_pointer(domain.uuid) == rev.uuid
    assert original.read_bytes() == b"x{}"


def test_upgrade_shared_legacy(
    domain: Domain, token: tuple[DeployToken, str], approval_domain: Domain
) -> None:
    first = upload(token[0], b"old")
    second = upload(DeployToken.issue(approval_domain, "ci")[0], b"old")
    legacy = storage.root() / "artifacts" / first.artifact_hash
    shutil.copytree(storage.artifact_path(domain.uuid, first.artifact_hash), legacy)
    for rev in (first, second):
        shutil.rmtree(storage.artifact_path(rev.domain.uuid, rev.artifact_hash))
        link = storage.revision_path(rev.domain.uuid, rev.uuid)
        link.unlink()
        link.symlink_to(legacy)
    shutil.rmtree(storage.root() / "blobs")
    call_command("scope_artifacts")
    call_command("scope_artifacts")
    left = storage.live_path(domain.uuid) / "a.css"
    right = storage.revision_path(approval_domain.uuid, second.uuid) / "a.css"
    assert left.read_bytes() == right.read_bytes() == b"x{}"
    assert not left.samefile(right)
    assert not left.samefile(legacy / "a.css")
