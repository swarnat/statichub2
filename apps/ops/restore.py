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
from apps.releases import storage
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
    for revision in Revision.objects.filter(domain=domain):
        report.revisions += 1
        if not storage.artifact_path(revision.artifact_hash).is_dir():
            report.problems.append(
                f"{domain.hostname}: Artefakt von Revision {revision.number} fehlt "
                f"({revision.artifact_hash[:12]})."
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
