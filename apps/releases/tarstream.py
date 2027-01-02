"""Liest tar-Archive mit begrenztem Speicher.

`tarfile` liest lange Namen, PAX-Angaben und Sparse-Tabellen vollständig in den Speicher,
bevor ein Eintrag sichtbar wird. Ein kleines Archiv könnte so den Server auslasten.
"""

import tarfile
from collections.abc import Iterator
from typing import Protocol

# Kopfdaten je Eintrag. Erlaubte Pfade haben höchstens 1024 Zeichen.
_HEADER_BYTES = 1024 * 1024
_GLOBAL_HEADERS = 100


class Source(Protocol):
    """Was `tarfile` zum Lesen braucht."""

    def read(self, size: int = ..., /) -> bytes: ...

    def seek(self, offset: int, whence: int = ..., /) -> int: ...

    def tell(self) -> int: ...


class _Metered:
    """Begrenzt Lesezugriffe zwischen zwei Einträgen, aber nicht das Lesen von Dateiinhalten."""

    def __init__(self, raw: Source) -> None:
        self._raw = raw
        self.left: int | None = _HEADER_BYTES

    def read(self, size: int = -1) -> bytes:
        if self.left is not None:
            if not 0 <= size <= self.left:
                raise tarfile.ReadError("Zu große Kopfdaten im Archiv.")
            self.left -= size
        return self._raw.read(size)

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._raw.seek(offset, whence)

    def tell(self) -> int:
        return self._raw.tell()


class TarReader:
    """Einträge eines unkomprimierten tar-Stroms. `seekable=False` liest nur vorwärts."""

    def __init__(self, raw: Source, *, seekable: bool) -> None:
        self._source = _Metered(raw)
        # Schließt `raw` nicht, das bleibt beim Aufrufer.
        if seekable:
            self.tar = tarfile.TarFile(fileobj=self._source)  # type: ignore[arg-type]  # nur lesend
        else:
            self.tar = tarfile.open(fileobj=self._source, mode="r|")  # type: ignore[call-overload]  # noqa: SIM115  # siehe oben

    def __iter__(self) -> Iterator[tarfile.TarInfo]:
        while True:
            self._source.left = _HEADER_BYTES
            member = self.tar.next()
            if member is None:
                return
            if len(self.tar.pax_headers) > _GLOBAL_HEADERS:
                raise tarfile.ReadError("Zu viele globale Angaben im Archiv.")
            self._source.left = None
            yield member
            # Sonst behält `tarfile` jeden Eintrag samt Kopfdaten.
            self.tar.members.clear()  # type: ignore[attr-defined]  # fehlt in den Typangaben
