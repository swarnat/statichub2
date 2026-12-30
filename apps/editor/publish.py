"""Portal-Freigaben werden einmal beansprucht und vor jedem Git-Schreibzugriff geprüft."""

import logging
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.domains.permissions import DomainPermission, has_domain_permission
from apps.releases.errors import InvalidArchiveError
from config.errorlog import log_failure

from .agent import authorize
from .git import GitError
from .git_write import Publisher
from .harness import HarnessError
from .models import EditReview, EditRun, Publication, SourceRepository
from .review import changes, digest

logger = logging.getLogger(__name__)


def validate(review: EditReview) -> SourceRepository:
    run = review.suggestion.run
    if not has_domain_permission(
        run.draft.author, run.draft.domain, DomainPermission.PUBLISH_SOURCE
    ):
        raise PermissionDenied
    if (
        not review.finished
        or review.error
        or not review.digest
        or not review.pages
        or review.shots.exclude(issues=[]).exists()
        or run.turn != review.suggestion.turn
    ):
        raise HarnessError(
            "Für die Übernahme ist eine vollständige Prüfung ohne neue Fehler nötig."
        )
    return authorize(run, EditRun.State.READY)


def enqueue(run: EditRun, *, turn: str, merge: bool, confirmed: bool) -> None:
    review = EditReview.objects.filter(suggestion__turn=run.turn, suggestion__run=run).first()
    if not review or str(run.turn) != turn:
        raise ValidationError("Dieser Vorschlag ist veraltet.")
    try:
        validate(review)
    except HarnessError as exc:
        raise ValidationError(str(exc)) from exc
    if review.shots.filter(unexpected=True).exists() and not confirmed:
        raise ValidationError("Bitte Auswirkungen auf weitere Seiten bestätigen.")
    if merge:
        if not Publication.objects.filter(
            review=review, state=Publication.State.OPEN, number__gt=0
        ).update(state=Publication.State.QUEUED, error="", started=None):
            raise ValidationError("Keine offene Übernahme für diesen Vorschlag.")
    elif not Publication.objects.get_or_create(
        turn=run.turn,
        defaults={
            "review": review,
            "domain": run.draft.domain,
            "author": run.draft.author,
            "base": run.draft.commit,
            "digest": review.digest,
        },
    )[1]:
        raise ValidationError("Dieser Vorschlag wurde bereits eingereicht.")


@transaction.atomic
def claim() -> Publication | None:
    if stale := Publication.objects.filter(
        state=Publication.State.RUNNING, started__lt=timezone.now() - timedelta(minutes=10)
    ).update(
        state=Publication.State.FAILED, error="Ausgang unklar. Git-Stand beim Anbieter prüfen."
    ):
        logger.error("%s Git-Übernahme(n) nach 10 Minuten abgebrochen, Ausgang unklar", stale)
    job = (
        Publication.objects.select_for_update(skip_locked=True)
        .filter(state=Publication.State.QUEUED)
        .order_by("pk")
        .first()
    )
    if job:
        job.state = Publication.State.RUNNING
        job.started = timezone.now()
        job.save(update_fields=["state", "started"])
    return job


def execute(job: Publication) -> None:
    review = job.review
    if not review:
        raise HarnessError("Vorschlag nicht mehr verfügbar.")
    run = review.suggestion.run
    current = Publication.objects.filter(
        pk=job.pk, state=Publication.State.RUNNING, started=job.started
    )

    def guard() -> None:
        validate(review)
        if not current.exists():
            raise HarnessError("Freigabe nicht mehr gültig.")

    repo = validate(review)
    files = changes(review)
    if (
        digest(files) != job.digest
        or review.digest != job.digest
        or job.base != run.draft.commit
        or job.turn != run.turn
        or job.domain_id != run.draft.domain_id
        or job.author_id != run.draft.author_id
    ):
        raise HarnessError("Vorschlag nicht mehr aktuell.")
    writer = Publisher(repo, job, guard)
    if job.number:
        merged = writer.merge()
        with transaction.atomic():
            if current.update(state=Publication.State.MERGED, merged=merged):
                run.draft.references.all().delete()
    else:
        head, number = writer.prepare(files)
        current.update(state=Publication.State.OPEN, head=head, number=number)


def run_next_publication() -> bool:
    job = claim()
    if not job:
        return False
    failure: Exception
    try:
        execute(job)
    except (GitError, HarnessError) as exc:
        failure, error = exc, str(exc)
    except PermissionDenied as exc:
        failure, error = exc, "Übernahmerecht fehlt."
    except (
        InvalidArchiveError,
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        RecursionError,
    ) as exc:
        failure, error = exc, "Git-Antwort unklar. Stand beim Anbieter prüfen."
    else:
        return True
    log_failure(logger, failure, "Git-Übernahme %s", job.pk)
    Publication.objects.filter(pk=job.pk, state=Publication.State.RUNNING).update(
        state=Publication.State.OPEN if job.number else Publication.State.FAILED, error=error
    )
    return True
