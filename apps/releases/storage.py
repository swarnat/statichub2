"""Dateisystem-Layout des Release-Speichers.

Alle Ordner werden über UUIDs benannt, nie über den Hostnamen. Dadurch lässt
sich ein Hostname später ändern, ohne Dateien zu verschieben.

    artifacts/<inhalts-hash>/                 entpackter Webroot (dedupliziert)
    domains/<domain-uuid>/revisions/<rev-uuid> Verweis auf artifacts/<hash>
    domains/<domain-uuid>/live                 Verweis auf revisions/<rev-uuid>,
                                               maßgeblicher Live-Stand
    .staging/<uuid>/                           privater Bereich für laufende Uploads
"""

import contextlib
import os
import re
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

from django.conf import settings

from .errors import InsufficientStorageError

_HASH = re.compile(r"^[0-9a-f]{64}$")


def root() -> Path:
    return Path(settings.RELEASE_ROOT)


def ensure_layout() -> None:
    for name in ("artifacts", "domains", ".staging"):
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
    path = root() / ".staging" / uuid.uuid4().hex
    path.mkdir(mode=0o700)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def artifact_path(content_hash: str) -> Path:
    if not _HASH.match(content_hash):
        raise ValueError("Ungültiger Hash.")
    return root() / "artifacts" / content_hash


def install_artifact(extracted: Path, content_hash: str) -> Path:
    """Überführt einen validierten Stand atomar in den Release-Speicher.

    Existiert der Hash bereits, wird dedupliziert und `extracted` verworfen.
    """
    target = artifact_path(content_hash)
    if target.exists():
        return target
    try:
        extracted.rename(target)
    except OSError:
        if not target.exists():  # pragma: no cover - nur bei Dateisystemfehlern
            raise
    return target


def link_revision(domain_id: uuid.UUID, revision_id: uuid.UUID, content_hash: str) -> None:
    """Legt den Revisionszeiger unterhalb der Domain an (idempotent)."""
    link = revision_path(domain_id, revision_id)
    link.parent.mkdir(parents=True, exist_ok=True)
    target = os.path.relpath(artifact_path(content_hash), link.parent)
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
