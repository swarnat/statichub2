"""Persistente Git-Leseprüfungen. Keine Datenbanktransaktion während des Abrufs."""

import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from config.errorlog import log_failure

from . import memory
from .agent import run_next_edit
from .generation import run_next_image
from .git import GitError, GitReader
from .harness import HarnessError
from .hugo import inspect_site
from .media import check_next_media
from .models import EditTrace, RepositoryCheck, SourceRepository
from .publish import run_next_publication
from .review import run_next_review
from .skills import load_next_skill

logger = logging.getLogger(__name__)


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


def _current(job: RepositoryCheck) -> QuerySet[RepositoryCheck]:
    return RepositoryCheck.objects.filter(pk=job.pk, started=job.started, finished=None)


def _renew(job: RepositoryCheck) -> bool:
    now = timezone.now()
    if not _current(job).update(started=now):
        return False
    job.started = now
    return True


def run_next_job() -> bool:
    EditTrace.objects.filter(expires__lte=timezone.now()).delete()
    job = _claim()
    if not job:
        return (
            load_next_skill()
            or run_next_publication()
            or check_next_media()
            or run_next_image()
            or run_next_edit()
            or run_next_review()
        )
    try:
        inspect_project(job)
    except (GitError, HarnessError) as exc:
        _log(job, exc)
        _current(job).update(finished=timezone.now(), error=str(exc)[:250])
    except (ValueError, OSError, TypeError, RecursionError) as exc:
        _log(job, exc)
        _current(job).update(finished=timezone.now(), error="Projektprüfung fehlgeschlagen.")
    return True


def _log(job: RepositoryCheck, exc: Exception) -> None:
    log_failure(logger, exc, "Leseprüfung %s (%s)", job.pk, job.repository)


def inspect_project(job: RepositoryCheck) -> None:
    repo = job.repository
    reader = GitReader(repo)
    inventory = reader.inventory()
    upload_folders = reader.upload_folders(inventory)
    key = memory.fingerprint(repo, inventory)
    analyze = job.analyze or (repo.auto_analyze and key != repo.memory_key)
    themes: dict[str, bytes] = {}
    if inventory.kind == "hugo":
        _, workspace, assets = reader.load(inventory, writable=frozenset())
        roots = tuple(f"{path}/" for path in inventory.submodules)
        themes = {name: data for name, data in assets.items() if name.startswith(roots)}
        # Seitenliste und Build dürfen zusammen vier Minuten dauern.
        _renew(job)
        inventory.pages.update(inspect_site(workspace, assets))
    notes = ""
    error = ""
    if analyze and _renew(job):
        try:
            notes = memory.describe(
                repo, inventory, reader, active=lambda: _renew(job), themes=themes
            )
        except (HarnessError, GitError) as exc:
            _log(job, exc)
            error = str(exc)
    if not inventory.pages:
        error = (
            "Keine prüfbare HTML-Ausgabe. Build-Profil und Projektverzeichnis prüfen. " + error
        ).strip()

    with transaction.atomic():
        SourceRepository.objects.select_for_update().filter(pk=repo.pk).first()
        updated = _current(job).update(
            finished=timezone.now(),
            project_type=inventory.kind,
            commit=inventory.commit if inventory.pages else "",
            pages=inventory.pages,
            error=error[:250],
            media_paths=inventory.media_paths,
            upload_folders=upload_folders,
        )
        if updated and notes:
            SourceRepository.objects.filter(pk=repo.pk).update(
                memory=notes, memory_key=key, memory_commit=inventory.commit
            )
