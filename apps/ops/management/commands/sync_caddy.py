"""Schreibt, prüft und lädt die Caddy-Konfiguration."""

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.ops import caddy


class Command(BaseCommand):
    help = "Erzeugt die Caddyfile aus der Datenbank, prüft sie und lädt Caddy neu."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--print", action="store_true", dest="print_only", help="nur ausgeben")
        parser.add_argument("--no-reload", action="store_true")

    def handle(self, *args: Any, **options: Any) -> None:  # noqa: ARG002
        if options["print_only"]:
            self.stdout.write(caddy.render_caddyfile())
            return
        try:
            changed = caddy.sync(reload=not options["no_reload"])
        except caddy.CaddyError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write("Caddy-Konfiguration aktualisiert." if changed else "Keine Änderung.")
