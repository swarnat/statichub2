"""Stellt gepufferte Formulareingaben zu, sobald der Master wieder antwortet."""

import logging
import time
from dataclasses import dataclass

from config.errorlog import log_failure

from .client import Master, MasterError
from .queue import Queue, age_seconds

logger = logging.getLogger(__name__)
MAX_AGE = 14 * 24 * 3600
_KEY_INTERVAL = 60.0
# Eine lange Warteschlange soll den Abgleich der Websites nicht aufhalten.
_TIME_BUDGET = 20.0
# Gilt je Anfrage, auch wenn nur Django hängt und der Sync-Dienst weiter antwortet.
REQUEST_TIMEOUT = 10.0


@dataclass
class Courier:
    master: Master
    queue: Queue
    _key_at: float | None = None
    _failed: int = 0
    _reported: bool = False

    def run(self) -> None:
        """Fehler einzelner Einträge halten die übrigen nicht auf. Alles Offene bleibt liegen."""
        try:
            self._expire()
            self._refresh_key()
            self._deliver()
            self._reported = False
        except MasterError as exc:
            # Ein längerer Ausfall soll das Log nicht mit derselben Meldung füllen.
            if not self._reported:
                log_failure(logger, exc, "Warteschlange nicht abgeglichen, Eingaben bleiben liegen")
            self._reported = True
        except OSError as exc:
            log_failure(logger, exc, "Warteschlange nicht lesbar")

    def _refresh_key(self) -> None:
        now = time.monotonic()
        if self._key_at is not None and now - self._key_at < _KEY_INTERVAL:
            return
        self.queue.set_key(self.master.queue_key())
        self._key_at = now

    def _deliver(self) -> None:
        deadline, failed, sent = time.monotonic() + _TIME_BUDGET, 0, 0
        for entry in self.queue.entries():
            if time.monotonic() > deadline:
                break
            try:
                self.master.deliver(entry.read_bytes())
            except MasterError as exc:
                if not exc.status:
                    raise
                failed += 1
                if failed > self._failed:
                    log_failure(logger, exc, "Eingabe %s nicht zugestellt", entry.stem)
                continue
            entry.unlink()
            sent += 1
        self._failed = failed
        if sent:
            logger.info("%s gepufferte Eingabe(n) zugestellt", sent)

    def _expire(self) -> None:
        for entry in self.queue.entries():
            if age_seconds(entry) <= MAX_AGE:
                break
            logger.error("Eingabe %s nach 14 Tagen ohne Zustellung gelöscht", entry.stem)
            entry.unlink()
