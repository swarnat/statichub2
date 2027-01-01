"""Private Eingaben prüfen, ohne die historische Rendererfassung auszuführen."""

import logging
import os
import re
import stat
import uuid

from config.errorlog import log_failure

from . import hugo, originals, storage, templates
from .archive import ExtractResult, extract_archive
from .errors import ReleaseError
from .models import Revision
from .services import save_upload

logger = logging.getLogger(__name__)

_SHA256 = re.compile("[0-9a-f]{64}")


class Provenance:
    """Prüft mehrere Revisionen und entpackt dabei jedes Originalarchiv nur einmal.

    Geplante Datenabrufe und der tägliche Hugo-Bau erzeugen viele Revisionen aus
    demselben Archiv.
    """

    def __init__(self) -> None:
        self._seen: dict[tuple[uuid.UUID, str], ExtractResult | None] = {}

    def _original(self, domain_id: uuid.UUID, digest: str) -> ExtractResult | None:
        key = (domain_id, digest)
        if key not in self._seen:
            self._seen[key] = _read(domain_id, digest)
        return self._seen[key]

    def matches(self, revision: Revision) -> bool:
        if not (revision.renderer_version or revision.input_hash or revision.context_hashes):
            return True
        digest = revision.archive_sha256
        if not _SHA256.fullmatch(digest) or not _SHA256.fullmatch(revision.renderer_version):
            return False
        is_hugo = hugo.built(revision)
        if is_hugo and originals.removed(revision.domain.uuid, digest):
            return True
        source = self._original(revision.domain.uuid, digest)
        if source is None or source.content_hash != revision.input_hash:
            return False
        context = hugo.context if is_hugo else templates.context
        try:
            return bool(revision.context_hashes == context(source, revision.source_data))
        except KeyError as exc:
            log_failure(logger, exc, "Herkunftsprüfung fehlgeschlagen")
            return False


def _read(domain_id: uuid.UUID, digest: str) -> ExtractResult | None:
    """Kennzahlen des Archivs oder `None`, wenn es fehlt oder beschädigt ist."""
    path = originals.folder(domain_id) / digest
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        with storage.staging_dir() as staging:
            # Nur die größenbegrenzte, soeben gehashte Kopie entpacken.
            archive = staging / "original"
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
                actual, _ = save_upload(stream, archive)
            if actual != digest:
                return None
            content = staging / "content"
            content.mkdir()
            return extract_archive(archive, content)
    except (OSError, ReleaseError) as exc:
        log_failure(logger, exc, "Herkunftsprüfung fehlgeschlagen")
        return None


def original_matches(revision: Revision) -> bool:
    return Provenance().matches(revision)
