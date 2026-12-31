"""Sollzustand zwischen Master und Knoten. Läuft auf dem Knoten ohne Datenbank.

Der Knoten prüft jeden Wert, bevor er in Pfade oder in die Caddyfile gelangt.
"""

import hashlib
import json
import re
import uuid
from dataclasses import asdict, dataclass

from django.core.exceptions import ValidationError

from apps.domains.hostnames import normalize_hostname

VERSION = 1
NODE_HEADER = "X-StaticHub-Node"
# Revision, die der Knoten gerade ausliefert. Funktionen nutzen deren Konfiguration.
REVISION_HEADER = "X-StaticHub-Revision"
_HASH = re.compile(r"[0-9a-f]{64}")


class ProtocolError(Exception):
    """Der Master hat eine unerwartete Antwort geliefert."""


@dataclass(frozen=True)
class Site:
    uuid: str
    hostname: str
    # Leer: noch nichts veröffentlicht.
    revision: str = ""
    artifact: str = ""
    # SHA-256 der PEM-Datei. Leer: der Master hat noch kein Zertifikat.
    certificate: str = ""


def encode(sites: list[Site]) -> bytes:
    data = {"version": VERSION, "sites": [asdict(site) for site in sites]}
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_hash(value: object) -> bool:
    return isinstance(value, str) and _HASH.fullmatch(value) is not None


def _is_uuid(value: str) -> bool:
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _is_hostname(value: str) -> bool:
    try:
        return normalize_hostname(value) == value
    except ValidationError:
        return False


def _site(raw: object) -> Site:
    if not isinstance(raw, dict) or not all(isinstance(v, str) for v in raw.values()):
        raise ProtocolError("Ungültiger Eintrag im Sollzustand.")
    try:
        site = Site(**raw)
    except TypeError as exc:
        raise ProtocolError("Unbekannte Felder im Sollzustand.") from exc
    published = bool(site.revision)
    if (
        not _is_uuid(site.uuid)
        or not _is_hostname(site.hostname)
        or published != bool(site.artifact)
        or (published and not (_is_uuid(site.revision) and is_hash(site.artifact)))
        or (site.certificate and not is_hash(site.certificate))
    ):
        raise ProtocolError("Ungültige Werte im Sollzustand.")
    return site


def decode(data: bytes) -> list[Site]:
    try:
        raw = json.loads(data)
    except ValueError as exc:
        raise ProtocolError("Der Sollzustand ist kein gültiges JSON.") from exc
    if not isinstance(raw, dict) or raw.get("version") != VERSION:
        raise ProtocolError("Master und Knoten verwenden verschiedene Versionen.")
    if not isinstance(raw.get("sites"), list):
        raise ProtocolError("Der Sollzustand enthält keine Websites.")
    sites = [_site(item) for item in raw["sites"]]
    if len({s.uuid for s in sites}) != len(sites) or len({s.hostname for s in sites}) != len(sites):
        raise ProtocolError("Doppelte Website im Sollzustand.")
    return sites
