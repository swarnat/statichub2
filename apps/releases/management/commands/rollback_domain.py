"""Rollback einer Domain auf eine vorhandene Revision (Betrieb)."""

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.domains.hostnames import normalize_hostname
from apps.domains.models import Domain
from apps.releases.errors import ReleaseError
from apps.releases.models import Revision
from apps.releases.services import rollback_revision_as_operator


class Command(BaseCommand):
    help = "Aktiviert eine vorhandene Revision erneut (Rollback)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("hostname")
        parser.add_argument("revision", type=int, help="Revisionsnummer innerhalb der Domain")
        parser.add_argument(
            "--allow-missing",
            action="store_true",
            help="Rollback trotz fehlender Secrets, Profile oder Funktionstypen",
        )

    def handle(self, *args: Any, **options: Any) -> None:  # noqa: ARG002
        try:
            domain = Domain.objects.get(hostname=normalize_hostname(options["hostname"]))
            revision = Revision.objects.get(domain=domain, number=options["revision"])
        except (Domain.DoesNotExist, Revision.DoesNotExist) as exc:
            raise CommandError("Domain oder Revision nicht gefunden.") from exc
        try:
            rollback_revision_as_operator(domain, revision, allow_missing=options["allow_missing"])
        except ReleaseError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"{domain.hostname}: Revision {revision.number} ist jetzt live.")
