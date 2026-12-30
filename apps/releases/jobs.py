"""FIFO auf dem gemeinsamen Volume. flock wird bei einem Prozessabbruch freigegeben."""

import fcntl
import logging
from dataclasses import asdict
from pathlib import Path
from typing import IO

from django.conf import settings
from django.db import transaction

from apps.domains.models import DeployToken, Domain
from config.errorlog import log_failure

from . import blobs, storage
from .errors import (
    ChecksumMismatchError,
    IdempotencyConflictError,
    InsufficientStorageError,
    ReleaseError,
    UploadTooLargeError,
)
from .models import DeploymentJob
from .services import Archive, UploadMeta, process_archive, save_upload

logger = logging.getLogger(__name__)
_QUEUE_LIMIT = 4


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
            if jobs.filter(state__in=["queued", "running"]).count() >= _QUEUE_LIMIT:
                raise InsufficientStorageError("Warteschlange dieser Domain ist voll.")
            job = DeploymentJob.objects.create(
                token=token, mode=domain.mode, digest=digest, meta=asdict(meta)
            )
            upload.rename(spool() / job.uuid.hex)
            return job


def run_next() -> bool:
    with (spool() / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        job = (
            DeploymentJob.objects.filter(state__in=["queued", "running"])
            .select_related("token__domain")
            .order_by("pk")
            .first()
        )
        if job is None:
            return False
        job.state = "running"
        job.save(update_fields=["state"])
        archive = spool() / job.uuid.hex
        try:
            _execute(job, archive)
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
