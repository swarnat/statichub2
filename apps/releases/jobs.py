"""FIFO auf dem gemeinsamen Volume. flock wird bei einem Prozessabbruch freigegeben."""

import fcntl
import logging
from dataclasses import asdict
from pathlib import Path
from typing import IO

from django.conf import settings
from django.db import transaction
from django.db.models import Exists, OuterRef

from apps.domains.models import DeployToken, Domain
from config.errorlog import log_failure

from . import blobs, hugo, storage
from .errors import (
    ChecksumMismatchError,
    IdempotencyConflictError,
    InsufficientStorageError,
    ReleaseError,
    UploadTooLargeError,
)
from .models import DeploymentJob
from .services import Archive, HandoverError, UploadMeta, process_archive, save_upload

logger = logging.getLogger(__name__)
_QUEUE_LIMIT = 4
_MAX_ATTEMPTS = 3
_OPEN = ["queued", "running"]


def spool() -> Path:
    path = storage.root() / ".queue"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def enqueue(
    token: DeployToken, stream: IO[bytes], meta: UploadMeta, length: int | None
) -> DeploymentJob:
    if length and length > settings.UPLOAD_MAX_BYTES:
        raise UploadTooLargeError("Archiv zu groß.")
    storage.check_free_space(length or settings.UPLOAD_MAX_BYTES)
    with storage.staging_dir() as staging:
        upload = staging / "archive"
        digest, size = save_upload(stream, upload)
        if (length is not None and length != size) or (
            meta.expected_sha256 and meta.expected_sha256.lower() != digest
        ):
            raise ChecksumMismatchError("Archiv unvollständig oder Prüfsumme falsch.")
        with transaction.atomic():
            domain = Domain.objects.select_for_update().get(pk=token.domain_id)
            jobs = DeploymentJob.objects.filter(token__domain=domain)
            if meta.idempotency_key:
                prior = (
                    jobs.filter(meta__idempotency_key=meta.idempotency_key)
                    .exclude(state="failed")
                    .first()
                )
                if prior:
                    if (
                        prior.digest != digest
                        or prior.meta["git_commit"] != meta.git_commit
                        or prior.meta["pipeline_ref"] != meta.pipeline_ref
                    ):
                        raise IdempotencyConflictError("Kennung bereits vergeben.")
                    return prior
            if jobs.filter(state__in=_OPEN).count() >= _QUEUE_LIMIT:
                raise InsufficientStorageError("Warteschlange dieser Domain ist voll.")
            job = DeploymentJob.objects.create(
                token=token, mode=domain.mode, digest=digest, meta=asdict(meta)
            )
            upload.rename(spool() / job.uuid.hex)
            return job


def _next_job(queue: str) -> DeploymentJob | None:
    """Ältester Auftrag. Er wartet auf frühere Uploads derselben Domain in jeder Warteschlange."""
    earlier = DeploymentJob.objects.filter(
        token__domain=OuterRef("token__domain"), pk__lt=OuterRef("pk"), state__in=_OPEN
    )
    queues = [queue]
    if not settings.FEATURES.hugo:
        # Nach dem Abschalten des Profils meldet der Deployment-Worker den Fehler.
        queues.append(hugo.QUEUE)
    return (
        DeploymentJob.objects.filter(~Exists(earlier), state__in=_OPEN, queue__in=queues)
        .select_related("token__domain")
        .order_by("pk")
        .first()
    )


def _give_up(job: DeploymentJob) -> None:
    """Bricht der Prozess immer wieder ab, blockiert der Auftrag sonst alle Domains."""
    logger.error("Deployment %s nach %s abgebrochenen Versuchen beendet", job.uuid, job.attempts)
    message = "Die Verarbeitung wurde mehrfach abgebrochen, zum Beispiel aus Speichermangel."
    DeploymentJob.objects.filter(pk=job.pk).update(
        state="failed", result={"error": "worker_aborted", "message": message}
    )


def run_next(queue: str = "") -> bool:
    """Verarbeitet einen Auftrag. Jede Warteschlange hat genau einen Worker."""
    with (spool() / f"{queue or 'worker'}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        job = _next_job(queue)
        if job is None:
            return False
        archive = spool() / job.uuid.hex
        if job.attempts >= _MAX_ATTEMPTS:
            _give_up(job)
            archive.unlink(missing_ok=True)
            return True
        job.state = "running"
        job.attempts += 1
        job.save(update_fields=["state", "attempts"])
        try:
            _execute(job, archive)
        except HandoverError:
            # Ein Hugo-Bau dauert Minuten. Andere Domains sollen nicht darauf warten.
            DeploymentJob.objects.filter(pk=job.pk).update(
                state="queued", queue=hugo.QUEUE, attempts=0
            )
            return True
        except Exception as exc:
            if isinstance(exc, ReleaseError):
                log_failure(logger, exc, "Deployment %s abgelehnt", job.uuid)
                error = {"error": exc.code, "message": str(exc)}
            else:
                logger.exception("Deployment %s fehlgeschlagen", job.uuid)
                error = {"error": "worker_error", "message": "Interner Verarbeitungsfehler."}
            DeploymentJob.objects.filter(pk=job.pk, state="running").update(
                state="failed", result=error
            )
        archive.unlink(missing_ok=True)
        return True


def _execute(job: DeploymentJob, archive: Path) -> None:
    if not job.token.is_active:
        raise ReleaseError("Token widerrufen.")
    if blobs.checksum(archive) != job.digest:
        raise ChecksumMismatchError("Das gespeicherte Archiv stimmt nicht mit dem Upload überein.")
    with storage.staging_dir() as staging:
        process_archive(
            job.token, UploadMeta(**job.meta), Archive(archive, job.digest, job), staging
        )
