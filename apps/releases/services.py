"""Upload-Annahme, Live-Schaltung, Rollback und Wiederherstellung.

Serialisiert wird pro Domain über eine Zeilensperre auf der Domain. Der
Live-Zeiger im Dateisystem (`domains/<domain-uuid>/live`) ist der maßgebliche Live-Stand.
Datenbank und Dateisystem lassen sich nicht gemeinsam committen, daher gleicht
`reconcile` beide nach einem Abbruch wieder an.
"""

import hashlib
import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Max

from apps.domains.models import DeployToken, Domain
from apps.domains.permissions import DomainPermission, has_domain_permission

from . import hugo, metadata, originals, sources, storage, templates
from .archive import extract_archive
from .errors import (
    ChecksumMismatchError,
    IdempotencyConflictError,
    MissingPrerequisitesError,
    NoDraftError,
    ReleaseError,
    RollbackError,
    StaleReviewError,
    UploadTooLargeError,
)
from .inventory import analyze_site
from .models import DeploymentJob, ReleaseEvent, Revision, RevisionReport

logger = logging.getLogger(__name__)
PUBLICATIONS = (
    ReleaseEvent.Action.UPLOAD_LIVE,
    ReleaseEvent.Action.CONFIG_LIVE,
    ReleaseEvent.Action.APPROVED,
)
_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class UploadMeta:
    """Metadaten, die die CI zum Upload mitgibt."""

    git_commit: str = ""
    pipeline_ref: str = ""
    idempotency_key: str | None = None
    expected_sha256: str | None = None


@dataclass(frozen=True)
class UploadResult:
    revision: Revision
    created: bool
    live: bool


def save_upload(stream: IO[bytes], destination: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with destination.open("wb") as out:
        while chunk := stream.read(_CHUNK):
            size += len(chunk)
            if size > settings.UPLOAD_MAX_BYTES:
                raise UploadTooLargeError("Das Archiv überschreitet die maximale Uploadgröße.")
            digest.update(chunk)
            out.write(chunk)
    return digest.hexdigest(), size


def _fingerprint(revision: Revision) -> tuple[str, str, str]:
    return (revision.archive_sha256, revision.git_commit, revision.pipeline_ref)


def _replay(domain: Domain, meta: UploadMeta, archive_sha256: str) -> Revision | None:
    """Liefert die bereits angenommene Revision zur Idempotenzkennung oder `None`."""
    if not meta.idempotency_key:
        return None
    existing = Revision.objects.filter(domain=domain, idempotency_key=meta.idempotency_key).first()
    if existing is None:
        return None
    if _fingerprint(existing) != (archive_sha256, meta.git_commit, meta.pipeline_ref):
        raise IdempotencyConflictError(
            "Die Idempotenzkennung wurde bereits mit anderen Daten verwendet."
        )
    return existing


def accept_upload(
    token: DeployToken, stream: IO[bytes], meta: UploadMeta, content_length: int | None = None
) -> UploadResult:
    """Nimmt ein Archiv an. Bei jedem Fehler bleiben Live-Stand und Draft unverändert."""
    domain = token.domain
    if content_length is not None and content_length > settings.UPLOAD_MAX_BYTES:
        raise UploadTooLargeError("Das Archiv überschreitet die maximale Uploadgröße.")
    storage.check_free_space(content_length or 0)
    with storage.staging_dir() as staging:
        archive_file = staging / "upload.bin"
        archive_sha256, _size = save_upload(stream, archive_file)
        if meta.expected_sha256 and meta.expected_sha256.lower() != archive_sha256:
            raise ChecksumMismatchError("Die Prüfsumme des Archivs stimmt nicht überein.")
        replayed = _replay(domain, meta, archive_sha256)
        if replayed is not None:
            return UploadResult(replayed, created=False, live=_is_live(replayed))
        return process_archive(token, meta, Archive(archive_file, archive_sha256), staging)


class HandoverError(Exception):
    """Der Auftrag enthält ein Hugo-Projekt und gehört in dessen Warteschlange."""


@dataclass(frozen=True)
class Archive:
    path: Path
    digest: str
    job: DeploymentJob | None = None


def process_archive(
    token: DeployToken,
    meta: UploadMeta,
    archive: Archive,
    staging: Path,
) -> UploadResult:
    domain = token.domain
    if archive.job and meta.idempotency_key:
        with transaction.atomic():
            locked = _locked_domain(token, archive.job)
            prior = _replay(locked, meta, archive.digest)
            if prior:
                return finish(archive.job, UploadResult(prior, created=False, live=_is_live(prior)))
    extracted_dir = staging / "content"
    extracted_dir.mkdir(mode=0o755)
    extracted = extract_archive(archive.path, extracted_dir)
    original = (archive.path, archive.digest)
    ids: dict[str, Any] = {}
    values: dict[str, Any] = {}
    manifest = metadata.manifest(extracted.files)
    if manifest in metadata.HUGO:
        hugo.require_enabled()
        if archive.job and archive.job.queue != hugo.QUEUE:
            raise HandoverError
        ids, values = hugo.prepare(domain, extracted_dir)
        artifact = hugo.install(domain.uuid, staging, original, extracted, values)
    else:
        if manifest in metadata.TEMPLATES:
            ids, values = sources.prepare(domain, extracted_dir)
        artifact = templates.install(domain.uuid, staging, original, extracted, values)
    return _register_revision(token, meta, archive, artifact, (ids, values))


def _is_live(revision: Revision) -> bool:
    return Domain.objects.filter(pk=revision.domain_id, live_revision=revision).exists()


def _locked_domain(token: DeployToken, job: DeploymentJob | None) -> Domain:
    domain = Domain.objects.select_for_update().get(pk=token.domain_id)
    if job and (
        domain.mode != job.mode
        or not DeployToken.objects.select_for_update()
        .filter(pk=token.pk, domain=domain, revoked_at__isnull=True)
        .exists()
    ):
        raise ReleaseError("Token widerrufen oder Veröffentlichungsmodus geändert.")
    return domain


def _register_revision(
    token: DeployToken,
    meta: UploadMeta,
    archive: Archive,
    artifact: templates.Artifact,
    inputs: tuple[sources.Config, sources.Config],
) -> UploadResult:
    report = analyze_site(artifact.path, token.domain.own_hostnames)
    extracted = artifact.result
    job, archive_sha256 = archive.job, archive.digest
    with transaction.atomic():
        domain = _locked_domain(token, job)
        replayed = _replay(domain, meta, archive_sha256)
        if replayed is not None:
            return finish(job, UploadResult(replayed, created=False, live=_is_live(replayed)))
        number = (domain.revisions.aggregate(m=Max("number"))["m"] or 0) + 1
        revision = Revision.objects.create(
            domain=domain,
            number=number,
            artifact_hash=extracted.content_hash,
            renderer_version=artifact.version,
            context_hashes=artifact.context_hashes,
            source_ids=inputs[0],
            source_data=inputs[1],
            input_hash=artifact.input_hash,
            archive_sha256=archive_sha256,
            git_commit=meta.git_commit,
            pipeline_ref=meta.pipeline_ref,
            idempotency_key=meta.idempotency_key or None,
            file_count=extracted.file_count,
            total_bytes=extracted.total_bytes,
            config_snapshot=current_config_snapshot(domain),
            uploaded_by_token=token,
        )
        RevisionReport.objects.create(revision=revision, data=report)
        storage.link_revision(domain.uuid, revision.uuid, revision.artifact_hash)
        if hugo.built(revision):
            transaction.on_commit(lambda: originals.prune(domain.pk), robust=True)
            transaction.on_commit(lambda: hugo.prune_images(domain.pk), robust=True)
        if domain.mode == Domain.Mode.DIRECT:
            result = finish(job, UploadResult(revision, created=True, live=True))
            switch_live(domain, revision, ReleaseEvent.Action.UPLOAD_LIVE, actor_token=token)
            return result
        set_draft(domain, revision, actor_token=token)
        transaction.on_commit(lambda: enqueue_review(domain.pk, revision.pk))
        return finish(job, UploadResult(revision, created=True, live=False))


def result_data(result: UploadResult) -> dict[str, object]:
    revision = result.revision
    return {
        "revision": revision.number,
        "revision_id": revision.pk,
        "artifact_hash": revision.artifact_hash,
        "files": revision.file_count,
        "state": "live" if result.live else "draft_or_superseded",
        "created": result.created,
    }


def finish(job: DeploymentJob | None, result: UploadResult) -> UploadResult:
    if job:
        job.state = "completed"
        job.result = result_data(result)
        job.save(update_fields=["state", "result"])
    return result


def enqueue_review(domain_id: int, revision_id: int) -> None:
    """Reiht nach dem Commit den Review-Job für den neuen Draft ein."""
    if not settings.FEATURES.review:
        return
    from apps.reviews.services import enqueue_review as enqueue  # noqa: PLC0415

    enqueue(Domain.objects.get(pk=domain_id), Revision.objects.get(pk=revision_id))


def set_draft(
    domain: Domain,
    revision: Revision,
    actor_token: DeployToken | None,
    *,
    actor_user: User | None = None,
) -> None:
    previous = domain.draft_revision
    domain.draft_revision = revision
    domain.save(update_fields=["draft_revision"])
    ReleaseEvent.objects.create(
        domain=domain,
        action=ReleaseEvent.Action.CONFIG_DRAFT
        if revision.configured_from_id
        else ReleaseEvent.Action.UPLOAD_DRAFT,
        actor_user=actor_user,
        revision=revision,
        previous_revision=previous,
        actor_token=actor_token,
    )


def switch_live(
    domain: Domain,
    revision: Revision,
    action: str,
    actor_token: DeployToken | None = None,
    actor_user: User | None = None,
) -> None:
    """Schaltet den Live-Zeiger um. Muss unter der Domain-Sperre laufen.

    Scheitert danach die Transaktion, wird der Zeiger wieder zurückgesetzt.
    """
    previous = domain.live_revision
    previous_pointer = storage.read_live_pointer(domain.uuid)
    storage.set_live_pointer(domain.uuid, revision.uuid)
    try:
        sources.activate(domain, revision, rollback=action == ReleaseEvent.Action.ROLLBACK)
        hugo.activate(domain, revision)
        domain.live_revision = revision
        domain.save(update_fields=["live_revision"])
        ReleaseEvent.objects.create(
            domain=domain,
            action=action,
            revision=revision,
            previous_revision=previous,
            actor_token=actor_token,
            actor_user=actor_user,
        )
    except BaseException:
        if previous_pointer is not None:
            with suppress(OSError):
                storage.set_live_pointer(domain.uuid, previous_pointer)
        raise


def _rollback(
    domain_id: int, revision_id: int, actor_user: User | None, *, allow_missing: bool = False
) -> Revision:
    with transaction.atomic():
        domain = Domain.objects.select_for_update().get(pk=domain_id)
        revision = Revision.objects.filter(pk=revision_id, domain=domain).first()
        if revision is None:
            raise RollbackError("Die Revision gehört nicht zu dieser Domain.")
        if domain.live_revision_id == revision.pk:
            raise RollbackError("Diese Revision ist bereits live.")
        if (
            domain.draft_revision_id == revision.pk
            or not ReleaseEvent.objects.filter(
                domain=domain, revision=revision, action__in=PUBLICATIONS
            ).exists()
        ):
            raise RollbackError(
                "Nur früher veröffentlichte Revisionen sind für Rollbacks zugelassen."
            )
        if not allow_missing:
            from apps.functions.snapshot import runtime_problems  # noqa: PLC0415

            problems = runtime_problems(domain, revision.config_snapshot)
            if problems:
                raise MissingPrerequisitesError(problems)
        storage.link_revision(domain.uuid, revision.uuid, revision.artifact_hash)
        switch_live(domain, revision, ReleaseEvent.Action.ROLLBACK, actor_user=actor_user)
        return revision


def rollback_revision(
    user: User, domain: Domain, revision: Revision, *, allow_missing: bool = False
) -> Revision:
    """Aktiviert eine vorhandene Revision ohne Neubau. Erfordert das Prüfrecht.

    Fehlen Laufzeitvoraussetzungen der Revision (Secrets, Profile, Funktionstypen),
    wird der Rollback abgelehnt, bis er ausdrücklich mit `allow_missing` bestätigt wird.
    """
    if not has_domain_permission(user, domain, DomainPermission.REVIEW):
        raise PermissionDenied
    return _rollback(domain.pk, revision.pk, user, allow_missing=allow_missing)


def rollback_revision_as_operator(
    domain: Domain, revision: Revision, *, allow_missing: bool = False
) -> Revision:
    """Rollback für den Betrieb auf dem Server (Kommandozeile)."""
    return _rollback(domain.pk, revision.pk, None, allow_missing=allow_missing)


def reconcile(domain: Domain) -> str:
    """Gleicht Datenbank und Live-Zeiger nach einem Abbruch an.

    Der Zeiger ist maßgeblich, solange er auf eine bekannte Revision der Domain
    zeigt. Sonst wird er aus der Datenbank neu gesetzt.
    Liefert `unchanged`, `recovered` (Datenbank angepasst) oder `repaired` (Zeiger gesetzt).
    """
    with transaction.atomic():
        locked = Domain.objects.select_for_update().get(pk=domain.pk)
        for revision_id, artifact in locked.revisions.values_list("uuid", "artifact_hash"):
            storage.link_revision(locked.uuid, revision_id, artifact)
        pointer_id = storage.read_live_pointer(locked.uuid)
        pointed = (
            Revision.objects.filter(uuid=pointer_id, domain=locked).first() if pointer_id else None
        )
        if pointed is not None:
            if locked.live_revision_id == pointed.pk:
                return "unchanged"
            previous = locked.live_revision
            sources.activate(locked, pointed, rollback=True)
            hugo.activate(locked, pointed)
            locked.live_revision = pointed
            locked.save(update_fields=["live_revision"])
            ReleaseEvent.objects.create(
                domain=locked,
                action=ReleaseEvent.Action.RECOVERED,
                revision=pointed,
                previous_revision=previous,
            )
            return "recovered"
        if locked.live_revision is not None:
            storage.set_live_pointer(locked.uuid, locked.live_revision.uuid)
            ReleaseEvent.objects.create(
                domain=locked,
                action=ReleaseEvent.Action.REPAIRED,
                revision=locked.live_revision,
            )
            return "repaired"
        return "unchanged"


def reconcile_all(report: Callable[[str, str], None] | None = None) -> None:
    for domain in Domain.objects.all():
        outcome = reconcile(domain)
        if report:
            report(domain.hostname, outcome)


def current_config_snapshot(domain: Domain) -> dict[str, object]:
    """Aktueller Stand der Funktionskonfiguration der Domain (ohne Secret-Werte)."""
    from apps.functions.snapshot import build_snapshot  # noqa: PLC0415 (vermeidet Importzyklus)

    return build_snapshot(domain) if settings.FEATURES.functions else {}


def review_blockers(domain: Domain, draft: Revision, baseline: Revision | None) -> list[str]:
    """Gründe, die eine Freigabe sperren. Der visuelle Review ergänzt hier seine Prüfungen."""
    blockers: list[str] = []
    if draft.config_snapshot and not settings.FEATURES.functions:
        blockers.append(
            "Der Entwurf enthält deaktivierte Funktionen. Das Profil wieder aktivieren "
            "oder einen neuen Entwurf ohne Funktionen hochladen."
        )
    elif draft.config_snapshot != current_config_snapshot(domain):
        blockers.append(
            "Die Funktionskonfiguration hat sich geändert. Unter „Funktionen“ "
            "die Konfiguration übernehmen und den neuen Entwurf prüfen."
        )
    blockers.extend(_extra_blockers(domain, draft, baseline))
    return blockers


_REVIEW_GATES: list[Callable[[Domain, Revision, Revision | None], list[str]]] = []


def register_review_gate(gate: Callable[[Domain, Revision, Revision | None], list[str]]) -> None:
    """Meldet eine Prüfung an, die eine Freigabe sperren kann (z. B. der visuelle Review)."""
    if gate not in _REVIEW_GATES:
        _REVIEW_GATES.append(gate)


def _extra_blockers(domain: Domain, draft: Revision, baseline: Revision | None) -> list[str]:
    blockers: list[str] = []
    for gate in _REVIEW_GATES:
        blockers.extend(gate(domain, draft, baseline))
    return blockers


def live_revision_for(domain: Domain) -> Revision | None:
    """Release-ID aus derselben Quelle wie die statischen Dateien: der Live-Zeiger."""
    pointer = storage.read_live_pointer(domain.uuid)
    if pointer is None:
        return None
    return Revision.objects.filter(domain=domain, uuid=pointer).first()


def approve_draft(
    user: User, domain: Domain, draft: Revision, baseline: Revision | None
) -> Revision:
    """Gibt genau den benannten Draft gegen genau die benannte Vergleichsbasis frei."""
    if not has_domain_permission(user, domain, DomainPermission.REVIEW):
        raise PermissionDenied
    with transaction.atomic():
        locked = Domain.objects.select_for_update().get(pk=domain.pk)
        if locked.draft_revision_id is None:
            raise NoDraftError("Es gibt keinen aktiven Entwurf.")
        if locked.draft_revision_id != draft.pk:
            raise StaleReviewError(
                "Der Entwurf wurde inzwischen ersetzt. Bitte den neuen Stand prüfen."
            )
        if locked.live_revision_id != (baseline.pk if baseline else None):
            raise StaleReviewError(
                "Der Live-Stand hat sich seit dem Review geändert. Bitte erneut prüfen."
            )
        blockers = review_blockers(locked, draft, baseline)
        if blockers:
            raise StaleReviewError(" ".join(blockers))
        switch_live(locked, draft, ReleaseEvent.Action.APPROVED, actor_user=user)
        locked.draft_revision = None
        locked.save(update_fields=["draft_revision"])
        return draft


def discard_draft(user: User, domain: Domain, draft: Revision) -> Revision:
    """Verwirft den aktiven Draft. Die Revision bleibt in der Historie."""
    if not has_domain_permission(user, domain, DomainPermission.REVIEW):
        raise PermissionDenied
    with transaction.atomic():
        locked = Domain.objects.select_for_update().get(pk=domain.pk)
        if locked.draft_revision_id is None:
            raise NoDraftError("Es gibt keinen aktiven Entwurf.")
        if locked.draft_revision_id != draft.pk:
            raise StaleReviewError("Der Entwurf wurde inzwischen ersetzt.")
        locked.draft_revision = None
        locked.save(update_fields=["draft_revision"])
        ReleaseEvent.objects.create(
            domain=locked,
            action=ReleaseEvent.Action.DISCARDED,
            revision=draft,
            actor_user=user,
        )
        return draft
