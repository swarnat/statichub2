"""Neue Funktionskonfiguration mit den unveränderten Dateien des angezeigten Stands."""

from dataclasses import dataclass
from typing import Any

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Max

from apps.domains.models import Domain
from apps.domains.permissions import DomainPermission, has_domain_permission
from apps.functions.models import FunctionAudit
from apps.functions.services import require_functions
from apps.functions.snapshot import build_snapshot, runtime_problems

from . import services, sources, storage
from .errors import ReleaseError
from .models import ReleaseEvent, Revision, RevisionReport


@dataclass(frozen=True)
class Plan:
    base: Revision
    snapshot: dict[str, Any]
    stamp: str
    direct: bool
    from_draft: bool

    @property
    def changed(self) -> bool:
        return bool(self.snapshot != self.base.config_snapshot)

    @property
    def changes(self) -> list[str]:
        before = _entries(self.base.config_snapshot)
        after = _entries(self.snapshot)
        result = []
        for key in sorted(before.keys() | after.keys()):
            if key not in after:
                result.append(f"Entfernt · {key}")
            elif key not in before:
                result.append(f"Neu · {key}")
            elif before[key] != after[key]:
                result.append(f"Geändert · {key}")
        return result


def _entries(snapshot: dict[str, Any]) -> dict[str, Any]:
    entries = {f"{e['method']} {e['path']}": e for e in snapshot.get("endpoints", [])}
    entries.update(
        {f"Zustellprofil {key}": value for key, value in snapshot.get("profiles", {}).items()}
    )
    return entries


def plan(domain: Domain) -> Plan | None:
    direct = domain.mode == Domain.Mode.DIRECT
    draft = None if direct else domain.draft_revision
    base = draft or domain.live_revision
    if base is None or base.domain_id != domain.pk:
        return None
    snapshot = build_snapshot(domain)
    stamp = sources.digest(
        [domain.pk, domain.mode, domain.live_revision_id, domain.draft_revision_id, snapshot]
    )
    return Plan(base, snapshot, stamp, direct, draft is not None)


def _check_files(domain: Domain, base: Revision) -> None:
    live = domain.live_revision
    if storage.read_live_pointer(domain.uuid) != (live.uuid if live else None):
        raise ReleaseError("Live-Zeiger stimmt nicht mit der Datenbank überein.")
    artifact = storage.artifact_path(domain.uuid, base.artifact_hash)
    if artifact.is_symlink() or not artifact.is_dir():
        raise ReleaseError("Die Dateien der Ausgangsrevision sind nicht verfügbar.")


def _create(domain: Domain, change: Plan) -> Revision:
    base = change.base
    revision = Revision.objects.create(
        domain=domain,
        number=(domain.revisions.aggregate(m=Max("number"))["m"] or 0) + 1,
        configured_from=base,
        artifact_hash=base.artifact_hash,
        renderer_version=base.renderer_version,
        context_hashes=base.context_hashes,
        input_hash=base.input_hash,
        archive_sha256=base.archive_sha256,
        git_commit=base.git_commit,
        pipeline_ref=base.pipeline_ref,
        config_snapshot=change.snapshot,
        source_ids=base.source_ids,
        source_data=base.source_data,
        file_count=base.file_count,
        total_bytes=base.total_bytes,
    )
    if hasattr(base, "report"):
        RevisionReport.objects.create(revision=revision, data=base.report.data)
    storage.link_revision(domain.uuid, revision.uuid, revision.artifact_hash)
    return revision


@transaction.atomic
def apply_configuration(user: User, domain: Domain, stamp: str) -> Revision:
    locked = Domain.objects.select_for_update().get(pk=domain.pk)
    require_functions(user, locked)
    if locked.mode == Domain.Mode.DIRECT and not has_domain_permission(
        user, locked, DomainPermission.REVIEW
    ):
        raise PermissionDenied
    change = plan(locked)
    if change is None:
        raise ReleaseError("Bitte zuerst eine Website hochladen.")
    if not change.changed:
        raise ReleaseError("Die Konfiguration ist bereits übernommen.")
    if stamp != change.stamp:
        raise ReleaseError("Der Stand hat sich geändert. Bitte vor dem Übernehmen erneut prüfen.")
    problems = runtime_problems(locked, change.snapshot)
    if problems:
        raise ReleaseError(" ".join(problems))
    _check_files(locked, change.base)
    revision = _create(locked, change)
    FunctionAudit.objects.create(
        domain=locked,
        user=user,
        action="config_applied",
        target=f"Revision {change.base.number} → {revision.number}",
    )
    if change.direct:
        services.switch_live(locked, revision, ReleaseEvent.Action.CONFIG_LIVE, actor_user=user)
    else:
        services.set_draft(locked, revision, None, actor_user=user)
        transaction.on_commit(lambda: services.enqueue_review(locked.pk, revision.pk))
    return revision
