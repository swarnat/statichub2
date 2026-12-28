"""Persistente Git-Leseprüfungen. Keine Datenbanktransaktion während des Abrufs."""

from datetime import timedelta

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from . import memory
from .agent import run_next_edit
from .generation import run_next_image
from .git import GitError, GitReader
from .harness import HarnessError
from .hugo import inspect_site
from .media import check_next_media
from .models import RepositoryCheck, SourceRepository
from .publish import run_next_publication
from .review import run_next_review


@transaction.atomic
def enqueue_checks(repositories: QuerySet[SourceRepository], *, analyze: bool = False) -> int:
    selected = list(repositories.select_for_update(of=("self",)).order_by("pk"))
    RepositoryCheck.objects.filter(repository__in=selected).delete()
    RepositoryCheck.objects.bulk_create(
        [RepositoryCheck(repository=repo, analyze=analyze) for repo in selected]
    )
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
        inspect_project(job)
    except (GitError, HarnessError) as exc:
        current.update(finished=timezone.now(), error=str(exc))
    except (ValueError, OSError, TypeError, RecursionError):
        current.update(finished=timezone.now(), error="Projektprüfung fehlgeschlagen.")
    return True


def inspect_project(job: RepositoryCheck) -> None:
    repo = job.repository
    reader = GitReader(repo)
    inventory = reader.inventory()
    key = memory.fingerprint(repo, inventory)
    analyze = job.analyze or (repo.auto_analyze and key != repo.memory_key)
    notes = ""
    if inventory.kind == "hugo" or analyze:
        _, workspace, assets = reader.load(
            inventory, writable=frozenset(), include_assets=inventory.kind == "hugo"
        )
        if inventory.kind == "hugo":
            inventory.pages.update(inspect_site(workspace, assets))
        if (
            analyze
            and RepositoryCheck.objects.filter(
                pk=job.pk, started=job.started, finished=None
            ).exists()
        ):
            notes = memory.describe(repo, inventory, workspace)
    with transaction.atomic():
        SourceRepository.objects.select_for_update().filter(pk=repo.pk).first()
        current = RepositoryCheck.objects.filter(pk=job.pk, started=job.started, finished=None)
        updated = current.update(
            finished=timezone.now(),
            project_type=inventory.kind,
            commit=inventory.commit if inventory.pages else "",
            pages=inventory.pages,
            error=""
            if inventory.pages
            else "Keine prüfbare HTML-Ausgabe. Build-Profil und Projektverzeichnis prüfen.",
            media_paths=inventory.media_paths,
        )
        if updated and notes:
            SourceRepository.objects.filter(pk=repo.pk).update(
                memory=notes, memory_key=key, memory_commit=inventory.commit
            )
