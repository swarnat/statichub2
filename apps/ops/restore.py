"""Konsistenzprüfung nach einem Restore (oder jederzeit im Betrieb).

Prüft, dass Datenbank, Release-Dateien und Anwendungsschlüssel zusammenpassen:
Release-Zeiger zeigen auf vorhandene Artefakte, und Secrets lassen sich entschlüsseln.
Die Prüfung ändert nichts und gibt nie einen Secret-Wert aus.
"""

from dataclasses import dataclass, field

from apps.domains.models import Domain
from apps.functions import crypto
from apps.functions.errors import FunctionError
from apps.functions.models import Secret
from apps.releases import blobs, storage
from apps.releases.archive import tree_hash
from apps.releases.models import Revision


@dataclass
class RestoreReport:
    domains: int = 0
    revisions: int = 0
    secrets: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _check_revisions(domain: Domain, report: RestoreReport) -> None:
    verified: set[str] = set()
    for revision in Revision.objects.filter(domain=domain):
        report.revisions += 1
        artifact = storage.artifact_path(domain.uuid, revision.artifact_hash)
        if not artifact.is_dir():
            report.problems.append(
                f"{domain.hostname}: Artefakt von Revision {revision.number} fehlt "
                f"({revision.artifact_hash[:12]})."
            )
            continue
        link = storage.revision_path(domain.uuid, revision.uuid)
        try:
            if not link.is_symlink() or link.resolve(strict=True) != artifact:
                report.problems.append(
                    f"{domain.hostname}: Falsches Ziel der Revision {revision.number}."
                )
            if revision.artifact_hash not in verified:
                if tree_hash(blobs.manifest(artifact)) != revision.artifact_hash:
                    report.problems.append(
                        f"{domain.hostname}: Prüfsummenfehler in Revision {revision.number}."
                    )
                verified.add(revision.artifact_hash)
        except (OSError, RuntimeError, blobs.ArtifactIntegrityError):
            report.problems.append(
                f"{domain.hostname}: Unsichere oder unlesbare Revision {revision.number}."
            )


def _check_pointer(domain: Domain, report: RestoreReport) -> None:
    pointer = storage.read_live_pointer(domain.uuid)
    live = domain.live_revision
    if live is None:
        if pointer is not None:
            report.problems.append(
                f"{domain.hostname}: Live-Zeiger gesetzt, aber kein Live-Stand in der Datenbank."
            )
        return
    if pointer is None:
        report.problems.append(
            f"{domain.hostname}: Live-Zeiger fehlt (reconcile_releases ausführen)."
        )
    elif pointer != live.uuid:
        report.problems.append(
            f"{domain.hostname}: Live-Zeiger weicht von der Datenbank ab "
            "(reconcile_releases ausführen)."
        )
    elif not storage.live_path(domain.uuid).resolve().is_dir():
        report.problems.append(f"{domain.hostname}: Live-Zeiger zeigt ins Leere.")


def _check_secrets(report: RestoreReport) -> None:
    for secret in Secret.objects.select_related("domain"):
        report.secrets += 1
        try:
            crypto.decrypt(secret.ciphertext)
        except FunctionError as exc:
            report.problems.append(
                f"{secret.domain.hostname}: Secret {secret.environment}/{secret.name} "
                f"ist nicht lesbar ({exc.code})."
            )


def check() -> RestoreReport:
    report = RestoreReport()
    for domain in Domain.objects.select_related("live_revision", "draft_revision"):
        report.domains += 1
        _check_revisions(domain, report)
        _check_pointer(domain, report)
    _check_secrets(report)
    return report
