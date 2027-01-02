"""Refresh a single due input outside the short domain publication lock."""

import logging
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from apps.domains.models import Domain
from config.errorlog import log_failure

from . import hugo, originals, services, sources, storage, templates
from .archive import extract_archive
from .errors import ReleaseError
from .inventory import analyze_site
from .models import DataSchedule, DataSource, ReleaseEvent, Revision, RevisionReport

logger = logging.getLogger(__name__)
_LEASE = timedelta(minutes=10)
# Abruf, Bau und Übertragung eines großen Hugo-Projekts.
_HUGO_LEASE = timedelta(minutes=30)
_RETRY = timedelta(hours=1)


def _free(prefix: str, now: datetime) -> Q:
    return Q(**{f"{prefix}lease_until__isnull": True}) | Q(**{f"{prefix}lease_until__lte": now})


def claim(*, for_hugo: bool = False) -> DataSource | None:
    """Nächste fällige Quelle. Hugo-Projekte aktualisiert ausschließlich der Hugo-Worker."""
    is_hugo = Q(domain__live_revision__context_hashes__has_key=hugo.MANIFEST)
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
            .filter(_free("domain__dataschedule__", now), is_hugo if for_hugo else ~is_hugo)
            .select_related("domain", "domain__dataschedule")
            .select_for_update(of=("domain",), skip_locked=True)
            .order_by("next_run", "pk")
            .first()
        )
        if source:
            schedule = source.domain.dataschedule
            schedule.generation = uuid.uuid4()
            schedule.lease_until = now + (_HUGO_LEASE if for_hugo else _LEASE)
            schedule.save()
        return source


def rebuild(base: Revision, values: dict[str, Any], staging: Path) -> templates.Artifact:
    domain = base.domain
    is_hugo = hugo.built(base)
    if is_hugo and base.renderer_version != hugo.version():
        raise ReleaseError("StaticHub baut jetzt anders mit Hugo. Bitte Website erneut hochladen.")
    if not is_hugo and base.renderer_version != templates.version():
        raise ReleaseError("Renderer geändert. Bitte Website erneut deployen.")
    if originals.removed(domain.uuid, base.archive_sha256):
        raise ReleaseError("Das Originalarchiv wurde bereits entfernt. Website erneut hochladen.")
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
    install = hugo.install if is_hugo else templates.install
    return install(domain.uuid, staging, (archive, checksum), extracted, values)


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
    if hugo.built(revision):
        transaction.on_commit(lambda: hugo.prune_images(domain.pk), robust=True)
    if direct:
        services.switch_live(domain, revision, ReleaseEvent.Action.UPLOAD_LIVE)
    else:
        domain.dataschedule.pending = True
        domain.dataschedule.save(update_fields=["pending"])
        services.set_draft(domain, revision, None)
        transaction.on_commit(lambda: services.enqueue_review(domain.pk, revision.pk))


def current(schedule: DataSchedule, base: Revision) -> Domain | None:
    locked = Domain.objects.select_for_update().get(pk=schedule.domain_id)
    if locked.live_revision_id != base.pk or locked.dataschedule.generation != schedule.generation:
        return None
    if storage.read_live_pointer(locked.uuid) != base.uuid:
        raise ReleaseError("Live-Zeiger prüfen.")
    locked.dataschedule.lease_until = None
    locked.dataschedule.save(update_fields=["lease_until"])
    return locked


def execute(source: DataSource, base: Revision) -> None:
    rows = hugo.fetch(source) if hugo.built(base) else sources.fetch(source)
    values = {s.name: s.values for s in source.domain.data_sources.filter(active=True)}
    previous = sources.digest(values)
    values[source.name] = rows
    artifact = None
    # Ein bereits gerenderter Draft ist noch keine Live-Veröffentlichung.
    pending = source.domain.dataschedule.pending and publishes_live(source.domain)
    if pending or sources.digest(values) != previous:
        with storage.staging_dir() as staging:
            artifact = rebuild(base, values, staging)
            report = analyze_site(artifact.path, base.domain.own_hostnames)
    with transaction.atomic():
        domain = current(source.domain.dataschedule, base)
        if domain:
            sources.record(source, rows)
            if artifact is None:
                return
            if artifact.result.content_hash == base.artifact_hash:
                domain.dataschedule.pending = False
                domain.dataschedule.save(update_fields=["pending"])
                return
            publish(domain, base, values, artifact, report)


def _claim_night() -> DataSchedule | None:
    now = timezone.now()
    with transaction.atomic():
        schedule = (
            DataSchedule.objects.filter(_free("", now), rebuild_at__lte=now, paused=False)
            .select_related("domain__live_revision")
            .select_for_update(of=("domain",), skip_locked=True)
            .order_by("rebuild_at")
            .first()
        )
        if schedule:
            schedule.generation = uuid.uuid4()
            schedule.lease_until = now + _HUGO_LEASE
            # Fällig bleibt der Bau bis zum Ergebnis, sonst ginge er bei einem Neustart verloren.
            schedule.save(update_fields=["generation", "lease_until"])
        return schedule


def _rebuild_tonight(schedule: DataSchedule, base: Revision) -> None:
    """Derselbe Upload mit denselben Daten, nur der Tag ist ein anderer."""
    with storage.staging_dir() as staging:
        artifact = rebuild(base, base.source_data, staging)
        changed = artifact.result.content_hash != base.artifact_hash
        report = analyze_site(artifact.path, base.domain.own_hostnames) if changed else {}
    with transaction.atomic():
        domain = current(schedule, base)
        # Ein Entwurf kann während des Baus entstanden sein, er behält Vorrang.
        if domain and changed and (publishes_live(domain) or not domain.draft_revision_id):
            publish(domain, base, base.source_data, artifact, report)


def run_night() -> bool:
    """Täglicher Bau: Abgelaufene Beiträge verschwinden auch ohne neue Daten."""
    schedule = _claim_night()
    if schedule is None:
        return False
    base = schedule.domain.live_revision
    waiting = schedule.domain.draft_revision_id and not publishes_live(schedule.domain)
    values: dict[str, Any] = {
        "rebuild_error": "",
        "rebuild_at": hugo.next_night(timezone.now()),
    }
    try:
        if base is not None and hugo.built(base) and not waiting:
            _rebuild_tonight(schedule, base)
    except (OSError, ReleaseError, ValueError) as exc:
        log_failure(logger, exc, "Täglicher Hugo-Bau (%s)", schedule.domain)
        message = str(exc) if isinstance(exc, ReleaseError) else "Täglicher Bau fehlgeschlagen."
        values = {"rebuild_error": message[:500], "rebuild_at": timezone.now() + _RETRY}
    # Nach einem zwischenzeitlichen Upload gehört der Zeitplan schon der neuen Revision.
    DataSchedule.objects.filter(
        pk=schedule.pk, generation=schedule.generation, domain__live_revision=base
    ).update(lease_until=None, **values)
    return True


def run_due(*, for_hugo: bool = False) -> bool:
    if not settings.FEATURES.functions:
        return False
    source = claim(for_hugo=for_hugo)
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
