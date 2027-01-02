"""Baut Hugo-Projekte aus Uploads, nach Datenänderungen und einmal täglich."""

import time
from typing import Any

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from apps.core.stopping import StopSignal
from apps.releases import hugo
from apps.releases.jobs import run_next
from apps.releases.refresh import run_due, run_night


def step() -> bool:
    """Ein Durchlauf. Uploads gehen vor, geplante Arbeiten verhungern aber nicht."""
    uploaded = run_next(hugo.QUEUE)
    return run_due(for_hugo=True) or run_night() or uploaded


class Command(BaseCommand):
    help = "Baut Hugo-Projekte, getrennt von den übrigen Deployments."

    def handle(self, *_args: Any, **_options: Any) -> None:
        stop = StopSignal()
        while not stop:
            close_old_connections()
            if not step():
                time.sleep(1)
