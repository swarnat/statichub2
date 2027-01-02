"""Tests des Review-Workers, der erwarteten Pfade und der Freigabesperre (mit Browser-Attrappe)."""

import io
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.utils import timezone

from apps.domains.models import DeployToken, Domain, DomainMembership
from apps.releases.errors import StaleReviewError
from apps.releases.models import Revision
from apps.releases.services import UploadMeta, accept_upload, approve_draft, rollback_revision
from apps.reviews import services, worker
from apps.reviews.browser_slot import BROWSER_LOCK
from apps.reviews.models import ReviewJob, ReviewPage, ReviewShot
from apps.reviews.worker import claim_next, requeue_stale_jobs, run_next_job
from tests.releases.helpers import make_zip

from .fakes import FakeRenderer, make_factory

User = get_user_model()

NAV = '<nav><a href="/">Start</a> <a href="/kontakt/">Kontakt</a></nav>'


def page(title: str, body: str = "", nav: str = NAV) -> bytes:
    return f"<!doctype html><title>{title}</title>{nav}<h1>{title}</h1><p>{body}</p>".encode()


def site(overrides: dict[str, bytes | None] | None = None) -> dict[str, bytes]:
    files: dict[str, bytes] = {
        "index.html": page("Start"),
        "kontakt/index.html": page("Kontakt"),
        "impressum.html": page("Impressum"),
        "style.css": b"body{color:black}",
    }
    for path, value in (overrides or {}).items():
        if value is None:
            files.pop(path, None)
        else:
            files[path] = value
    return files


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, settings: Any) -> None:
    settings.RELEASE_ROOT = tmp_path / "releases"
    settings.REVIEW_ROOT = tmp_path / "reviews"
    settings.MIN_FREE_BYTES = 0


@pytest.fixture
def domain(db: None) -> Domain:
    return Domain.objects.create(hostname="shop.example.de", mode=Domain.Mode.APPROVAL)


@pytest.fixture
def reviewer(domain: Domain) -> Any:
    user = User.objects.create_user("rev", password="x")
    DomainMembership.objects.create(user=user, domain=domain, can_review=True)
    return user


def deploy(domain: Domain, files: dict[str, bytes]) -> Revision:
    token, _ = DeployToken.issue(domain, "ci")
    return accept_upload(token, io.BytesIO(make_zip(files)), UploadMeta()).revision


def go_live(domain: Domain, reviewer: Any, files: dict[str, bytes], settings: Any) -> Revision:
    """Veröffentlicht einen Stand mit abgeschaltetem Gate (Ausgangslage für Vergleiche)."""
    settings.REVIEW_GATE_ENABLED = False
    rev = deploy(domain, files)
    approve_draft(reviewer, domain, rev, None)
    domain.refresh_from_db()
    return rev


def run(domain: Domain, draft: Revision, factory: Callable[..., Any] | None = None) -> ReviewJob:
    domain.refresh_from_db()
    job = services.enqueue_review(domain, draft)
    assert run_next_job(factory or make_factory())
    job.refresh_from_db()
    return job


def changes(job: ReviewJob) -> dict[str, str]:
    return {p.url: p.change_type for p in job.pages.all()}


def test_first_release_shows_all_pages_as_new(domain: Domain) -> None:
    job = run(domain, deploy(domain, site()))
    assert job.status == ReviewJob.Status.DONE
    assert job.baseline is None
    assert changes(job) == {"/": "new", "/impressum.html": "new", "/kontakt/": "new"}
    assert (job.total_pages, job.done_pages, job.attempts) == (3, 3, 1)
    assert services.unexpected_urls(job) == []
    assert job.pages.get(url="/").shots.count() == 2
    assert {s.device for s in ReviewShot.objects.all()} == {"desktop", "mobile"}
    assert any((Path(s.draft_path)).parts[0] == str(job.pk) for s in ReviewShot.objects.all())


def test_global_nav_change_surfaces_all_pages_and_expected_contact_page(
    domain: Domain, reviewer: Any, settings: Any
) -> None:
    go_live(domain, reviewer, site(), settings)
    new_nav = (
        '<nav><a href="/">Start</a> <a href="/kontakt/">Kontakt</a> <a href="/neu/">Neu</a></nav>'
    )
    files = {
        "index.html": page("Start", nav=new_nav),
        "kontakt/index.html": page("Kontakt", "neue Telefonnummer", nav=new_nav),
        "impressum.html": page("Impressum", nav=new_nav),
        "style.css": b"body{color:black}",
    }
    job = run(domain, deploy(domain, files))
    assert changes(job) == {"/": "changed", "/impressum.html": "changed", "/kontakt/": "changed"}
    links = job.pages.get(url="/impressum.html").struct["links"]
    assert links == {"added": ["/neu/"], "removed": []}
    services.set_expected_paths(reviewer, job, "/kontakt/")
    assert services.unexpected_urls(job) == ["/", "/impressum.html"]
    job.refresh_from_db()
    assert job.expected_paths == ["/kontakt/"]


def test_new_removed_and_failed_pages(domain: Domain, reviewer: Any, settings: Any) -> None:
    go_live(domain, reviewer, site(), settings)
    files = site({"impressum.html": None})
    files["datenschutz.html"] = page("Datenschutz")
    job = run(domain, deploy(domain, files))
    result = changes(job)
    assert result["/impressum.html"] == "removed"
    assert result["/datenschutz.html"] == "new"
    assert result["/"] == "unchanged"
    removed_shot = ReviewShot.objects.get(
        page__job=job, page__url="/impressum.html", device="desktop"
    )
    assert removed_shot.baseline_path
    assert not removed_shot.draft_path


def test_css_only_change_is_detected(domain: Domain, reviewer: Any, settings: Any) -> None:
    go_live(domain, reviewer, site(), settings)
    job = run(domain, deploy(domain, site({"style.css": b"body{color:red}"})))
    assert set(changes(job).values()) == {"changed"}
    assert job.pages.get(url="/").struct == {"css_only": True}
    shot = ReviewShot.objects.get(page__job=job, page__url="/", device="desktop")
    assert shot.diff_pixels > 0
    assert shot.diff_path


def test_link_target_and_form_change_visible(domain: Domain, reviewer: Any, settings: Any) -> None:
    go_live(domain, reviewer, site(), settings)
    files = site(
        {
            "index.html": b'<title>Start</title><a href="/kontakt/">Kontakt</a><form action="/neu"></form>'
        }
    )
    job = run(domain, deploy(domain, files))
    struct = job.pages.get(url="/").struct
    assert struct["forms"] == {"added": ["GET /neu"], "removed": []}
    assert struct["links"]["removed"] == ["/"]


def test_failed_screenshot_marks_page_failed_and_blocks_release(
    domain: Domain, reviewer: Any, settings: Any
) -> None:
    go_live(domain, reviewer, site(), settings)
    draft = deploy(domain, site({"style.css": b"x{}"}))
    job = run(domain, draft, make_factory(failing={"/kontakt/"}))
    assert changes(job)["/kontakt/"] == "failed"
    assert "fehlgeschlagen" in job.pages.get(url="/kontakt/").error
    settings.REVIEW_GATE_ENABLED = True
    with pytest.raises(StaleReviewError, match="fehlgeschlagen"):
        approve_draft(reviewer, domain, draft, domain.live_revision)
    # Erneuter Prüflauf: idempotent, ohne Fehler besteht der Review
    services.rerun(reviewer, job)
    assert run_next_job(make_factory())
    job.refresh_from_db()
    assert job.attempts == 2
    assert job.pages.count() == 3
    assert "failed" not in changes(job).values()


def test_collision_and_redirect_pages(domain: Domain) -> None:
    files = site()
    files["About.html"] = page("About")
    files["about.html"] = page("about")
    files["alt/index.html"] = (
        b'<title>Alt</title><meta http-equiv="refresh" content="0; url=/kontakt/">'
    )
    holder: list[FakeRenderer] = []
    job = run(domain, deploy(domain, files), make_factory(holder=holder))
    result = changes(job)
    assert result["/About.html"] == result["/about.html"] == "collision"
    assert result["/alt/"] == "new"
    alt = job.pages.get(url="/alt/")
    assert alt.redirect_to == "/kontakt/"
    assert {s.status for s in alt.shots.all()} == {"skipped"}
    rendered_urls = {url for _k, url, _d in holder[0].calls}
    assert "/alt/" not in rendered_urls
    assert "/About.html" not in rendered_urls


def test_empty_review_blocks_release(domain: Domain, reviewer: Any, settings: Any) -> None:
    settings.REVIEW_GATE_ENABLED = True
    draft = deploy(domain, {"style.css": b"x{}"})
    job = run(domain, draft)
    assert job.status == ReviewJob.Status.DONE
    assert job.total_pages == 0
    with pytest.raises(StaleReviewError, match="leer"):
        approve_draft(reviewer, domain, draft, None)


def test_gate_requires_finished_review_and_confirmation(
    domain: Domain, reviewer: Any, settings: Any
) -> None:
    go_live(domain, reviewer, site(), settings)
    settings.REVIEW_GATE_ENABLED = True
    new_nav = "<nav>neu</nav>"
    files = {k: (page(k, nav=new_nav) if k.endswith(".html") else v) for k, v in site().items()}
    draft = deploy(domain, files)
    live = domain.live_revision
    with pytest.raises(StaleReviewError, match="kein Review"):
        approve_draft(reviewer, domain, draft, live)
    job = services.enqueue_review(domain, draft)
    with pytest.raises(StaleReviewError, match="noch nicht abgeschlossen"):
        approve_draft(reviewer, domain, draft, live)
    assert run_next_job(make_factory())
    job.refresh_from_db()
    services.set_expected_paths(reviewer, job, "/kontakt/")
    with pytest.raises(StaleReviewError, match="Unerwartete Änderungen"):
        approve_draft(reviewer, domain, draft, live)
    confirmed = services.confirm_unexpected(reviewer, job)
    assert confirmed == ["/", "/impressum.html"]
    # Die Bestätigung deckt später hinzugekommene Abweichungen nicht ab
    services.set_expected_paths(reviewer, job, "")
    assert services.pending_unexpected(job) == ["/kontakt/"]
    with pytest.raises(StaleReviewError, match="/kontakt/"):
        approve_draft(reviewer, domain, draft, live)
    services.set_expected_paths(reviewer, job, "/kontakt/")
    approve_draft(reviewer, domain, draft, live)
    domain.refresh_from_db()
    assert domain.live_revision == draft


def test_confirmation_only_counts_for_its_revision_pair(
    domain: Domain, reviewer: Any, settings: Any
) -> None:
    go_live(domain, reviewer, site(), settings)
    settings.REVIEW_GATE_ENABLED = True
    first = deploy(domain, site({"style.css": b"a{}"}))
    job_one = run(domain, first)
    services.confirm_unexpected(reviewer, job_one)
    second = deploy(domain, site({"style.css": b"a{}", "index.html": page("Neu")}))
    job_two = run(domain, second)
    assert job_two.pk != job_one.pk
    assert job_two.confirmed_unexpected == []
    with pytest.raises(StaleReviewError):
        approve_draft(reviewer, domain, second, domain.live_revision)


def test_review_for_wrong_pair_does_not_count(domain: Domain, reviewer: Any, settings: Any) -> None:

    other = go_live(domain, reviewer, site(), settings)
    current = deploy(domain, site({"style.css": b"zz{}"}))
    approve_draft(reviewer, domain, current, other)
    settings.REVIEW_GATE_ENABLED = True
    draft = deploy(domain, site())
    run(domain, draft)
    rollback_revision(reviewer, domain, other)
    with pytest.raises(StaleReviewError, match="kein Review"):
        approve_draft(reviewer, domain, draft, other)


def test_expected_path_normalization_and_matching() -> None:
    assert services.normalize_expected("kontakt/\n /impressum.html \n\n/produkte/*\n/") == [
        "/kontakt/",
        "/impressum.html",
        "/produkte/*",
        "/",
    ]
    assert services.normalize_expected("/a\n/a") == ["/a"]
    expected = ["/kontakt/", "/produkte/*"]
    assert services.is_expected("/kontakt/", expected)
    assert services.is_expected("/produkte/x/y.html", expected)
    assert not services.is_expected("/kontakt/x", expected)
    assert not services.is_expected("/", expected)


def test_permissions_on_review_actions(domain: Domain, reviewer: Any) -> None:
    job = run(domain, deploy(domain, site()))
    nobody = User.objects.create_user("nobody", password="x")
    for action in (
        lambda: services.set_expected_paths(nobody, job, "/"),
        lambda: services.confirm_unexpected(nobody, job),
        lambda: services.rerun(nobody, job),
    ):
        with pytest.raises(PermissionDenied):
            action()


def test_confirm_needs_finished_job_and_rerun_refused_while_running(
    domain: Domain, reviewer: Any
) -> None:
    job = services.enqueue_review(domain, deploy(domain, site()))
    with pytest.raises(services.ReviewError, match="noch nicht abgeschlossen"):
        services.confirm_unexpected(reviewer, job)
    ReviewJob.objects.filter(pk=job.pk).update(status=ReviewJob.Status.RUNNING)
    job.refresh_from_db()
    with pytest.raises(services.ReviewError, match="läuft gerade"):
        services.rerun(reviewer, job)


def test_enqueue_is_idempotent(domain: Domain) -> None:
    draft = deploy(domain, site())
    first = services.enqueue_review(domain, draft)
    again = services.enqueue_review(domain, draft)
    assert first.pk == again.pk
    assert ReviewJob.objects.count() == 1


def test_upload_in_approval_mode_enqueues_job(
    domain: Domain, django_capture_on_commit_callbacks: Any
) -> None:
    with django_capture_on_commit_callbacks(execute=True):
        draft = deploy(domain, site())
    job = ReviewJob.objects.get()
    assert job.draft == draft
    assert job.status == ReviewJob.Status.QUEUED


def test_worker_queue_semantics(domain: Domain) -> None:
    assert run_next_job(make_factory()) is False
    job = services.enqueue_review(domain, deploy(domain, site()))
    claimed = claim_next()
    assert claimed is not None
    assert claimed.pk == job.pk
    assert claimed.status == ReviewJob.Status.RUNNING
    assert claim_next() is None
    assert requeue_stale_jobs() == 0
    ReviewJob.objects.filter(pk=job.pk).update(heartbeat_at=timezone.now() - timedelta(hours=1))
    assert requeue_stale_jobs() == 1
    assert run_next_job(make_factory())
    job.refresh_from_db()
    assert job.status == ReviewJob.Status.DONE
    assert job.attempts == 2


def test_job_without_progress_is_given_up(domain: Domain, reviewer: Any, settings: Any) -> None:
    settings.REVIEW_GATE_ENABLED = True
    job = services.enqueue_review(domain, deploy(domain, site()))

    def crash() -> int:
        assert claim_next() is not None
        ReviewJob.objects.update(heartbeat_at=timezone.now() - timedelta(hours=1))
        return requeue_stale_jobs()

    assert [crash(), crash(), crash()] == [1, 1, 0]
    job.refresh_from_db()
    assert job.status == ReviewJob.Status.FAILED
    assert "ohne Fortschritt" in job.error
    assert claim_next() is None
    # Von Hand neu gestartet beginnt die Zählung von vorn, jede fertige Seite setzt sie zurück.
    services.rerun(reviewer, job)
    assert crash() == 1
    assert run_next_job(make_factory())
    job.refresh_from_db()
    assert (job.status, job.crashes) == (ReviewJob.Status.DONE, 0)


def test_infrastructure_error_marks_job_failed(
    domain: Domain, reviewer: Any, settings: Any
) -> None:
    from contextlib import contextmanager  # noqa: PLC0415

    @contextmanager
    def broken(_roots: dict[str, Path]):  # type: ignore[no-untyped-def]
        raise RuntimeError("Browser startet nicht")
        yield

    settings.REVIEW_GATE_ENABLED = True
    draft = deploy(domain, site())
    job = services.enqueue_review(domain, draft)
    assert run_next_job(broken)
    job.refresh_from_db()
    assert job.status == ReviewJob.Status.FAILED
    assert "Browser startet nicht" in job.error
    with pytest.raises(StaleReviewError, match="fehlgeschlagen"):
        approve_draft(reviewer, domain, draft, None)


def test_too_many_pages_fails_job(domain: Domain, settings: Any) -> None:
    settings.REVIEW_MAX_PAGES = 2
    job = services.enqueue_review(domain, deploy(domain, site()))
    run_next_job(make_factory())
    job.refresh_from_db()
    assert job.status == ReviewJob.Status.FAILED
    assert "Zu viele Seiten" in job.error


def test_rerun_deletes_old_results_and_files(domain: Domain, reviewer: Any, settings: Any) -> None:
    job = run(domain, deploy(domain, site()))
    folder = Path(settings.REVIEW_ROOT) / str(job.pk)
    assert folder.exists()
    services.rerun(reviewer, job)
    assert not folder.exists()
    job.refresh_from_db()
    assert (job.status, job.pages.count(), job.confirmed_unexpected) == ("queued", 0, [])


def test_summary_counts(domain: Domain) -> None:
    job = run(domain, deploy(domain, site()))
    assert services.summary(job) == {"new": 3}
    assert ReviewPage.objects.filter(job=job, processed=True).count() == 3
    assert str(job).startswith("Review")
    assert str(job.pages.first()).startswith("/")
    assert "desktop" in str(ReviewShot.objects.first())


def test_cache_exact_revision(domain: Domain, reviewer: Any, settings: Any) -> None:
    base = deploy(domain, site())
    initial = run(domain, base)
    approve_draft(reviewer, domain, base, None)
    domain.refresh_from_db()
    draft = deploy(domain, site({"style.css": b"new{}"}))
    calls: list[FakeRenderer] = []
    job = run(domain, draft, make_factory(holder=calls))
    assert len(calls[0].calls) == 6
    assert all(key == draft.uuid.hex for key, _, _ in calls[0].calls)
    assert set(changes(job).values()) == {"changed"}
    shot = job.pages.get(url="/").shots.get(device="desktop")
    (settings.REVIEW_ROOT / shot.baseline_path).write_bytes(b"corrupt")
    calls.clear()
    run(domain, deploy(domain, site()), make_factory(holder=calls))
    assert len(calls[0].calls) == 7
    assert (base.uuid.hex, "/", "desktop") in calls[0].calls
    assert initial.pages.count() == 3
    settings.REVIEW_CACHE_VERSION = "new fonts"
    calls.clear()
    run(domain, deploy(domain, site()), make_factory(holder=calls))
    assert len(calls[0].calls) == 12


def test_resume_partial_job(domain: Domain, settings: Any) -> None:
    job = run(domain, deploy(domain, site()))
    keep = job.pages.get(url="/")
    partial = job.pages.get(url="/kontakt/")
    partial.processed = False
    partial.save()
    partial.shots.get(device="desktop").delete()
    lost = job.pages.get(url="/impressum.html").shots.get(device="mobile")
    (settings.REVIEW_ROOT / lost.draft_path).unlink()
    job.status = ReviewJob.Status.RUNNING
    job.heartbeat_at = timezone.now() - timedelta(hours=1)
    job.save()
    holder: list[FakeRenderer] = []
    assert run_next_job(make_factory(holder=holder))
    assert len(holder[0].calls) == 4
    assert all(url != "/" for _, url, _ in holder[0].calls)
    job.refresh_from_db()
    assert job.pages.get(url="/").pk == keep.pk
    assert (job.status, job.done_pages, job.attempts) == ("done", 3, 2)
    assert ReviewShot.objects.filter(page__job=job).count() == 6


def test_old_attempt_cannot_commit(domain: Domain) -> None:
    job = services.enqueue_review(domain, deploy(domain, site()))
    old = claim_next()
    assert old
    ReviewJob.objects.filter(pk=job.pk).update(heartbeat_at=timezone.now() - timedelta(hours=1))
    assert run_next_job(make_factory())
    with pytest.raises(ReviewJob.DoesNotExist):
        worker._execute(old, make_factory())
    job.refresh_from_db()
    assert job.status == "done"
    assert job.pages.count() == 3


def test_foreign_revision_rejected(domain: Domain) -> None:
    other = Domain.objects.create(hostname="different.example.net", mode=Domain.Mode.APPROVAL)
    job = ReviewJob.objects.create(domain=domain, draft=deploy(other, site()))
    calls: list[FakeRenderer] = []
    assert run_next_job(make_factory(holder=calls))
    job.refresh_from_db()
    assert job.status == "failed"
    assert not calls


def test_shared_browser_reservation(domain: Domain) -> None:
    job = services.enqueue_review(domain, deploy(domain, site()))
    other = connection.copy()
    try:
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [BROWSER_LOCK])
            assert cursor.fetchone()[0]
        assert not run_next_job(make_factory())
        job.refresh_from_db()
        assert job.status == ReviewJob.Status.QUEUED
        assert job.attempts == 0
    finally:
        other.close()
    assert run_next_job(make_factory())
    job.refresh_from_db()
    assert job.status == ReviewJob.Status.DONE
    assert job.attempts == 1
