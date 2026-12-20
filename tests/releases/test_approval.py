"""Tests für Freigabemodus: Draft, Freigabe, Verwerfen, Konkurrenz."""

import io
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import connection

from apps.domains.models import DeployToken, Domain, DomainMembership
from apps.releases import services, storage
from apps.releases.errors import NoDraftError, RollbackError, StaleReviewError
from apps.releases.models import ReleaseEvent, Revision, RevisionReport
from apps.releases.services import (
    UploadMeta,
    accept_upload,
    approve_draft,
    discard_draft,
)

from .helpers import SITE, make_zip

User = get_user_model()


def upload(token: DeployToken, html: bytes, key: str | None = None) -> Revision:
    data = make_zip({**SITE, "index.html": html})
    return accept_upload(token, io.BytesIO(data), UploadMeta(idempotency_key=key)).revision


@pytest.fixture
def reviewer(approval_domain: Domain) -> Any:
    user = User.objects.create_user("rev", password="x")
    DomainMembership.objects.create(user=user, domain=approval_domain, can_review=True)
    return user


@pytest.fixture
def tok(approval_domain: Domain) -> DeployToken:
    return DeployToken.issue(approval_domain, "ci")[0]


def test_upload_becomes_draft_and_replaces_previous(
    approval_domain: Domain, tok: DeployToken
) -> None:
    first = upload(tok, b"v1")
    approval_domain.refresh_from_db()
    assert approval_domain.draft_revision == first
    second = upload(tok, b"v2")
    approval_domain.refresh_from_db()
    assert approval_domain.draft_revision == second
    assert Revision.objects.filter(domain=approval_domain).count() == 2  # alter Draft bleibt
    assert approval_domain.live_revision is None
    assert RevisionReport.objects.filter(revision=first).exists()


def test_approve_goes_live_and_clears_draft(
    approval_domain: Domain,
    tok: DeployToken,
    reviewer: User,  # type: ignore[valid-type]
) -> None:
    draft = upload(tok, b"v1")
    approve_draft(reviewer, approval_domain, draft, None)
    approval_domain.refresh_from_db()
    assert approval_domain.live_revision == draft
    assert approval_domain.draft_revision is None
    assert (storage.live_path(approval_domain.uuid) / "index.html").read_bytes() == b"v1"
    event = ReleaseEvent.objects.first()
    assert event is not None
    assert (event.action, event.actor_user) == (ReleaseEvent.Action.APPROVED, reviewer)


def test_approve_requires_review_right(approval_domain: Domain, tok: DeployToken) -> None:
    draft = upload(tok, b"v1")
    plain = User.objects.create_user("plain", password="x")
    with pytest.raises(PermissionDenied):
        approve_draft(plain, approval_domain, draft, None)
    with pytest.raises(PermissionDenied):
        discard_draft(plain, approval_domain, draft)
    approval_domain.refresh_from_db()
    assert approval_domain.live_revision is None


def test_approve_stale_draft_fails_cleanly(
    approval_domain: Domain,
    tok: DeployToken,
    reviewer: User,  # type: ignore[valid-type]
) -> None:
    old = upload(tok, b"v1")
    new = upload(tok, b"v2")
    with pytest.raises(StaleReviewError, match="ersetzt"):
        approve_draft(reviewer, approval_domain, old, None)
    approval_domain.refresh_from_db()
    assert approval_domain.live_revision is None
    assert approval_domain.draft_revision == new


def test_approve_stale_baseline_fails_cleanly(
    approval_domain: Domain,
    tok: DeployToken,
    reviewer: User,  # type: ignore[valid-type]
) -> None:
    first = upload(tok, b"v1")
    approve_draft(reviewer, approval_domain, first, None)
    second = upload(tok, b"v2")
    # Review lief gegen "kein Live-Stand", inzwischen ist Revision 1 live
    with pytest.raises(StaleReviewError, match="Live-Stand"):
        approve_draft(reviewer, approval_domain, second, None)
    approve_draft(reviewer, approval_domain, second, first)
    approval_domain.refresh_from_db()
    assert approval_domain.live_revision == second


def test_approve_fails_after_live_changed_by_rollback(
    approval_domain: Domain,
    tok: DeployToken,
    reviewer: User,  # type: ignore[valid-type]
) -> None:
    first = upload(tok, b"v1")
    approve_draft(reviewer, approval_domain, first, None)
    second = upload(tok, b"v2")
    approve_draft(reviewer, approval_domain, second, first)
    third = upload(tok, b"v3")
    services.rollback_revision(reviewer, approval_domain, first)
    with pytest.raises(StaleReviewError):
        approve_draft(reviewer, approval_domain, third, second)


def test_approve_without_draft(
    approval_domain: Domain,
    tok: DeployToken,
    reviewer: User,  # type: ignore[valid-type]
) -> None:
    draft = upload(tok, b"v1")
    approve_draft(reviewer, approval_domain, draft, None)
    with pytest.raises(NoDraftError):
        approve_draft(reviewer, approval_domain, draft, None)
    with pytest.raises(NoDraftError):
        discard_draft(reviewer, approval_domain, draft)


def test_config_change_blocks_approval(
    approval_domain: Domain,
    tok: DeployToken,
    reviewer: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draft = upload(tok, b"v1")
    monkeypatch.setattr(services, "current_config_snapshot", lambda _d: {"endpoints": ["neu"]})
    with pytest.raises(StaleReviewError, match="Funktionskonfiguration"):
        approve_draft(reviewer, approval_domain, draft, None)
    monkeypatch.setattr(services, "_extra_blockers", lambda *_a: ["Review unvollständig."])
    monkeypatch.setattr(services, "current_config_snapshot", lambda _d: {})
    with pytest.raises(StaleReviewError, match="unvollständig"):
        approve_draft(reviewer, approval_domain, draft, None)


def test_discard_keeps_history(
    approval_domain: Domain,
    tok: DeployToken,
    reviewer: User,  # type: ignore[valid-type]
) -> None:
    draft = upload(tok, b"v1")
    discard_draft(reviewer, approval_domain, draft)
    approval_domain.refresh_from_db()
    assert approval_domain.draft_revision is None
    assert approval_domain.live_revision is None
    assert Revision.objects.filter(pk=draft.pk).exists()
    assert ReleaseEvent.objects.first().action == ReleaseEvent.Action.DISCARDED  # type: ignore[union-attr]
    other = upload(tok, b"v2")
    with pytest.raises(StaleReviewError):
        discard_draft(reviewer, approval_domain, draft)
    assert approval_domain.revisions.count() == 2
    assert other.number == 2


def test_failed_upload_keeps_draft(approval_domain: Domain, tok: DeployToken) -> None:
    draft = upload(tok, b"v1")
    with pytest.raises(Exception, match="Archiv"):
        accept_upload(tok, io.BytesIO(b"kaputt"), UploadMeta())
    approval_domain.refresh_from_db()
    assert approval_domain.draft_revision == draft


def test_repeated_upload_with_same_key_is_idempotent_for_drafts(
    approval_domain: Domain, tok: DeployToken
) -> None:
    first = upload(tok, b"v1", key="k1")
    again = upload(tok, b"v1", key="k1")
    assert first.pk == again.pk
    assert approval_domain.revisions.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_uploads_leave_exactly_one_draft(approval_domain: Domain) -> None:
    tok, _ = DeployToken.issue(approval_domain, "ci")

    def run(i: int) -> int:
        try:
            return upload(tok, f"v{i}".encode()).number
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=5) as pool:
        numbers = sorted(pool.map(run, range(5)))
    assert numbers == [1, 2, 3, 4, 5]
    approval_domain.refresh_from_db()
    assert approval_domain.draft_revision is not None
    assert approval_domain.draft_revision.number == 5
    assert approval_domain.live_revision is None


@pytest.mark.django_db(transaction=True)
def test_approval_races_with_new_upload(approval_domain: Domain) -> None:
    tok, _ = DeployToken.issue(approval_domain, "ci")
    user = User.objects.create_user("rev", password="x")
    DomainMembership.objects.create(user=user, domain=approval_domain, can_review=True)
    draft = upload(tok, b"v1")
    results: list[str] = []

    def approve() -> None:
        try:
            approve_draft(user, approval_domain, draft, None)
            results.append("approved")
        except StaleReviewError:
            results.append("stale")
        finally:
            connection.close()

    def new_upload() -> None:
        try:
            upload(tok, b"v2")
            results.append("uploaded")
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda f: f(), [approve, new_upload]))
    approval_domain.refresh_from_db()
    assert "uploaded" in results
    if "approved" in results:
        assert approval_domain.live_revision == draft
        assert approval_domain.draft_revision is not None  # der neue Upload ist jetzt Draft
        assert approval_domain.draft_revision.number == 2
    else:
        assert results.count("stale") == 1
        assert approval_domain.live_revision is None
        assert approval_domain.draft_revision is not None
        assert approval_domain.draft_revision.number == 2


def test_unpublished_rollback_denied(
    approval_domain: Domain, tok: DeployToken, reviewer: Any
) -> None:
    first = upload(tok, b"first")
    second = upload(tok, b"second")
    for revision in (first, second):
        with pytest.raises(RollbackError):
            services.rollback_revision(reviewer, approval_domain, revision, allow_missing=True)
    discard_draft(reviewer, approval_domain, second)
    with pytest.raises(RollbackError):
        services.rollback_revision_as_operator(approval_domain, second, allow_missing=True)
    assert storage.read_live_pointer(approval_domain.uuid) is None
