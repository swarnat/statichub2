"""Private Eingaben prüfen, ohne die historische Rendererfassung auszuführen."""

import os
import re
import stat

from . import storage
from .archive import extract_archive
from .errors import ReleaseError
from .models import Revision
from .services import save_upload
from .templates import MANIFEST

_SHA256 = re.compile("[0-9a-f]{64}")


def original_matches(revision: Revision) -> bool:
    if not (revision.renderer_version or revision.input_hash or revision.context_hashes):
        return True
    digest = revision.archive_sha256
    if not _SHA256.fullmatch(digest) or not _SHA256.fullmatch(revision.renderer_version):
        return False
    path = storage.root() / "originals" / revision.domain.uuid.hex / digest
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return False
        with storage.staging_dir() as staging:
            # Nur die größenbegrenzte, soeben gehashte Kopie entpacken.
            archive = staging / "original"
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
                actual, _ = save_upload(stream, archive)
            if actual != digest:
                return False
            content = staging / "content"
            content.mkdir()
            source = extract_archive(archive, content)
            return source.content_hash == revision.input_hash and revision.context_hashes == {
                name: source.files[name][1] for name in (MANIFEST, "_data/site.json")
            }
    except (OSError, ReleaseError, KeyError):
        return False
