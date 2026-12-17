"""Prüft nach einem Restore, ob Datenbank, Release-Dateien und Schlüssel zusammenpassen."""

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.ops import restore


class Command(BaseCommand):
    help = "Release-Zeiger, Artefakte und Secrets auf Konsistenz prüfen (ändert nichts)."

    def handle(self, *args: Any, **options: Any) -> None:  # noqa: ARG002
        report = restore.check()
        self.stdout.write(
            f"{report.domains} Domain(s), {report.revisions} Revision(en), "
            f"{report.secrets} Secret(s) geprüft."
        )
        if not report.ok:
            for problem in report.problems:
                self.stderr.write(f"PROBLEM: {problem}")
            raise CommandError(f"{len(report.problems)} Problem(e) gefunden.")
        self.stdout.write("Alles konsistent.")
