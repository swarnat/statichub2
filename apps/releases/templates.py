"""Opt-in-Rendering im privaten Staging-Verzeichnis des Deployment-Workers."""

import hashlib
import subprocess  # nosec B404 - fester Renderer ohne Shell
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from django.conf import settings

from . import blobs, metadata, sources, storage
from .archive import ExtractResult, tree_hash
from .errors import InvalidArchiveError


def version() -> str:
    """Bindet Go-Binary samt Standardbibliothek und Python-Ausgabeschritt."""
    return hashlib.sha256(
        (
            blobs.checksum(BINARY)
            + blobs.checksum(Path(__file__))
            + blobs.checksum(Path(sources.__file__))
            + blobs.checksum(Path(metadata.__file__))
        ).encode()
    ).hexdigest()


MANIFEST = metadata.TEMPLATES[0]
BINARY = Path(sys.prefix) / "bin" / "statichub-render"
TIMEOUT = 5
_ERRORS = {
    10: "Netzwerksperre konnte nicht aktiviert werden.",
    11: "Manifest oder Seitendaten ungültig oder zu groß.",
    12: "Quelle oder Include fehlt, ist zyklisch oder überschreitet ein Limit.",
    13: "Datenfeld fehlt, HTML-Kontext ungültig oder Ausgabelimit erreicht.",
    14: "Syntax, Funktion oder Dateipfad ungültig.",
}


@dataclass(frozen=True)
class Artifact:
    path: Path
    result: ExtractResult
    version: str = ""
    input_hash: str = ""
    context_hashes: dict[str, str] = field(default_factory=dict)


def _run(staging: Path) -> None:
    try:
        # Fester absoluter Pfad, keine Argumente aus dem Upload, keine geerbten Secrets.
        result = subprocess.run(  # nosec B603  # noqa: S603 - festes Binary ohne Shell
            [BINARY],
            cwd=staging,
            env={"GOMAXPROCS": "2", "MALLOC_ARENA_MAX": "1"},
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise InvalidArchiveError("Template: Zeitlimit überschritten.") from exc
    except OSError as exc:
        raise InvalidArchiveError("Template: Renderer nicht verfügbar.") from exc
    if result.returncode:
        reason = _ERRORS.get(result.returncode, "Renderer abgebrochen.")
        raise InvalidArchiveError(f"Template: {reason}")


def render_output(staging: Path, values: dict[str, Any] | None = None) -> ExtractResult:
    root = staging / "content"
    if values is None:
        values = sources.preview(root)
    if values:
        path = root / "_data/statichub-values.json"
        if path.exists():
            raise InvalidArchiveError("Reservierter Datenpfad im Archiv.")
        path.write_bytes(sources.check_size(values))
    output = staging / "rendered"
    assets = staging / "content" / "public"
    if assets.is_dir():
        assets.rename(output)
    else:
        output.mkdir()
    _run(staging)
    files = blobs.manifest(output)
    reserved = {"_includes", "_data", "_pages", metadata.DIRECTORY, metadata.TEMPLATES[1]}
    if any(name.split("/", 1)[0] in reserved for name in files):
        raise InvalidArchiveError("Template: Geschützter Pfad in der Ausgabe.")
    total = sum(size for size, _ in files.values())
    if (
        len(files) > settings.UNPACKED_MAX_FILES
        or total > settings.UNPACKED_MAX_BYTES
        or any(size > settings.UNPACKED_MAX_FILE_BYTES for size, _ in files.values())
    ):
        raise InvalidArchiveError("Template: Artefakt überschreitet das Deployment-Limit.")
    return ExtractResult(tree_hash(files), len(files), total, files)


def _webroot(staging: Path, source: ExtractResult) -> ExtractResult:
    private = {name for name in source.files if metadata.private(name)}
    if not private:
        return source
    # Statische Seiten können die Ordnerwahl für den Editor mitliefern.
    if private != {".statichub/uploads.yaml"} or source.file_count == 1:
        raise InvalidArchiveError("Privater Ordner .statichub ohne StaticHub-Manifest.")
    (staging / "content" / metadata.DIRECTORY).rename(staging / metadata.DIRECTORY)
    files = {name: item for name, item in source.files.items() if name not in private}
    return ExtractResult(
        tree_hash(files), len(files), sum(size for size, _ in files.values()), files
    )


def install(
    domain_id: uuid.UUID,
    staging: Path,
    original: tuple[Path, str],
    source: ExtractResult,
    values: dict[str, Any] | None = None,
) -> Artifact:
    if not metadata.manifest(source.files):
        source = _webroot(staging, source)
        path = storage.install_artifact(domain_id, staging / "content", source.files)
        return Artifact(path, source)
    result = render_output(staging, values)
    storage.check_free_space()
    originals = blobs.directory(blobs.directory(storage.root() / "originals") / domain_id.hex)
    archive, digest = original
    archive.chmod(0o400)
    try:
        (originals / digest).hardlink_to(archive)
    except FileExistsError:
        if blobs.checksum(originals / digest) != digest:
            raise blobs.ArtifactIntegrityError("Originalarchiv beschädigt.") from None
    path = storage.install_artifact(domain_id, staging / "rendered", result.files)
    return Artifact(
        path,
        result,
        version(),
        source.content_hash,
        context(source, values or {}),
    )


def context(source: ExtractResult, values: dict[str, Any]) -> dict[str, str]:
    name = MANIFEST if MANIFEST in source.files else metadata.TEMPLATES[1]
    hashes = {key: source.files[key][1] for key in (name, "_data/site.json")}
    if values:
        hashes["Data"] = sources.digest(values)
    return hashes
