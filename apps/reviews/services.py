"""Einreihen, Wiederholen und Bewerten von Review-Jobs."""

import posixpath
import shutil
from typing import Any

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.domains.models import Domain
from apps.domains.permissions import DomainPermission, has_domain_permission
from apps.releases.errors import ReleaseError
from apps.releases.models import Revision

from .models import ReviewJob, ReviewPage

_REVIEWED_CHANGES = (ReviewPage.Change.NEW, ReviewPage.Change.REMOVED, ReviewPage.Change.CHANGED)


class ReviewError(ReleaseError):
    status = 409
    code = "review_error"


def enqueue_review(domain: Domain, draft: Revision) -> ReviewJob:
    """Legt den Job für (Draft, aktueller Live-Stand) an. Wiederholung liefert denselben Job."""
    baseline = domain.live_revision
    try:
        job, _created = ReviewJob.objects.get_or_create(
            domain=domain, draft=draft, baseline=baseline
        )
    except IntegrityError:  # parallele Anlage
        job = ReviewJob.objects.get(domain=domain, draft=draft, baseline=baseline)
    return job


def _require_review(user: User, domain: Domain) -> None:
    if not has_domain_permission(user, domain, DomainPermission.REVIEW):
        raise PermissionDenied


def rerun(user: User, job: ReviewJob) -> ReviewJob:
    """Reiht den Job erneut ein. Ergebnisse und Bestätigung der alten Prüfung entfallen."""
    _require_review(user, job.domain)
    with transaction.atomic():
        locked = ReviewJob.objects.select_for_update().get(pk=job.pk)
        if locked.status == ReviewJob.Status.RUNNING:
            raise ReviewError("Der Review läuft gerade und kann nicht neu gestartet werden.")
        locked.pages.all().delete()
        locked.status = ReviewJob.Status.QUEUED
        locked.total_pages = 0
        locked.done_pages = 0
        locked.crashes = 0
        locked.error = ""
        locked.confirmed_unexpected = []
        locked.confirmed_by = None
        locked.confirmed_at = None
        locked.started_at = None
        locked.finished_at = None
        locked.save()
        shutil.rmtree(settings.REVIEW_ROOT / str(job.pk), ignore_errors=True)
    return locked


def normalize_expected(text: str) -> list[str]:
    """Wandelt Eingabezeilen in URL-Pfade um. Ein `*` am Ende steht für ein Präfix."""
    result: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        star = line.endswith("*")
        path = posixpath.normpath("/" + line.rstrip("*").lstrip("/")) if line.rstrip("*") else "/"
        if line.rstrip("*").endswith("/") and path != "/":
            path += "/"
        entry = path + ("*" if star else "")
        if entry not in result:
            result.append(entry)
    return result


def is_expected(url: str, expected: list[str]) -> bool:
    for pattern in expected:
        if pattern.endswith("*"):
            if url.startswith(pattern.removesuffix("*")):
                return True
        elif url == pattern:
            return True
    return False


def set_expected_paths(user: User, job: ReviewJob, text: str) -> list[str]:
    _require_review(user, job.domain)
    job.expected_paths = normalize_expected(text)
    job.expected_set_by = user
    job.save(update_fields=["expected_paths", "expected_set_by"])
    return job.expected_paths


def unexpected_urls(job: ReviewJob) -> list[str]:
    """URLs mit Änderungen außerhalb der erwarteten Pfade. Beim ersten Release gibt es keine."""
    if job.baseline_id is None:
        return []
    expected = list(job.expected_paths)
    return sorted(
        page.url
        for page in job.pages.filter(change_type__in=_REVIEWED_CHANGES)
        if not is_expected(page.url, expected)
    )


def confirm_unexpected(user: User, job: ReviewJob) -> list[str]:
    """Bestätigt die aktuell unerwarteten Änderungen, gültig nur für dieses Revisionspaar."""
    _require_review(user, job.domain)
    if job.status != ReviewJob.Status.DONE:
        raise ReviewError("Der Review ist noch nicht abgeschlossen.")
    urls = unexpected_urls(job)
    job.confirmed_unexpected = urls
    job.confirmed_by = user
    job.confirmed_at = timezone.now()
    job.save(update_fields=["confirmed_unexpected", "confirmed_by", "confirmed_at"])
    return urls


def pending_unexpected(job: ReviewJob) -> list[str]:
    confirmed = set(job.confirmed_unexpected)
    return [u for u in unexpected_urls(job) if u not in confirmed]


def summary(job: ReviewJob) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for page in job.pages.all():
        counts[page.change_type] = counts.get(page.change_type, 0) + 1
    return counts
