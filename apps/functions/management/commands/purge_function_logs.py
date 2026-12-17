"""Löscht alte Funktionsprotokolle und erledigte Mail-Jobs (Datensparsamkeit)."""

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.functions import retention


class Command(BaseCommand):
    help = "Löscht Aufrufprotokolle und erledigte Mail-Jobs, die älter als --days Tage sind."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--days", type=int, default=30)

    def handle(self, *args: Any, **options: Any) -> None:  # noqa: ARG002
        if options["days"] < 1:
            raise CommandError("--days muss mindestens 1 sein.")
        result = retention.purge(options["days"])
        self.stdout.write(
            f"{result['executions']} Aufrufprotokolle und {result['mail_jobs']} Mail-Jobs gelöscht."
        )
