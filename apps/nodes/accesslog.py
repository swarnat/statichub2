"""Zugriffe eines Knotens für die Statistik: lesen, kürzen, an den Master übertragen."""

import json
import logging
import os
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from config.errorlog import log_failure

from .client import Master, MasterError
from .files import write

logger = logging.getLogger(__name__)
CURRENT = "access.log"
MAX_LINES = 1000
MAX_BATCH_BYTES = 1024 * 1024
# LogLynx bricht bei Zeilen über 1 MiB dauerhaft ab.
_MAX_LINE = 16 * 1024
_TIME_BUDGET = 10.0
# LogLynx soll einen Block gelesen haben, bevor der nächste folgt.
_PAUSE = 0.2
_FIELDS = ("level", "ts", "logger", "msg", "bytes_read", "duration", "size", "status")
_REQUEST = ("remote_ip", "client_ip", "remote_port", "proto", "method", "host", "uri")
_TLS = ("version", "cipher_suite", "server_name")


def _pick(source: Any, names: tuple[str, ...]) -> dict[str, Any]:
    """Nur einfache Werte, denn mehr braucht LogLynx nicht."""
    if not isinstance(source, dict):
        return {}
    return {k: source[k] for k in names if isinstance(source.get(k), str | int | float)}


def _headers(source: Any, names: tuple[str, ...]) -> dict[str, list[str]]:
    if not isinstance(source, dict):
        return {}
    found = ((name, source.get(name)) for name in names)
    return {
        name: [values[0]]
        for name, values in found
        if isinstance(values, list) and values and isinstance(values[0], str)
    }


def compact(line: bytes) -> dict[str, Any] | None:
    """Zugriff mit den Angaben, die LogLynx auswertet. `None`, wenn es keiner ist."""
    try:
        raw = json.loads(line)
    except ValueError:
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("request"), dict):
        return None
    entry = _pick(raw, _FIELDS)
    if not isinstance(entry.get("ts"), int | float) or not isinstance(entry.get("logger"), str):
        return None
    if not entry["logger"].startswith("http.log.access"):
        return None
    request = raw["request"]
    entry["request"] = _pick(request, _REQUEST)
    host = entry["request"].get("host")
    if not isinstance(host, str):
        return None
    # LogLynx wird nach dem gespeicherten Hostnamen gefragt, Besucher dürfen ihn anders schreiben.
    entry["request"]["host"] = host.partition(":")[0].rstrip(".").lower()
    entry["request"]["headers"] = _headers(request.get("headers"), ("User-Agent", "Referer"))
    if isinstance(request.get("tls"), dict):
        entry["request"]["tls"] = _pick(request["tls"], _TLS)
    entry["resp_headers"] = _headers(raw.get("resp_headers"), ("Content-Type",))
    return entry


def encode(entries: Iterable[dict[str, Any]]) -> bytes:
    lines = (json.dumps(entry, separators=(",", ":")).encode() for entry in entries)
    return b"".join(line + b"\n" for line in lines if len(line) <= _MAX_LINE)


@dataclass(frozen=True)
class Position:
    inode: int = 0
    offset: int = 0


class LogReader:
    """Liest Caddys Log fortlaufend, auch über Rotationen hinweg."""

    def __init__(self, folder: Path, state: Path) -> None:
        self._folder, self._state = folder, state

    def load(self) -> Position:
        try:
            raw = json.loads(self._state.read_bytes())
            return Position(int(raw["inode"]), int(raw["offset"]))
        except FileNotFoundError:
            return Position()
        except (ValueError, KeyError, TypeError) as exc:
            # Doppelt übertragene Zugriffe erkennt LogLynx.
            log_failure(logger, exc, "Leseposition des Access-Logs unlesbar, beginne von vorn")
            return Position()

    def save(self, position: Position) -> None:
        data = {"inode": position.inode, "offset": position.offset}
        write(self._state, json.dumps(data).encode(), 0o600)

    def _files(self) -> list[tuple[Path, int]]:
        """Dateien mit Inode, älteste zuerst.

        Die aktuelle Datei wird zuerst bestimmt. Rotiert Caddy danach, erscheint sie unter
        neuem Namen und zählt nur einmal, die neue Datei folgt im nächsten Durchgang.
        """
        current = self._folder / CURRENT
        latest = [(current, current.stat().st_ino)] if current.is_file() else []
        found = sorted(
            (info.st_mtime_ns, path.name, info.st_ino)
            for path in self._folder.glob("access-*.log")
            for info in (path.stat(),)
        )
        rotated = [(self._folder / name, inode) for _, name, inode in found]
        known = {inode for _, inode in rotated}
        return rotated + [item for item in latest if item[1] not in known]

    def batches(self) -> Iterator[tuple[bytes, Position]]:
        """Vollständige Zeilen und die Position danach."""
        position = self.load()
        files = self._files()
        start = next((i for i, (_, inode) in enumerate(files) if inode == position.inode), 0)
        for path, inode in files[start:]:
            with path.open("rb") as handle:
                info = os.fstat(handle.fileno())
                if info.st_ino != inode:
                    return  # gerade rotiert, der nächste Durchgang liest den Rest
                same = inode == position.inode and position.offset <= info.st_size
                yield from self._read(handle, Position(inode, position.offset if same else 0))

    @staticmethod
    def _read(handle: BinaryIO, position: Position) -> Iterator[tuple[bytes, Position]]:
        offset = position.offset
        handle.seek(offset)
        while lines := handle.readlines(MAX_BATCH_BYTES // 2):
            if not lines[-1].endswith(b"\n"):
                lines.pop()  # Caddy schreibt noch
            for start in range(0, len(lines), MAX_LINES):
                part = lines[start : start + MAX_LINES]
                offset += sum(map(len, part))
                yield b"".join(part), Position(position.inode, offset)
            if handle.tell() != offset:
                return


@dataclass
class Shipper:
    master: Master
    reader: LogReader
    _reported: bool = False

    def run(self) -> None:
        """Bei einem Fehler bleibt die Position stehen, der nächste Durchgang wiederholt ihn."""
        try:
            self._ship()
            self._reported = False
        except (MasterError, OSError) as exc:
            if not self._reported:
                log_failure(logger, exc, "Zugriffe nicht übertragen, neuer Versuch folgt")
            self._reported = True

    def _ship(self) -> None:
        deadline = time.monotonic() + _TIME_BUDGET
        for raw, position in self.reader.batches():
            entries = (compact(line) for line in raw.splitlines())
            data = encode(entry for entry in entries if entry)
            if data:
                self.master.ship(data)
                time.sleep(_PAUSE)
            self.reader.save(position)
            if time.monotonic() > deadline:
                return
