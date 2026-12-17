"""Dauerhaft laufender Worker für Funktions-Hintergrundjobs (E-Mail-Zustellung)."""

import signal
import time
from types import FrameType
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from apps.functions.worker import run_next_job


class Command(BaseCommand):
    help = "Stellt wartende E-Mails zu. Mit --once endet der Worker, wenn nichts mehr zu tun ist."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--once", action="store_true")
        parser.add_argument("--interval", type=float, default=2.0)

    def handle(self, *args: Any, **options: Any) -> None:  # noqa: ARG002
        stop = False

        def _stop(_signum: int, _frame: FrameType | None) -> None:
            nonlocal stop
            stop = True

        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
        while not stop:
            if run_next_job():
                self.stdout.write("Job abgearbeitet.")
                continue
            if options["once"]:
                break
            time.sleep(options["interval"])
