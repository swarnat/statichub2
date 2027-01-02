"""Immutable Hardlinks ausschließlich innerhalb eines Domain-Speichers."""

import errno
import hashlib
import os
import stat
import uuid
from collections.abc import Callable
from pathlib import Path

from .errors import ReleaseError


class ArtifactIntegrityError(ReleaseError):
    code = "artifact_integrity"
    status = 500


def directory(path: Path) -> Path:
    path.mkdir(exist_ok=True)
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise ArtifactIntegrityError("Unsicherer Speicherpfad.")
    return path


def checksum(path: Path) -> str:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ArtifactIntegrityError("Unerwarteter Dateityp im Release.")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Checksums:
    """Merkt sich Prüfsummen je Inode. Gleiche Dateien vieler Revisionen sind Hardlinks."""

    def __init__(self) -> None:
        self._known: dict[tuple[int, int, int, int], str] = {}

    def __call__(self, path: Path) -> str:
        info = path.lstat()
        key = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
        if key not in self._known:
            self._known[key] = checksum(path)
        return self._known[key]


def manifest(
    folder: Path, digest: Callable[[Path], str] | None = None
) -> dict[str, tuple[int, str]]:
    if not stat.S_ISDIR(folder.lstat().st_mode):
        raise ArtifactIntegrityError("Ungültiges Artefakt.")
    result = {}
    for path in folder.rglob("*"):
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode):
            result[path.relative_to(folder).as_posix()] = (info.st_size, (digest or checksum)(path))
    return result


def intern(pool: Path, source: Path, digest: str) -> None:
    """Atomare Erstanlage. Vor jeder Wiederverwendung den konkreten Hardlink prüfen."""
    blob = directory(pool / digest[:2]) / digest
    source.chmod(0o444)
    try:
        os.link(source, blob, follow_symlinks=False)
    except FileExistsError:
        _reuse(source, blob, digest)


def _reuse(source: Path, blob: Path, digest: str) -> None:
    tmp = source.parent / f".link-{uuid.uuid4().hex}"
    try:
        os.link(blob, tmp, follow_symlinks=False)
    except OSError as exc:
        if exc.errno == errno.EMLINK:
            return
        raise
    try:
        info = tmp.lstat()
        if info.st_mode & 0o222 or info.st_size != source.stat().st_size or checksum(tmp) != digest:
            raise ArtifactIntegrityError("Gespeicherte Datei beschädigt oder beschreibbar.")
        tmp.replace(source)
    finally:
        tmp.unlink(missing_ok=True)
