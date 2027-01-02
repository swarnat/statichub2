"""Private Originalarchive: ablegen, begrenzt aufbewahren und Herkunft prüfen.

Hugo-Projekte sind samt Bildern und Cache groß. Von ihnen bleiben die letzten
`KEEP` je Domain sowie alle, die Live-Stand oder Entwurf brauchen. Ein Vermerk
unterscheidet entfernte von verlorenen Archiven.
"""

import uuid
from pathlib import Path

from django.db.models import Q

from apps.domains.models import Domain

from . import blobs, metadata, storage
from .models import Revision

KEEP = 5
# Stabiler Schlüssel in context_hashes, auch für Projekte mit .statichub/hugo.json.
HUGO_MANIFEST = metadata.HUGO[1]


def folder(domain_id: uuid.UUID) -> Path:
    return storage.root() / "originals" / domain_id.hex


def removed(domain_id: uuid.UUID, digest: str) -> bool:
    path = folder(domain_id) / digest
    return path.with_name(f"{digest}.entfernt").is_file() and not path.exists()


def keep(domain_id: uuid.UUID, archive: Path, digest: str) -> None:
    """Legt das Archiv ab. Ein vorhandenes muss denselben Inhalt haben."""
    blobs.directory(storage.root() / "originals")
    target = blobs.directory(folder(domain_id)) / digest
    archive.chmod(0o400)
    try:
        target.hardlink_to(archive)
    except FileExistsError:
        if blobs.checksum(target) != digest:
            raise blobs.ArtifactIntegrityError("Originalarchiv beschädigt.") from None
    (folder(domain_id) / f"{digest}.entfernt").unlink(missing_ok=True)


def prune(domain_id: int) -> None:
    """Entfernt alte Originale von Hugo-Projekten. Alle Veröffentlichungen bleiben erhalten."""
    domain = Domain.objects.get(pk=domain_id)
    rows = Revision.objects.filter(domain=domain).order_by("-number")
    hugo = rows.filter(context_hashes__has_key=HUGO_MANIFEST)
    digests = list(dict.fromkeys(hugo.values_list("archive_sha256", flat=True)))
    used = set(digests[:KEEP])
    used.update(
        rows.filter(Q(pk=domain.live_revision_id) | Q(pk=domain.draft_revision_id)).values_list(
            "archive_sha256", flat=True
        )
    )
    used.update(
        rows.exclude(context_hashes__has_key=HUGO_MANIFEST).values_list("archive_sha256", flat=True)
    )
    for digest in digests:
        path = folder(domain.uuid) / digest
        if digest not in used and path.is_file():
            path.with_name(f"{digest}.entfernt").touch()
            path.unlink()
