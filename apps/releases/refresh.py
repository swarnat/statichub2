"""Refresh a single due input outside the short domain publication lock."""

import logging
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from apps.domains.models import Domain
from config.errorlog import log_failure

from . import services, sources, storage, templates
from .archive import extract_archive
from .errors import ReleaseError
from .inventory import analyze_site
from .models import DataSource, ReleaseEvent, Revision, RevisionReport

logger = logging.getLogger(__name__)


def claim() -> DataSource | None:
    now = timezone.now()
    with transaction.atomic():
        source = (
            DataSource.objects.filter(
                active=True,
                paused=False,
                approved=True,
                next_run__lte=now,
                domain__dataschedule__paused=False,
            )
            .filter(
                Q(domain__dataschedule__lease_until__isnull=True)
                | Q(domain__dataschedule__lease_until__lte=now)
            )
            .select_related("domain", "domain__dataschedule")
            .select_for_update(of=("domain",), skip_locked=True)
            .order_by("next_run", "pk")
            .first()
        )
        if source:
            schedule = source.domain.dataschedule
            schedule.generation = uuid.uuid4()
            schedule.lease_until = now + timedelta(minutes=10)
            schedule.save()
        return source


def rebuild(base: Revision, values: dict[str, Any], staging: Path) -> templates.Artifact:
    if base.renderer_version != templates.version():
        raise ReleaseError("Renderer geändert. Bitte Website erneut deployen.")
    domain = base.domain
    original = storage.root() / "originals" / domain.uuid.hex / base.archive_sha256
    archive = staging / "archive"
    with original.open("rb") as stream:
        checksum, _ = services.save_upload(stream, archive)
    if checksum != base.archive_sha256:
        raise ReleaseError("Originalarchiv beschädigt.")
    root = staging / "content"
    root.mkdir()
    extracted = extract_archive(archive, root)
    if extracted.content_hash != base.input_hash:
        raise ReleaseError("Eingabedaten beschädigt.")
    return templates.install(domain.uuid, staging, (archive, checksum), extracted, values)


def publishes_live(domain: Domain) -> bool:
    return domain.mode == Domain.Mode.DIRECT or domain.dataschedule.automatic


def publish(
    domain: Domain,
    base: Revision,
    values: dict[str, Any],
    artifact: templates.Artifact,
    report: dict[str, object],
) -> None:
    direct = publishes_live(domain)
    if not direct and domain.draft_revision_id:
        raise ReleaseError("Aktiver Entwurf hat Vorrang.")
    result = artifact.result
    revision = Revision.objects.create(
        domain=domain,
        number=(domain.revisions.aggregate(m=Max("number"))["m"] or 0) + 1,
        artifact_hash=result.content_hash,
        renderer_version=artifact.version,
        context_hashes=artifact.context_hashes,
        input_hash=artifact.input_hash,
        archive_sha256=base.archive_sha256,
        git_commit=base.git_commit,
        pipeline_ref=base.pipeline_ref,
        config_snapshot=base.config_snapshot,
        source_ids=base.source_ids,
        source_data=values,
        refreshed_from=base,
        file_count=result.file_count,
        total_bytes=result.total_bytes,
    )
    RevisionReport.objects.create(revision=revision, data=report)
    storage.link_revision(domain.uuid, revision.uuid, revision.artifact_hash)
    if direct:
        services.switch_live(domain, revision, ReleaseEvent.Action.UPLOAD_LIVE)
    else:
        domain.dataschedule.pending = True
        domain.dataschedule.save(update_fields=["pending"])
        services.set_draft(domain, revision, None)
        transaction.on_commit(lambda: services.enqueue_review(domain.pk, revision.pk))


def current(source: DataSource, base: Revision) -> Domain | None:
    locked = Domain.objects.select_for_update().get(pk=source.domain_id)
    if (
        locked.live_revision_id != base.pk
        or locked.dataschedule.generation != source.domain.dataschedule.generation
    ):
        return None
    if storage.read_live_pointer(locked.uuid) != base.uuid:
        raise ReleaseError("Live-Zeiger prüfen.")
    locked.dataschedule.lease_until = None
    locked.dataschedule.save(update_fields=["lease_until"])
    return locked


def execute(source: DataSource, base: Revision) -> None:
    rows = sources.fetch(source)
    values = {s.name: s.values for s in source.domain.data_sources.filter(active=True)}
    previous = sources.digest(values)
    values[source.name] = rows
    artifact = None
    # Ein bereits gerenderter Draft ist noch keine Live-Veröffentlichung.
    pending = source.domain.dataschedule.pending and publishes_live(source.domain)
    if pending or sources.digest(values) != previous:
        with storage.staging_dir() as staging:
            artifact = rebuild(base, values, staging)
            report = analyze_site(artifact.path, {base.domain.hostname, base.domain.draft_hostname})
    with transaction.atomic():
        domain = current(source, base)
        if domain:
            sources.record(source, rows)
            if artifact is None:
                return
            if artifact.result.content_hash == base.artifact_hash:
                domain.dataschedule.pending = False
                domain.dataschedule.save(update_fields=["pending"])
                return
            publish(domain, base, values, artifact, report)


def run_due() -> bool:
    if not settings.FEATURES.functions:
        return False
    source = claim()
    if not source:
        return False
    base = source.domain.live_revision
    if base is None or base.source_ids.get(source.name) != source.pk:
        return False
    try:
        execute(source, base)
    except (OSError, ReleaseError, ValueError) as exc:
        log_failure(logger, exc, "Datenquelle %s (%s)", source.name, source.domain)
        with transaction.atomic():
            locked = Domain.objects.select_for_update().get(pk=source.domain_id)
            if locked.dataschedule.generation == source.domain.dataschedule.generation:
                # Eine zurückgerollte Transaktion setzt Python-Objekte nicht zurück.
                source.refresh_from_db()
                locked.dataschedule.lease_until = None
                locked.dataschedule.save(update_fields=["lease_until"])
                sources.record(
                    source,
                    None,
                    str(exc)
                    if isinstance(exc, ReleaseError)
                    else "Datenaktualisierung fehlgeschlagen.",
                )
    return True
