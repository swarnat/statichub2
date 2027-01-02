"""Dateisystem-Layout des Release-Speichers.

Alle Ordner werden über UUIDs benannt, nie über den Hostnamen. Dadurch lässt
sich ein Hostname später ändern, ohne Dateien zu verschieben.

    artifacts/<domain-uuid>-<inhalts-hash>/                 entpackter Webroot (dedupliziert)
    domains/<domain-uuid>/revisions/<rev-uuid> Verweis auf artifacts/<domain-uuid>-<hash>
    domains/<domain-uuid>/live                 Verweis auf revisions/<rev-uuid>,
                                               maßgeblicher Live-Stand
    .staging/<uuid>/                           privater Bereich für laufende Uploads
"""

import contextlib
import logging
import os
import re
import shutil
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

from django.conf import settings

from config.errorlog import log_failure

from . import blobs
from .archive import tree_hash
from .errors import InsufficientStorageError

logger = logging.getLogger(__name__)
_HASH = re.compile(r"^[0-9a-f]{64}$")
_STAGING = ".staging"
_STAGING_MAX_AGE = 24 * 3600


def root() -> Path:
    return Path(settings.RELEASE_ROOT)


def ensure_layout() -> None:
    for name in ("artifacts", "domains", _STAGING):
        (root() / name).mkdir(parents=True, exist_ok=True)


def domain_dir(domain_id: uuid.UUID) -> Path:
    """Ordner einer Domain, benannt nach ihrer UUID."""
    return root() / "domains" / str(domain_id)


def live_path(domain_id: uuid.UUID) -> Path:
    """Pfad des Live-Zeigers, also der Webroot für die Auslieferung."""
    return domain_dir(domain_id) / "live"


def revision_path(domain_id: uuid.UUID, revision_id: uuid.UUID) -> Path:
    return domain_dir(domain_id) / "revisions" / str(revision_id)


def check_free_space(incoming_bytes: int = 0) -> None:
    """Lehnt neue Deployments bei Platzmangel mit verständlicher Meldung ab."""
    ensure_layout()
    free = shutil.disk_usage(root()).free
    if free - incoming_bytes < settings.MIN_FREE_BYTES:
        raise InsufficientStorageError(
            "Auf dem Server ist nicht genug Speicherplatz frei. "
            "Das Deployment wurde abgelehnt, der bisherige Stand bleibt unverändert."
        )


@contextlib.contextmanager
def staging_dir() -> Iterator[Path]:
    """Privates Arbeitsverzeichnis, wird immer aufgeräumt."""
    ensure_layout()
    path = root() / _STAGING / uuid.uuid4().hex
    path.mkdir(mode=0o700)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def purge_staging() -> int:
    """Entfernt Arbeitsverzeichnisse abgebrochener Prozesse. Laufende sind nie so alt."""
    limit = time.time() - _STAGING_MAX_AGE
    count = 0
    for path in (root() / _STAGING).glob("*"):
        try:
            if path.is_symlink() or path.stat().st_mtime >= limit:
                continue
            shutil.rmtree(path)
        except OSError as exc:
            log_failure(logger, exc, "Arbeitsverzeichnis nicht entfernt")
            continue
        count += 1
    return count


def artifact_path(domain_id: uuid.UUID, content_hash: str) -> Path:
    if not _HASH.fullmatch(content_hash):
        raise ValueError("Ungültiger Hash.")
    return root() / "artifacts" / f"{domain_id.hex}-{content_hash}"


def install_artifact(
    domain_id: uuid.UUID, extracted: Path, files: dict[str, tuple[int, str]]
) -> Path:
    target = artifact_path(domain_id, tree_hash(files))
    blobs.directory(target.parent)
    pool = blobs.directory(blobs.directory(root() / "blobs") / domain_id.hex)
    if not target.exists():
        for key, (_, digest) in files.items():
            blobs.intern(pool, extracted / key, digest)
        try:
            extracted.rename(target)
        except OSError:
            if not target.exists():
                raise
        else:
            return target
    if blobs.manifest(target) != files:
        raise blobs.ArtifactIntegrityError("Vorhandenes Artefakt ist beschädigt.")
    return target


def upgrade_artifact(domain_id: uuid.UUID, content_hash: str) -> None:
    target = artifact_path(domain_id, content_hash)
    if target.is_symlink():
        raise blobs.ArtifactIntegrityError("Unsicheres Artefaktziel.")
    if target.is_dir():
        return
    old = root() / "artifacts" / content_hash
    files = blobs.manifest(old)
    if tree_hash(files) != content_hash:
        raise blobs.ArtifactIntegrityError("Prüfsumme des Altbestands stimmt nicht.")
    with staging_dir() as staging:
        content = shutil.copytree(old, staging / "content", symlinks=True)
        if blobs.manifest(content) != files:
            raise blobs.ArtifactIntegrityError("Kopie des Altbestands ist unvollständig.")
        install_artifact(domain_id, content, files)


def link_revision(domain_id: uuid.UUID, revision_id: uuid.UUID, content_hash: str) -> None:
    """Legt den Revisionszeiger unterhalb der Domain an (idempotent)."""
    link = revision_path(domain_id, revision_id)
    link.parent.mkdir(parents=True, exist_ok=True)
    target = os.path.relpath(artifact_path(domain_id, content_hash), link.parent)
    if link.is_symlink() and str(link.readlink()) == target:
        return
    _atomic_symlink(target, link)


def _atomic_symlink(target: str, link: Path) -> None:
    tmp = link.parent / f".tmp-{uuid.uuid4().hex}"
    tmp.symlink_to(target)
    try:
        tmp.replace(link)
    except OSError:  # pragma: no cover
        tmp.unlink(missing_ok=True)
        raise


def set_live_pointer(domain_id: uuid.UUID, revision_id: uuid.UUID) -> None:
    """Schaltet den Live-Zeiger einer Domain atomar um."""
    ensure_layout()
    domain_dir(domain_id).mkdir(parents=True, exist_ok=True)
    _atomic_symlink(f"revisions/{revision_id}", live_path(domain_id))


def read_live_pointer(domain_id: uuid.UUID) -> uuid.UUID | None:
    """Liest die Revisions-UUID aus dem Live-Zeiger oder `None`."""
    link = live_path(domain_id)
    if not link.is_symlink():
        return None
    try:
        return uuid.UUID(link.readlink().name)
    except ValueError:
        return None
