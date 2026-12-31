"""Verzeichnis, das Agent und Formulardienst eines Knotens teilen.

`sites/` und `key` schreibt der Agent, `entries/` füllt der Formulardienst. Geleert wird
`entries/` nur vom Agent. Weitere Verzeichnisse des Knotens sieht der Formulardienst nicht.
"""

import json
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

from .files import write
from .protocol import Form, Site, parse_form
from .sealing import MAX_ENTRY_BYTES

MAX_ENTRIES = 10_000
MAX_ENTRIES_PER_SITE = 2_000
MAX_BYTES = 256 * 1024 * 1024
_KEY_LENGTH = 32
# Gilt für alle Aufrufe des einen Prozesses, sonst könnten sie sich den letzten Platz teilen.
_adding = threading.Lock()


class QueueError(Exception):
    """Die Warteschlange nimmt nichts mehr an."""


@dataclass(frozen=True)
class Rules:
    """Formulare des Stands, den der Knoten gerade ausliefert."""

    hostname: str
    revision: str
    forms: tuple[Form, ...]

    def find(self, path: str) -> Form | None:
        return next((form for form in self.forms if form.path == path), None)


class Queue:
    def __init__(self, root: Path) -> None:
        self._sites, self._entries, self._key = root / "sites", root / "entries", root / "key"

    # --- Vom Agent verwaltet ----------------------------------------------------

    def prepare(self) -> None:
        self._entries.mkdir(parents=True, exist_ok=True)

    def publish(self, site: Site) -> None:
        rules = {"hostname": site.hostname, "revision": site.revision}
        data = json.dumps({**rules, "forms": [asdict(f) for f in site.forms]}).encode()
        target = self._sites / f"{site.uuid}.json"
        if not target.is_file() or target.read_bytes() != data:
            write(target, data, 0o644)

    def retain(self, sites: set[str]) -> None:
        for item in self._sites.glob("*.json"):
            if item.stem not in sites:
                item.unlink()

    def set_key(self, key: bytes) -> None:
        """Ohne Schlüssel nimmt der Formulardienst bei einem Ausfall nichts an."""
        if key != self.key():
            write(self._key, key, 0o644)

    # --- Vom Formulardienst gelesen ---------------------------------------------

    def key(self) -> bytes:
        try:
            key = self._key.read_bytes()
        except FileNotFoundError:
            return b""
        return key if len(key) == _KEY_LENGTH else b""

    def rules(self, site: uuid.UUID) -> Rules | None:
        try:
            raw = json.loads((self._sites / f"{site}.json").read_bytes())
        except FileNotFoundError:
            return None
        forms = tuple(parse_form(item) for item in raw["forms"])
        return Rules(raw["hostname"], raw["revision"], forms)

    # --- Einträge ---------------------------------------------------------------

    def add(self, site: uuid.UUID, ident: uuid.UUID, data: bytes) -> None:
        """Kehrt erst zurück, wenn der Eintrag einen Stromausfall übersteht."""
        if len(data) > MAX_ENTRY_BYTES:
            raise QueueError("Die Eingabe ist zu groß für die Warteschlange.")
        with _adding:
            self._check_room(site, len(data))
            name = f"{time.time_ns():020d}-{site.hex}-{ident.hex}.json"
            write(self._entries / name, data, 0o600, durable=True)

    def _check_room(self, site: uuid.UUID, size: int) -> None:
        count = own = 0
        for entry in self.entries():
            count += 1
            own += site.hex in entry.name
            size += _size(entry)
        if count >= MAX_ENTRIES or own >= MAX_ENTRIES_PER_SITE or size > MAX_BYTES:
            raise QueueError("Die Warteschlange ist voll.")

    def entries(self) -> Iterator[Path]:
        """Älteste zuerst. Der Name beginnt mit dem Zeitpunkt der Annahme."""
        yield from sorted(self._entries.glob("[0-9]*.json"))


def _size(entry: Path) -> int:
    try:
        return entry.stat().st_size
    except FileNotFoundError:  # inzwischen zugestellt
        return 0


def age_seconds(entry: Path) -> float:
    return (time.time_ns() - int(entry.name.split("-")[0])) / 1e9
