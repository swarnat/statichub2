"""Gleicht Live-Zeiger und Datenbank nach einem Abbruch an."""

from typing import Any

from django.core.management.base import BaseCommand

from apps.releases.services import reconcile_all


class Command(BaseCommand):
    help = "Stellt den maßgeblichen Live-Stand jeder Domain konsistent her."

    def handle(self, *args: Any, **options: Any) -> None:  # noqa: ARG002
        reconcile_all(lambda host, outcome: self.stdout.write(f"{host}: {outcome}"))
