"""Hebt die Anmeldesperre nach Fehlversuchen auf."""

from typing import Any

from django.core.management.base import BaseCommand

from apps.core.models import LoginAttempt


class Command(BaseCommand):
    help = "Hebt die Anmeldesperre nach zu vielen Fehlversuchen für alle auf."

    def handle(self, *_args: Any, **_options: Any) -> None:
        count, _ = LoginAttempt.objects.all().delete()
        self.stdout.write(f"{count} Fehlversuche gelöscht. Anmeldungen sind wieder möglich.")
