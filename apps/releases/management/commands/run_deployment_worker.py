"""Verarbeitet persistente Uploads."""

import time
from typing import Any

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from apps.releases.jobs import run_next
from apps.releases.refresh import run_due


class Command(BaseCommand):
    help = "Verarbeitet Deployments in Eingangsreihenfolge."

    def handle(self, *_args: Any, **_options: Any) -> None:
        while True:
            close_old_connections()
            uploaded = run_next()
            if not run_due() and not uploaded:
                time.sleep(1)
