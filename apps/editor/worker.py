"""Persistente Git-Leseprüfungen. Keine Datenbanktransaktion während des Abrufs."""

from datetime import timedelta

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from .agent import run_next_edit
from .generation import run_next_image
from .git import GitError, GitReader
from .media import check_next_media
from .models import RepositoryCheck, SourceRepository
from .publish import run_next_publication
from .review import run_next_review


@transaction.atomic
def enqueue_checks(repositories: QuerySet[SourceRepository]) -> int:
    selected = list(repositories.select_for_update(of=("self",)).order_by("pk"))
    RepositoryCheck.objects.filter(repository__in=selected).delete()
    RepositoryCheck.objects.bulk_create([RepositoryCheck(repository=repo) for repo in selected])
    return len(selected)


@transaction.atomic
def _claim() -> RepositoryCheck | None:
    now = timezone.now()
    job = (
        RepositoryCheck.objects.select_for_update(skip_locked=True, of=("self",))
        .select_related("repository")
        .filter(finished=None)
        .filter(Q(started=None) | Q(started__lt=now - timedelta(minutes=5)))
        .order_by("requested", "pk")
        .first()
    )
    if job:
        job.started = now
        job.save(update_fields=["started"])
    return job


def run_next_job() -> bool:
    job = _claim()
    if not job:
        return (
            run_next_publication()
            or check_next_media()
            or run_next_image()
            or run_next_edit()
            or run_next_review()
        )
    current = RepositoryCheck.objects.filter(pk=job.pk, started=job.started, finished=None)
    try:
        inventory = GitReader(job.repository).inventory()
    except GitError as exc:
        current.update(finished=timezone.now(), error=str(exc))
    else:
        current.update(
            finished=timezone.now(),
            commit=inventory.commit,
            pages=inventory.pages,
            media_paths=["/" + name for name in inventory.blobs if name.startswith("media/")],
        )
    return True
