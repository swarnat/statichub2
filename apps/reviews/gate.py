"""Sperrt die Freigabe, solange der Review fehlt, unvollständig ist oder Fehler enthält."""

from django.conf import settings

from apps.domains.models import Domain
from apps.releases.models import Revision

from .models import ReviewJob, ReviewPage, ReviewShot
from .services import pending_unexpected


def review_gate(domain: Domain, draft: Revision, baseline: Revision | None) -> list[str]:
    if not settings.FEATURES.review or not settings.REVIEW_GATE_ENABLED:
        return []
    job = ReviewJob.objects.filter(domain=domain, draft=draft, baseline=baseline).first()
    if job is None:
        return ["Für diese Kombination aus Entwurf und Live-Stand liegt kein Review vor."]
    if job.status == ReviewJob.Status.FAILED:
        return [f"Der Review ist fehlgeschlagen: {job.error[:200]}"]
    if job.status != ReviewJob.Status.DONE:
        return ["Der Review ist noch nicht abgeschlossen."]
    pages = job.pages.all()
    if not pages.exists():
        return ["Der Review ist leer: keine Seite wurde geprüft."]
    blockers: list[str] = []
    if pages.filter(processed=False).exists():
        blockers.append("Der Review ist unvollständig: nicht alle Seiten wurden verarbeitet.")
    failing = pages.filter(
        change_type__in=[ReviewPage.Change.FAILED, ReviewPage.Change.COLLISION]
    ).count()
    if failing:
        blockers.append(f"{failing} Seite(n) sind fehlgeschlagen oder kollidieren.")
    bad_shots = ReviewShot.objects.filter(
        page__job=job, status=ReviewShot.ShotStatus.FAILED
    ).count()
    if bad_shots:
        blockers.append(f"{bad_shots} Screenshot(s) sind fehlgeschlagen.")
    pending = pending_unexpected(job)
    if pending:
        shown = ", ".join(pending[:5]) + (" …" if len(pending) > 5 else "")  # noqa: PLR2004
        blockers.append(f"Unerwartete Änderungen sind nicht bestätigt: {shown}")
    return blockers
