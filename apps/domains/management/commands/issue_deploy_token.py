"""Erzeugt ein Deploy-Token für eine Domain und zeigt es einmalig an."""

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.domains.hostnames import normalize_hostname
from apps.domains.models import DeployToken, Domain


class Command(BaseCommand):
    help = "Erzeugt ein Deploy-Token. Der Wert wird nur einmal angezeigt."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("hostname")
        parser.add_argument("name")

    def handle(self, *args: Any, **options: Any) -> None:  # noqa: ARG002
        try:
            domain = Domain.objects.get(hostname=normalize_hostname(options["hostname"]))
        except Domain.DoesNotExist as exc:
            raise CommandError("Domain nicht gefunden.") from exc
        _token, plaintext = DeployToken.issue(domain, options["name"])
        self.stdout.write(plaintext)
