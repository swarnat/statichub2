"""Portal-Freigaben werden einmal beansprucht und vor jedem Git-Schreibzugriff geprüft."""

import logging
from datetime import datetime, timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.domains.permissions import DomainPermission, has_domain_permission
from apps.releases.errors import InvalidArchiveError
from config.errorlog import log_failure

from .agent import authorize
from .checks import refresh
from .git import FinalError, GitError, OutdatedError
from .git_write import Publisher
from .harness import HarnessError
from .models import EditReview, EditRun, Publication, RepositoryCheck, SourceRepository
from .review import changes, digest

logger = logging.getLogger(__name__)
# So lange wartet die Übernahme von allein auf Prüfungen beim Git-Anbieter.
PATIENCE = timedelta(hours=24)
FAST = timedelta(minutes=15)
GIVE_UP = "Die Übernahme ist nach 24 Stunden noch blockiert. Bitte einen Admin informieren."
NO_ACCESS = "StaticHub darf hier noch keine Änderungen übernehmen. Bitte einen Admin informieren."


def _next_try(until: datetime) -> datetime:
    now = timezone.now()
    recent = now < until - PATIENCE + FAST
    return now + (timedelta(seconds=20) if recent else timedelta(minutes=5))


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
    except OutdatedError as exc:
        refresh(run.draft.domain_id, run.draft.commit)
        raise ValidationError(str(exc)) from exc
    except HarnessError as exc:
        raise ValidationError(str(exc)) from exc
    if review.shots.filter(unexpected=True).exists() and not confirmed:
        raise ValidationError("Bitte Auswirkungen auf weitere Seiten bestätigen.")
    if RepositoryCheck.objects.filter(
        repository__domain=run.draft.domain_id, can_write=False
    ).exists():
        raise ValidationError(NO_ACCESS)
    until = timezone.now() + PATIENCE
    if merge:
        if not Publication.objects.filter(
            review=review, state=Publication.State.OPEN, number__gt=0, next_try=None
        ).update(state=Publication.State.QUEUED, error="", started=None, until=until):
            raise ValidationError("Keine offene Übernahme für diesen Vorschlag.")
    elif Publication.objects.filter(
        review=review, state=Publication.State.FAILED, number=0, digest=review.digest
    ).update(
        state=Publication.State.QUEUED,
        error="",
        started=None,
        until=until,
        attempt=F("attempt") + 1,
    ):
        return
    elif not Publication.objects.get_or_create(
        turn=run.turn,
        defaults={
            "review": review,
            "domain": run.draft.domain,
            "author": run.draft.author,
            "base": run.draft.commit,
            "digest": review.digest,
            "until": until,
        },
    )[1]:
        raise ValidationError("Dieser Vorschlag wurde bereits eingereicht.")


@transaction.atomic
def claim() -> Publication | None:
    now = timezone.now()
    lost = Publication.objects.filter(
        state=Publication.State.RUNNING, started__lt=now - timedelta(minutes=10)
    )
    # Ein begonnener Merge lässt sich gefahrlos wiederholen, der Anbieter nennt den Stand.
    lost.filter(number__gt=0).update(state=Publication.State.OPEN, next_try=now)
    if stale := lost.update(
        state=Publication.State.FAILED, error="Ausgang unklar. Git-Stand beim Anbieter prüfen."
    ):
        logger.error("%s Git-Übernahme(n) nach 10 Minuten abgebrochen, Ausgang unklar", stale)
    job = (
        Publication.objects.select_for_update(skip_locked=True)
        .filter(
            Q(state=Publication.State.QUEUED) | Q(state=Publication.State.OPEN, next_try__lte=now)
        )
        .order_by("pk")
        .first()
    )
    if job:
        job.state = Publication.State.RUNNING
        job.started = now
        job.next_try = None
        job.save(update_fields=["state", "started", "next_try"])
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
                refresh(job.domain_id, job.base)
    else:
        head, number = writer.prepare(files)
        # GitHub berechnet erst kurz nach dem Anlegen, ob sich der Vorschlag übernehmen lässt.
        current.update(
            state=Publication.State.OPEN,
            head=head,
            number=number,
            next_try=timezone.now() + timedelta(seconds=5),
        )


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
    _failed(job, failure, error)
    return True


def _failed(job: Publication, failure: Exception, error: str) -> None:
    final = isinstance(failure, FinalError)
    waiting = isinstance(failure, GitError) and not final and bool(job.number)
    next_try = None
    if waiting and job.until and timezone.now() < job.until:
        next_try = _next_try(job.until)
    elif waiting:
        error = f"{GIVE_UP} {error}"
    # Beim Warten auf die CI wiederholt sich dieselbe Meldung, einmal im Log genügt.
    if error != job.error:
        log_failure(logger, failure, "Git-Übernahme %s", job.pk)
    Publication.objects.filter(pk=job.pk, state=Publication.State.RUNNING).update(
        state=Publication.State.OPEN if job.number and not final else Publication.State.FAILED,
        error=error[:300],
        next_try=next_try,
    )
    if isinstance(failure, OutdatedError):
        refresh(job.domain_id, job.base)


def cancel(publication: Publication) -> None:
    """Beendet das Warten. Der Vorschlag beim Git-Anbieter bleibt zur Kontrolle offen."""
    Publication.objects.filter(pk=publication.pk, state=Publication.State.OPEN).update(
        state=Publication.State.FAILED, next_try=None, error="Im Portal abgebrochen."
    )
