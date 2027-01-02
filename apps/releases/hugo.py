"""Hugo-Projekte aus einem Upload bauen und nur die Ausgabe veröffentlichen.

Das Bauen übernimmt der netzlose Dienst `apps.releases.hugo_service`. Dieses Modul
bereitet die Eingaben vor und bindet Hugo-Version und feste Schritte an die Revision.
"""

import hashlib
import json
import shutil
import socket
import uuid
from datetime import datetime, time, timedelta
from pathlib import Path
from types import ModuleType
from typing import IO, Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

from apps.domains.models import Domain
from apps.editor.projects import HUGO_CONFIGS

from . import blobs, churchtools, hugo_service, metadata, originals, sources, storage
from .archive import (
    ExtractResult,
    Limits,
    configured_limits,
    extract_stream,
    pack_stream,
    safe_relative_path,
    tree_hash,
)
from .errors import InvalidArchiveError, ReleaseError
from .hugo_binary import VERSION
from .models import DataSchedule, DataSource, Revision
from .templates import Artifact

MANIFEST = originals.HUGO_MANIFEST
QUEUE = "hugo"
# Erhöhen, sobald eine Änderung an Auswahl oder Aufbereitung der Eingaben die Ausgabe ändern
# kann. Danach brauchen Hugo-Projekte einen neuen Upload, bevor Daten wieder automatisch
# erscheinen. `tests/releases/test_hugo.py` erinnert bei jeder Änderung daran.
STEPS = 1
WAIT = 900
MAX_REPLY = 65_536
ZONE = ZoneInfo("Europe/Berlin")
# Kurz nach Mitternacht: Abgelaufene Beiträge und vergangene Termine verschwinden nur so.
NIGHT = time(0, 10)
SERVICE = "docker compose logs hugo"
DISABLED = (
    "Hugo-Projekte baut diese Installation nicht. In der Standardvariante das Profil hugo "
    "in COMPOSE_PROFILES ergänzen oder die fertige Website hochladen."
)
UNAVAILABLE = "Hugo-Dienst nicht erreichbar oder ohne Antwort. Container hugo prüfen."
REASONS = {
    "timeout": (
        f"Hugo nach {hugo_service.BUILD_TIMEOUT} Sekunden abgebrochen. Den Ordner resources/ "
        "mit den berechneten Bildern mit hochladen oder dem Container hugo mehr CPU geben."
    ),
    "killed": f"Hugo vom System beendet, vermutlich zu wenig Speicher. Details: {SERVICE}",
    "limit": "Die Hugo-Ausgabe überschreitet 300 MiB oder 20.000 Dateien.",
    "empty": "Hugo hat keine HTML-Seite erzeugt. Inhalte und Layouts prüfen.",
    "output": "Die Hugo-Ausgabe enthält nicht erlaubte Dateien.",
}


def version() -> str:
    """Bindet Hugo-Version, feste Argumente und die Aufbereitung der Eingaben.

    Anders als bei Templates zählt nicht der Quelltext, sonst stoppte jedes StaticHub-Update
    die Abrufe bis zum nächsten Upload.
    """
    parts = [VERSION, hugo_service.ARGS, hugo_service.ENV, STEPS]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def built(revision: Revision) -> bool:
    return MANIFEST in revision.context_hashes


def require_enabled() -> None:
    if not settings.FEATURES.hugo:
        raise ReleaseError(DISABLED)


def included(path: Path) -> bool:
    """Alles außer versteckten Ordnern der Projektwurzel, Git-Daten und alter Ausgabe."""
    root = path.parts[0]
    return not root.startswith(".") and root != "public" and ".git" not in path.parts


def _source_path(value: object) -> str:
    if not isinstance(value, str) or not value.endswith(".json"):
        raise ValueError
    try:
        path = safe_relative_path(value)
    except InvalidArchiveError:
        raise ValueError from None
    if metadata.OFFLINE_DATA.fullmatch(value) and value.startswith(".statichub/sources/"):
        return value
    if str(path) != value or any(part.startswith(".") for part in path.parts):
        raise ValueError
    return value


def definitions(root: Path) -> dict[str, sources.Config]:
    """Quellen aus dem Manifest. Ohne `sources` wird nur gebaut."""
    try:
        with (root / metadata.locate(root, metadata.HUGO)).open("rb") as stream:
            spec = sources.decode(stream.read(sources.MAX_BYTES + 1))
        if spec.keys() - {"version", "sources"} or spec["version"] != 1:
            raise ValueError
        refs = spec.get("sources", {})
        if not isinstance(refs, dict) or len(refs) > sources.MAX_SOURCES:
            raise ValueError
        configs = {}
        for name, path in refs.items():
            if not sources.KEY.fullmatch(name):
                raise ValueError
            with (root / _source_path(path)).open("rb") as stream:
                config = sources.decode(stream.read(sources.MAX_BYTES + 1))
            _connector(config).validate(config)
            configs[name] = config
    except (*sources.INVALID, OSError):
        raise InvalidArchiveError("Hugo-Manifest oder Datenquelle ungültig.") from None
    _check_outputs(configs)
    return configs


def _connector(config: sources.Config) -> ModuleType:
    """Modul für den Typ der Quelle. `sources` lehnt unbekannte Typen ab."""
    return churchtools if config["type"] == churchtools.TYPE else sources


def _check_outputs(configs: dict[str, sources.Config]) -> None:
    names: list[str] = []
    for name, config in configs.items():
        own = churchtools.outputs(config) if config["type"] == churchtools.TYPE else [name]
        names.extend(item.lower() for item in own)
    for name in names:
        if names.count(name) > 1:
            raise InvalidArchiveError(f"data/{name}.json würde mehrfach geschrieben.")


def fetch(source: DataSource) -> Any:
    return _connector(source.config).fetch(source)


def _approved(domain: Domain, configs: dict[str, sources.Config]) -> dict[str, DataSource]:
    found = {}
    for name, config in configs.items():
        found[name], _ = DataSource.objects.get_or_create(
            domain=domain, name=name, digest=sources.digest(config), defaults={"config": config}
        )
    if any(not source.approved for source in found.values()):
        raise InvalidArchiveError("Datenquellen im Portal freigeben und Upload wiederholen.")
    return found


def _current(source: DataSource) -> Any:
    """Frische Daten. Bei einer pausierten Quelle die letzten gültigen."""
    if source.paused:
        if source.values is None:
            raise InvalidArchiveError("Pausierte Quelle ohne Daten.")
        return source.values
    try:
        values = fetch(source)
    except InvalidArchiveError as exc:
        if not source.active:
            sources.record(source, None, str(exc))
        raise
    # Entwürfe dürfen den zuletzt gültigen Live-Cache nicht ersetzen.
    if not source.active:
        sources.record(source, values)
    return values


def prepare(domain: Domain, root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Prüft das Manifest, verlangt Freigaben und ruft die Quellen ab."""
    require_enabled()
    if not any((root / name).is_file() for name in HUGO_CONFIGS):
        raise InvalidArchiveError("Die Hugo-Konfiguration fehlt im Stamm des Archivs.")
    configs = definitions(root)
    if configs and not settings.FEATURES.functions:
        raise InvalidArchiveError("Datenquellen sind in dieser Installation deaktiviert.")
    found = _approved(domain, configs)
    return (
        {name: source.pk for name, source in found.items()},
        {name: _current(source) for name, source in found.items()},
    )


def _data_files(values: dict[str, Any]) -> dict[str, Any]:
    """`http.v1` liefert eine Liste, `churchtools.v1` mehrere benannte Dateien."""
    result: dict[str, Any] = {}
    for name, rows in values.items():
        result.update(churchtools.files(rows) if isinstance(rows, dict) else {name: rows})
    return result


def write_images(domain_id: uuid.UUID, root: Path, values: dict[str, Any]) -> None:
    """Legt die Bilder der Daten unter `assets/` ab."""
    stored = churchtools.image_folder(domain_id.hex)
    # Eine Liste stammt aus `http.v1`. Deren Felder darf das Projekt frei belegen.
    own = [rows for rows in values.values() if isinstance(rows, dict)]
    for name in sorted(churchtools.referenced(own)):
        source, target = stored / Path(name).name, root / "assets" / name
        if not source.is_file():
            raise ReleaseError("Bilder zu diesen Daten fehlen. Datenquelle aktualisieren.")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        except OSError as exc:
            raise InvalidArchiveError(f"assets/{name} lässt sich nicht schreiben.") from exc
        # Der Zeitpunkt der letzten Verwendung bestimmt das Aufräumen.
        source.touch()


def prune_images(domain_id: int) -> None:
    """Entfernt lange unbenutzte Bilder. Live-Stand, Entwurf und Quellen behalten ihre."""
    domain = Domain.objects.select_related("live_revision", "draft_revision").get(pk=domain_id)
    revisions = (domain.live_revision, domain.draft_revision)
    used = churchtools.referenced(
        [revision.source_data for revision in revisions if revision]
        + list(domain.data_sources.values_list("values", flat=True))
    )
    limit = (timezone.now() - churchtools.KEEP_IMAGES).timestamp()
    for path in churchtools.image_folder(domain.uuid.hex).glob("*"):
        if f"{churchtools.FOLDER}/{path.name}" not in used and path.stat().st_mtime < limit:
            path.unlink()


def write_data(root: Path, values: dict[str, Any]) -> None:
    """Legt die Daten jeder Quelle dort ab, wo das Projekt seine Beispieldaten hat."""
    for name, rows in _data_files(values).items():
        path = root / "data" / f"{name}.json"
        try:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(sources.check_size(rows))
        except OSError as exc:
            raise InvalidArchiveError(f"data/{name}.json lässt sich nicht schreiben.") from exc


def _cache_file(domain_id: uuid.UUID) -> Path:
    return storage.root() / "hugo-cache" / f"{domain_id.hex}.tar"


def restore_cache(domain_id: uuid.UUID, staging: Path) -> None:
    """Ergänzt Bilder, die Hugo seit dem Upload berechnet hat. Der Upload hat Vorrang."""
    stored = _cache_file(domain_id)
    if not stored.is_file():
        return
    target = staging / "stored-cache"
    target.mkdir()
    with stored.open("rb") as stream:
        files = extract_stream(stream, target, hugo_service.LIMITS).files
    for name in files:
        path = staging / "content" / hugo_service.CACHE / name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            (target / name).rename(path)


def save_cache(domain_id: uuid.UUID, folder: Path) -> None:
    """Merkt sich den Cache. Er ändert nur die Bauzeit, nie die Ausgabe."""
    path = _cache_file(domain_id)
    path.parent.mkdir(exist_ok=True)
    part = path.with_suffix(".new")
    with part.open("wb") as stream:
        pack_stream(stream, {"": folder})
    part.replace(path)


def _check_input(source: Path) -> None:
    """Vor der Übertragung prüfen, damit die Meldung verständlich bleibt."""
    sizes = [
        path.stat().st_size
        for path in source.rglob("*")
        if path.is_file() and included(path.relative_to(source))
    ]
    limits = hugo_service.LIMITS
    if (
        len(sizes) > limits.files
        or sum(sizes) > limits.total_bytes
        or max(sizes, default=0) > limits.file_bytes
    ):
        raise InvalidArchiveError(
            "Das Hugo-Projekt überschreitet 300 MiB, 20.000 Dateien oder 100 MiB je Datei."
        )


def _receive(stream: IO[bytes], target: Path) -> None:
    reply = json.loads(stream.readline(MAX_REPLY))
    if failure := reply.get("failure"):
        detail = str(reply.get("detail", ""))
        if failure == "invalid":
            raise InvalidArchiveError(f"Hugo lehnt das Projekt ab. {detail or SERVICE}")
        raise ReleaseError(REASONS.get(failure, f"Hugo-Build fehlgeschlagen. Details: {SERVICE}"))
    if reply["version"] != VERSION:
        raise ReleaseError("Hugo-Dienst und Worker passen nicht zusammen. Images angleichen.")
    each = hugo_service.LIMITS
    # Website und Bildcache kommen in einem Strom.
    extract_stream(stream, target, Limits(2 * each.files, each.file_bytes, 2 * each.total_bytes))


def run(source: Path, target: Path) -> None:
    """Baut `source` im Dienst. In `target` liegen danach `site/` und eventuell `cache/`."""
    target.mkdir()
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(WAIT)
            client.connect(settings.HUGO_BUILD_SOCKET)
            with client.makefile("wb") as out:
                pack_stream(out, {"": source}, included)
            client.shutdown(socket.SHUT_WR)
            with client.makefile("rb") as stream:
                _receive(stream, target)
    except (OSError, KeyError, ValueError, AttributeError) as exc:
        raise ReleaseError(UNAVAILABLE) from exc


def _result(site: Path) -> ExtractResult:
    files = blobs.manifest(site)
    if any(metadata.private(name) for name in files):
        raise InvalidArchiveError("Hugo: Geschützter Pfad in der Ausgabe.")
    total = sum(size for size, _ in files.values())
    limits = configured_limits()
    if (
        len(files) > limits.files
        or total > limits.total_bytes
        or any(size > limits.file_bytes for size, _ in files.values())
    ):
        raise InvalidArchiveError("Die Hugo-Ausgabe überschreitet das Deployment-Limit.")
    return ExtractResult(tree_hash(files), len(files), total, files)


def install(
    domain_id: uuid.UUID,
    staging: Path,
    original: tuple[Path, str],
    source: ExtractResult,
    values: dict[str, Any],
) -> Artifact:
    """Baut das entpackte Projekt und übernimmt die Ausgabe in den Release-Speicher."""
    content = staging / "content"
    write_data(content, values)
    write_images(domain_id, content, values)
    restore_cache(domain_id, staging)
    _check_input(content)
    built_dir = staging / "hugo"
    run(content, built_dir)
    result = _result(built_dir / "site")
    storage.check_free_space()
    originals.keep(domain_id, *original)
    if (built_dir / "cache").is_dir():
        save_cache(domain_id, built_dir / "cache")
    path = storage.install_artifact(domain_id, built_dir / "site", result.files)
    return Artifact(path, result, version(), source.content_hash, context(source, values))


def context(source: ExtractResult, values: dict[str, Any]) -> dict[str, str]:
    name = metadata.HUGO[0] if metadata.HUGO[0] in source.files else MANIFEST
    hashes = {MANIFEST: source.files[name][1]}
    if values:
        hashes["Data"] = sources.digest(values)
    return hashes


def next_night(now: datetime) -> datetime:
    """Nächster täglicher Bau, auch über die Zeitumstellung hinweg."""
    day = now.astimezone(ZONE).date() + timedelta(days=1)
    return datetime.combine(day, NIGHT, ZONE)


def activate(domain: Domain, revision: Revision) -> None:
    """Plant den täglichen Bau, solange ein Hugo-Projekt live ist."""
    if built(revision):
        DataSchedule.objects.update_or_create(
            domain=domain,
            defaults={
                "rebuild_at": next_night(timezone.now()),
                "rebuild_error": "",
                # Ein noch laufender Bau gehört zum bisherigen Stand.
                "generation": uuid.uuid4(),
                "lease_until": None,
            },
        )
    else:
        DataSchedule.objects.filter(domain=domain).update(rebuild_at=None, rebuild_error="")
