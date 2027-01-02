"""Geordnetes Ende dauerhaft laufender Worker."""

import signal
from types import FrameType


class StopSignal:
    """Wahr, sobald Docker den Container beendet. Der laufende Auftrag wird noch fertig."""

    def __init__(self) -> None:
        self._stop = False
        signal.signal(signal.SIGTERM, self._request)
        signal.signal(signal.SIGINT, self._request)

    def _request(self, _signum: int, _frame: FrameType | None) -> None:
        self._stop = True

    def __bool__(self) -> bool:
        return self._stop
