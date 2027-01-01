"""Portal: Tab "Visueller Review" mit Rechten, Filtern, Bildauslieferung und Bestätigung."""

import dataclasses
import io
from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from apps.domains.models import DeployToken, Domain, DomainMembership
from apps.releases.models import Revision
from apps.releases.services import UploadMeta, accept_upload, approve_draft
from apps.reviews import services
from apps.reviews.models import ReviewJob, ReviewShot
from apps.reviews.worker import run_next_job
from tests.releases.helpers import make_zip
from tests.reviews.fakes import make_factory

User = get_user_model()
HX = {"HX-Request": "true"}


def page(title: str, nav: str = "<nav>n</nav>") -> bytes:
    return f"<title>{title}</title>{nav}<h1>{title}</h1>".encode()


def site(nav: str = "<nav>n</nav>") -> dict[str, bytes]:
    return {
        "index.html": page("Start", nav),
        "kontakt/index.html": page("Kontakt", nav),
        "style.css": b"a{}",
    }


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, settings: Any) -> None:
    settings.RELEASE_ROOT = tmp_path / "releases"
    settings.REVIEW_ROOT = tmp_path / "reviews"
    settings.MIN_FREE_BYTES = 0
    settings.REVIEW_GATE_ENABLED = False


@pytest.fixture
def domain(db: None) -> Domain:
    return Domain.objects.create(hostname="shop.example.de", mode=Domain.Mode.APPROVAL)


@pytest.fixture
def reviewer(domain: Domain) -> Any:
    user = User.objects.create_user("rev", password="x")
    DomainMembership.objects.create(user=user, domain=domain, can_review=True)
    return user


@pytest.fixture
def client(reviewer: Any) -> Client:
    c = Client()
    c.force_login(reviewer)
    return c


def deploy(domain: Domain, files: dict[str, bytes]) -> Revision:
    token, _ = DeployToken.issue(domain, "ci")
    return accept_upload(token, io.BytesIO(make_zip(files)), UploadMeta()).revision


def base(domain: Domain, suffix: str = "") -> str:
    return f"/domains/{domain.uuid}/review/{suffix}"


@pytest.fixture
def finished(domain: Domain, reviewer: Any) -> ReviewJob:
    approve_draft(reviewer, domain, deploy(domain, site()), None)
    domain.refresh_from_db()
    deploy(domain, site("<nav>neu</nav>"))
    domain.refresh_from_db()
    job = services.enqueue_review(domain, domain.draft_revision)  # type: ignore[arg-type]
    assert run_next_job(make_factory())
    job.refresh_from_db()
    return job


def test_tab_visible_only_with_review_right(domain: Domain, client: Client) -> None:
    assert "Visueller Review" in client.get(f"/domains/{domain.uuid}/").content.decode()
    stats = User.objects.create_user("stats", password="x")
    DomainMembership.objects.create(user=stats, domain=domain, can_view_stats=True)
    other = Client()
    other.force_login(stats)
    assert "Visueller Review" not in other.get(f"/domains/{domain.uuid}/").content.decode()
    for suffix in ("", "status/"):
        assert other.get(base(domain, suffix)).status_code == 403
    assert other.post(base(domain, "start/")).status_code == 403


def test_without_draft_and_start_flow(domain: Domain, client: Client) -> None:
    assert "keinen aktiven Entwurf" in client.get(base(domain)).content.decode()
    client.post(base(domain, "start/"), follow=True)  # ohne Draft: Fehlermeldung, kein Job
    assert ReviewJob.objects.count() == 0
    deploy(domain, site())
    assert "Review starten" in client.get(base(domain)).content.decode()
    response = client.post(base(domain, "start/"), headers=HX)
    assert response.status_code == 200
    assert ReviewJob.objects.get().status == "queued"
    html = client.get(base(domain)).content.decode()
    assert "Warteschlange" in html or "queued" in html.lower() or "wartet" in html.lower()
    status = client.get(base(domain, "status/"), headers=HX)
    assert 'hx-trigger="every 3s"' in status.content.decode()
    assert "HX-Refresh" not in status


def test_finished_review_overview_and_filters(
    domain: Domain, client: Client, finished: ReviewJob
) -> None:
    html = client.get(base(domain)).content.decode()
    assert "/kontakt/" in html
    assert "Erwartete Pfade" in html
    assert "unerwartet" in html
    only_new = client.get(base(domain) + "?type=new").content.decode()
    assert "Keine Seiten für diesen Filter" in only_new
    changed = client.get(base(domain) + "?type=changed&device=mobile").content.decode()
    assert "/kontakt/" in changed
    junk = client.get(base(domain) + "?type=<x>&device=evil")
    assert junk.status_code == 200
    assert "<x>" not in junk.content.decode()
    status = client.get(base(domain, "status/"), headers=HX)
    assert status["HX-Refresh"] == "true"


def test_expected_confirm_rerun_via_portal(
    domain: Domain, client: Client, finished: ReviewJob
) -> None:
    client.post(base(domain, "expected/"), {"paths": "/kontakt/"}, headers=HX)
    finished.refresh_from_db()
    assert finished.expected_paths == ["/kontakt/"]
    html = client.get(base(domain)).content.decode()
    assert "Unerwartete Änderungen bestätigen" in html
    client.post(base(domain, "confirm/"), headers=HX)
    finished.refresh_from_db()
    assert finished.confirmed_unexpected == ["/"]
    assert "Alle bestätigt" in client.get(base(domain)).content.decode()
    client.post(base(domain, "rerun/"))  # Non-HTMX: Redirect
    finished.refresh_from_db()
    assert finished.status == "queued"
    # Bestätigen vor Abschluss wird mit Meldung abgelehnt
    response = client.post(base(domain, "confirm/"), follow=True)
    assert "noch nicht abgeschlossen" in response.content.decode()


def test_review_actions_without_right_are_forbidden(domain: Domain, finished: ReviewJob) -> None:
    other_user = User.objects.create_user("x", password="x")
    DomainMembership.objects.create(user=other_user, domain=domain, can_view_stats=True)
    other = Client()
    other.force_login(other_user)
    for suffix in ("expected/", "confirm/", "rerun/"):
        assert other.post(base(domain, suffix), {"paths": "/"}).status_code == 403
    page_id = finished.pages.first().pk  # type: ignore[union-attr]
    assert other.get(base(domain, f"pages/{page_id}/")).status_code == 403
    shot = ReviewShot.objects.first()
    assert shot is not None
    assert other.get(base(domain, f"shots/{shot.pk}/draft.png")).status_code == 403
    finished.refresh_from_db()
    assert finished.expected_paths == []


def test_other_domains_review_is_not_reachable(domain: Domain, finished: ReviewJob) -> None:
    foreign = Domain.objects.create(hostname="other.example.de", mode=Domain.Mode.APPROVAL)
    user = User.objects.create_user("fx", password="x")
    DomainMembership.objects.create(user=user, domain=foreign, can_review=True)
    client = Client()
    client.force_login(user)
    shot = ReviewShot.objects.first()
    assert shot is not None
    # Bild aus Domain A über die Domain-URL von B abrufen: 404
    assert (
        client.get(f"/domains/{foreign.uuid}/review/shots/{shot.pk}/draft.png").status_code == 404
    )
    # Domain A selbst ist nicht sichtbar
    assert client.get(base(domain)).status_code in {403, 404}
    assert client.get(base(domain, f"shots/{shot.pk}/draft.png")).status_code in {403, 404}


def test_start_page_shot_appears_next_to_the_draft(
    domain: Domain, client: Client, finished: ReviewJob, settings: Any
) -> None:
    shot = ReviewShot.objects.get(page__job=finished, page__url="/", device="desktop")
    image = base(domain, f"shots/{shot.pk}/draft.png")
    for path in ("", "preview/"):
        assert image in client.get(f"/domains/{domain.uuid}/{path}").content.decode()
    settings.FEATURES = dataclasses.replace(settings.FEATURES, review=False)
    assert image not in client.get(f"/domains/{domain.uuid}/").content.decode()


def test_page_detail_and_images(domain: Domain, client: Client, finished: ReviewJob) -> None:
    page_obj = finished.pages.get(url="/")
    detail = client.get(base(domain, f"pages/{page_obj.pk}/")).content.decode()
    assert "Live" in detail
    assert "Entwurf" in detail
    assert "Differenz" in detail
    shot = ReviewShot.objects.get(page=page_obj, device="desktop")
    for kind in ("baseline", "draft", "diff"):
        response = client.get(base(domain, f"shots/{shot.pk}/{kind}.png"))
        assert response.status_code == 200
        assert response["Content-Type"] == "image/png"
        assert b"".join(response.streaming_content).startswith(b"\x89PNG")  # type: ignore[attr-defined]
    assert client.get(base(domain, f"shots/{shot.pk}/other.png")).status_code == 404
    assert client.get(base(domain, "pages/999999/")).status_code == 404
    mobile = client.get(base(domain, f"pages/{page_obj.pk}/") + "?device=mobile")
    assert mobile.status_code == 200


def test_image_path_traversal_is_blocked(
    domain: Domain, client: Client, finished: ReviewJob
) -> None:
    shot = ReviewShot.objects.first()
    assert shot is not None
    ReviewShot.objects.filter(pk=shot.pk).update(draft_path="../../../etc/passwd")
    assert client.get(base(domain, f"shots/{shot.pk}/draft.png")).status_code == 404
    ReviewShot.objects.filter(pk=shot.pk).update(draft_path="gibt/es/nicht.png")
    assert client.get(base(domain, f"shots/{shot.pk}/draft.png")).status_code == 404
