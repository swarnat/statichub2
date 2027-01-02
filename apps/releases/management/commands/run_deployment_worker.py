"""Verarbeitet persistente Uploads."""

import time
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from apps.core.stopping import StopSignal
from apps.functions.retention import purge
from apps.releases import storage
from apps.releases.jobs import run_next
from apps.releases.refresh import run_due


class Command(BaseCommand):
    help = "Verarbeitet Deployments in Eingangsreihenfolge."

    def handle(self, *_args: Any, **_options: Any) -> None:
        next_purge = 0.0
        stop = StopSignal()
        while not stop:
            close_old_connections()
            if time.monotonic() >= next_purge:
                storage.purge_staging()
                if settings.FEATURES.purge:
                    purge(30)
                next_purge = time.monotonic() + 86400
            uploaded = run_next()
            if not run_due() and not uploaded:
                time.sleep(1)
