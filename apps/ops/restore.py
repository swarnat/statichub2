"""Konsistenzprüfung nach einem Restore (oder jederzeit im Betrieb).

Prüft, dass Datenbank, Release-Dateien und Anwendungsschlüssel zusammenpassen:
Release-Zeiger zeigen auf vorhandene Artefakte, und Secrets lassen sich entschlüsseln.
Die Prüfung ändert nichts und gibt nie einen Secret-Wert aus.
"""

from dataclasses import dataclass, field

from apps.domains.models import Domain
from apps.editor.models import ImageGenerationProfile, InferenceProfile, SourceRepository
from apps.functions import crypto
from apps.functions.errors import FunctionError
from apps.functions.models import Secret, SMTPProvider
from apps.releases import blobs, storage
from apps.releases.archive import tree_hash
from apps.releases.models import Revision
from apps.releases.provenance import Provenance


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
    provenance, checksums = Provenance(), blobs.Checksums()
    for revision in Revision.objects.filter(domain=domain):
        report.revisions += 1
        if not provenance.matches(revision):
            report.problems.append(
                f"{domain.hostname}: Archiv oder Herkunftsdaten zu Revision "
                f"{revision.number} fehlen oder sind beschädigt."
            )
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
                if tree_hash(blobs.manifest(artifact, checksums)) != revision.artifact_hash:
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


def _check_ciphertext(report: RestoreReport, label: str, ciphertext: str) -> None:
    report.secrets += 1
    try:
        crypto.decrypt(ciphertext)
    except FunctionError as exc:
        report.problems.append(f"{label} ist nicht lesbar ({exc.code}).")


def _check_secrets(report: RestoreReport) -> None:
    for secret in Secret.objects.select_related("domain"):
        label = f"{secret.domain.hostname}: Secret {secret.environment}/{secret.name}"
        _check_ciphertext(report, label, secret.ciphertext)
    for provider in SMTPProvider.objects.all():
        _check_ciphertext(report, f"SMTP-Provider #{provider.pk}", provider.ciphertext)
    for model, label in (
        (SourceRepository, "Quellrepository"),
        (InferenceProfile, "Textprofil"),
        (ImageGenerationProfile, "Bildprofil"),
    ):
        for pk, value in model.objects.exclude(ciphertext="").values_list("pk", "ciphertext"):
            _check_ciphertext(report, f"KI-Editor {label} #{pk}", value)


def check() -> RestoreReport:
    report = RestoreReport()
    for domain in Domain.objects.select_related("live_revision", "draft_revision"):
        report.domains += 1
        _check_revisions(domain, report)
        _check_pointer(domain, report)
    _check_secrets(report)
    return report
