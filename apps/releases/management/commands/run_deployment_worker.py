"""Verarbeitet persistente Uploads."""

import time
from typing import Any

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from apps.releases.jobs import run_next


class Command(BaseCommand):
    help = "Verarbeitet Deployments in Eingangsreihenfolge."

    def handle(self, *_args: Any, **_options: Any) -> None:
        while True:
            close_old_connections()
            if not run_next():
                time.sleep(1)
