"""Schreibt, prüft und lädt die Caddy-Konfiguration."""

import logging
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.ops import caddy
from config.errorlog import log_failure

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Erzeugt die Caddyfile aus der Datenbank, prüft sie und lädt Caddy neu."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--print", action="store_true", dest="print_only", help="nur ausgeben")
        parser.add_argument("--no-reload", action="store_true")
        parser.add_argument(
            "--startup", action="store_true", help="laufendes Caddy neu laden, falls erreichbar"
        )

    def _reload_running(self) -> None:
        """Nach einem Update läuft Caddy oft mit der bisherigen Konfiguration weiter."""
        try:
            caddy.sync()
        except caddy.CaddyError as exc:
            log_failure(
                logger,
                exc,
                "Caddy läuft noch nicht und liest die Konfiguration beim Start",
                level=logging.INFO,
            )

    def handle(self, *args: Any, **options: Any) -> None:  # noqa: ARG002
        if options["print_only"]:
            self.stdout.write(caddy.render_caddyfile())
            return
        try:
            changed = caddy.sync(reload=not (options["no_reload"] or options["startup"]))
            if options["startup"]:
                self._reload_running()
        except caddy.CaddyError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write("Caddy-Konfiguration aktualisiert." if changed else "Keine Änderung.")
