"""Dauerhaft laufender Worker für Review-Jobs (ein Browser-Job gleichzeitig)."""

import signal
import time
from types import FrameType
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from apps.reviews.worker import run_next_job


class Command(BaseCommand):
    help = "Arbeitet Review-Jobs ab. Mit --once endet der Worker, wenn nichts mehr zu tun ist."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--once", action="store_true")
        parser.add_argument("--interval", type=float, default=3.0)

    def handle(self, *args: Any, **options: Any) -> None:  # noqa: ARG002
        stop = False

        def _stop(_signum: int, _frame: FrameType | None) -> None:
            nonlocal stop
            stop = True

        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
        while not stop:
            worked = run_next_job()
            if worked:
                self.stdout.write("Job abgearbeitet.")
                continue
            if options["once"]:
                break
            time.sleep(options["interval"])
