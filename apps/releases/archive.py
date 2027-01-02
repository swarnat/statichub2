"""Sichere Validierung und Extraktion von Upload-Archiven (zip, tar.gz).

Es werden ausschließlich reguläre Dateien und Verzeichnisse innerhalb des
Zielverzeichnisses angelegt. Grenzen gelten für die tatsächlich geschriebenen
Bytes, nicht für Angaben im Archiv.
"""

import gzip
import hashlib
import os
import re
import stat
import tarfile
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO

from django.conf import settings

from .errors import InvalidArchiveError
from .tarstream import TarReader

_CHUNK = 1024 * 1024
_MAX_PATH_LENGTH = 1024
_MAX_DEPTH = 32
_ENTRIES_PER_FILE = 4
_EXTRA_ENTRIES = 100
_DRIVE = re.compile(r"^[A-Za-z]:")
_ZIP_MAGIC = (b"PK\x03\x04", b"PK\x05\x06")
_GZIP_MAGIC = b"\x1f\x8b"
_FILE_MODE = 0o644
_DIR_MODE = 0o755


@dataclass(frozen=True)
class ExtractResult:
    """Ergebnis einer erfolgreichen Extraktion."""

    content_hash: str
    file_count: int
    total_bytes: int
    files: dict[str, tuple[int, str]]


def detect_type(path: Path) -> str:
    """Erkennt den Archivtyp an den ersten Bytes, nicht am Dateinamen."""
    with path.open("rb") as handle:
        head = handle.read(4)
    if head.startswith(_ZIP_MAGIC):
        return "zip"
    if head.startswith(_GZIP_MAGIC):
        return "tar.gz"
    raise InvalidArchiveError("Unbekanntes Archivformat. Erlaubt sind zip und tar.gz.")


def safe_relative_path(name: str) -> PurePosixPath:
    """Prüft einen Archivpfad und liefert ihn normalisiert und relativ."""
    if not name or "\x00" in name or "\\" in name:
        raise InvalidArchiveError(f"Ungültiger Dateipfad im Archiv: {name!r}")
    if name.startswith("/") or _DRIVE.match(name):
        raise InvalidArchiveError(f"Absoluter Pfad im Archiv: {name!r}")
    parts = [part for part in name.split("/") if part not in ("", ".")]
    if not parts or ".." in parts:
        raise InvalidArchiveError(f"Ungültiger Dateipfad im Archiv: {name!r}")
    if len(name) > _MAX_PATH_LENGTH or len(parts) > _MAX_DEPTH:
        raise InvalidArchiveError(f"Dateipfad zu lang oder zu tief: {name[:80]!r}")
    return PurePosixPath(*parts)


def _make_dirs(target: Path, directory: Path) -> int:
    """Legt `directory` unterhalb von `target` an, jede Ebene mit festem Modus.

    Liefert die Zahl der neuen Ordner.
    `mkdir(parents=True, mode=...)` setzt den Modus nur auf die letzte Ebene.
    """
    current, created = target, 0
    for part in directory.relative_to(target).parts:
        current = current / part
        if not current.exists():
            current.mkdir(mode=_DIR_MODE)
            created += 1
    return created


@dataclass(frozen=True)
class Limits:
    """Grenzen für die tatsächlich geschriebenen Daten."""

    files: int
    file_bytes: int
    total_bytes: int


def configured_limits() -> Limits:
    return Limits(
        settings.UNPACKED_MAX_FILES, settings.UNPACKED_MAX_FILE_BYTES, settings.UNPACKED_MAX_BYTES
    )


class _Extractor:
    """Gemeinsame Zähl- und Schreiblogik für alle Archivtypen."""

    def __init__(self, target: Path, limits: Limits) -> None:
        self.target = target
        self.limits = limits
        self.files: dict[str, tuple[int, str]] = {}
        self.total = 0
        self.entries = 0

    def _count(self, entries: int) -> None:
        """Auch Ordner belegen Platz und Inodes, gezählt als Eintrag und als neuer Ordner."""
        self.entries += entries
        if self.entries > _ENTRIES_PER_FILE * self.limits.files + _EXTRA_ENTRIES:
            raise InvalidArchiveError("Zu viele Ordner im Archiv.")

    def add_directory(self, name: str) -> None:
        rel = safe_relative_path(name)
        self._count(1 + _make_dirs(self.target, self.target / rel))

    def add_file(self, name: str, source: IO[bytes]) -> None:
        rel = safe_relative_path(name)
        key = rel.as_posix()
        if key in self.files:
            raise InvalidArchiveError(f"Doppelter Eintrag im Archiv: {key}")
        if len(self.files) >= self.limits.files:
            raise InvalidArchiveError("Zu viele Dateien im Archiv.")
        destination = self.target / rel
        self._count(1 + _make_dirs(self.target, destination.parent))
        digest = hashlib.sha256()
        size = 0
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        try:
            fd = os.open(destination, flags, _FILE_MODE)
        except OSError as exc:
            raise InvalidArchiveError(f"Pfadkonflikt im Archiv: {key}") from exc
        with os.fdopen(fd, "wb") as out:
            while chunk := source.read(_CHUNK):
                size += len(chunk)
                self.total += len(chunk)
                if size > self.limits.file_bytes:
                    raise InvalidArchiveError(f"Datei zu groß: {key}")
                if self.total > self.limits.total_bytes:
                    raise InvalidArchiveError("Entpackte Gesamtgröße überschreitet das Limit.")
                digest.update(chunk)
                out.write(chunk)
        self.files[key] = (size, digest.hexdigest())

    def result(self) -> ExtractResult:
        if not self.files:
            raise InvalidArchiveError("Das Archiv enthält keine Dateien.")
        return ExtractResult(tree_hash(self.files), len(self.files), self.total, self.files)


def tree_hash(files: dict[str, tuple[int, str]]) -> str:
    outer = hashlib.sha256()
    for key in sorted(files):
        size, file_hash = files[key]
        outer.update(f"{key}\x00{size}\x00{file_hash}\n".encode())
    return outer.hexdigest()


def _extract_zip(archive: Path, ex: _Extractor) -> None:
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            if info.flag_bits & 0x1:
                raise InvalidArchiveError("Verschlüsselte Archive sind nicht erlaubt.")
            # Manche Werkzeuge schreiben keine Typbits, dann gilt der Eintrag als Datei.
            kind = stat.S_IFMT(info.external_attr >> 16)
            if kind and kind not in (stat.S_IFREG, stat.S_IFDIR):
                raise InvalidArchiveError(f"Nicht erlaubter Eintragstyp: {info.filename!r}")
            if info.is_dir():
                ex.add_directory(info.filename)
            else:
                with zf.open(info) as source:
                    ex.add_file(info.filename, source)


def _extract_tar(reader: TarReader, ex: _Extractor) -> None:
    for member in reader:
        if member.isdir():
            ex.add_directory(member.name)
        elif member.isreg():
            source = reader.tar.extractfile(member)
            if source is None:  # pragma: no cover - reguläre Dateien liefern immer ein Objekt
                raise InvalidArchiveError(f"Nicht lesbarer Eintrag: {member.name!r}")
            with source:
                ex.add_file(member.name, source)
        else:
            raise InvalidArchiveError(f"Nicht erlaubter Eintragstyp: {member.name!r}")


def extract_stream(stream: IO[bytes], target: Path, limits: Limits) -> ExtractResult:
    """Entpackt einen unkomprimierten tar-Strom mit denselben Prüfungen wie einen Upload."""
    ex = _Extractor(target, limits)
    try:
        _extract_tar(TarReader(stream, seekable=False), ex)
    except (tarfile.TarError, EOFError, UnicodeError) as exc:
        raise InvalidArchiveError("Der Datenstrom ist beschädigt oder unvollständig.") from exc
    return ex.result()


def _everything(_path: Path) -> bool:
    return True


def pack_stream(
    stream: IO[bytes],
    folders: dict[str, Path],
    include: Callable[[Path], bool] = _everything,
) -> None:
    """Schreibt Ordner als tar-Strom, je Ordner unter seinem Präfix.

    `include` erhält den relativen Pfad und wählt die Dateien aus.
    """
    with tarfile.open(fileobj=stream, mode="w|") as tf:
        for prefix, root in folders.items():
            for path in sorted(root.rglob("*")):
                relative = path.relative_to(root)
                if not include(relative):
                    continue
                if path.is_symlink():
                    raise InvalidArchiveError(f"Nicht erlaubter Eintragstyp: {str(relative)!r}")
                if path.is_file():
                    info = tarfile.TarInfo(prefix + relative.as_posix())
                    info.size = path.stat().st_size
                    with path.open("rb") as source:
                        tf.addfile(info, source)


def extract_archive(archive: Path, target: Path) -> ExtractResult:
    """Entpackt `archive` nach `target` (muss leer sein) und liefert Kennzahlen."""
    kind = detect_type(archive)
    ex = _Extractor(target, configured_limits())
    try:
        if kind == "zip":
            _extract_zip(archive, ex)
        else:
            with gzip.open(archive) as raw:
                _extract_tar(TarReader(raw, seekable=True), ex)
    except (
        zipfile.BadZipFile,
        tarfile.TarError,
        gzip.BadGzipFile,
        zlib.error,
        EOFError,
        UnicodeError,
    ) as exc:
        raise InvalidArchiveError("Das Archiv ist beschädigt oder unvollständig.") from exc
    return ex.result()
