"""Sollzustand zwischen Master und Knoten. Läuft auf dem Knoten ohne Datenbank.

Der Knoten prüft jeden Wert, bevor er in Pfade oder in die Caddyfile gelangt.
"""

import hashlib
import json
import re
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, get_origin, get_type_hints

from django.core.exceptions import ValidationError

from apps.domains.access import is_password_hash, is_username
from apps.domains.hostnames import normalize_hostname

# 2: Prüfregeln der Formulare, 3: Statistik, 4: Passwortschutz
VERSION = 4
NODE_HEADER = "X-StaticHub-Node"
# Revision, die der Knoten gerade ausliefert. Funktionen nutzen deren Konfiguration.
REVISION_HEADER = "X-StaticHub-Revision"
# Adresse des Besuchers, vom Caddy des Knotens gesetzt.
CLIENT_HEADER = "X-StaticHub-Client"
# Setzt Django auf jede Antwort. Fehlt der Header, hat der Master den Aufruf nicht bearbeitet.
ANSWER_HEADER = "X-StaticHub-Answer"
# Obergrenze, die das Portal für Endpunkte zulässt.
MAX_BODY_BYTES = 1_048_576
_HASH = re.compile(r"[0-9a-f]{64}")
_INVALID = "Ungültige Werte im Sollzustand."


class ProtocolError(Exception):
    """Der Master hat eine unerwartete Antwort geliefert."""


@dataclass(frozen=True)
class FormField:
    name: str
    kind: str
    required: bool
    max_length: int


@dataclass(frozen=True)
class Form:
    """Prüfregeln eines Formulars, das der Knoten bei einem Ausfall des Masters annimmt."""

    path: str
    fields: tuple[FormField, ...]
    same_origin: bool
    rate_limit_per_minute: int
    max_body_bytes: int
    redirect_to: str = ""


@dataclass(frozen=True)
class Site:
    uuid: str
    hostname: str
    # Leer: noch nichts veröffentlicht.
    revision: str = ""
    artifact: str = ""
    # SHA-256 der PEM-Datei. Leer: der Master hat noch kein Zertifikat.
    certificate: str = ""
    forms: tuple[Form, ...] = ()
    statistics: bool = False
    # Beide leer: Die Website ist ohne Anmeldung erreichbar.
    username: str = ""
    password_hash: str = field(default="", repr=False)


def encode(sites: list[Site]) -> bytes:
    data = {"version": VERSION, "sites": [asdict(site) for site in sites]}
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_hash(value: object) -> bool:
    return isinstance(value, str) and _HASH.fullmatch(value) is not None


def is_uuid(value: str) -> bool:
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _is_hostname(value: str) -> bool:
    try:
        return normalize_hostname(value) == value
    except ValidationError:
        return False


def _typed[T](cls: type[T], raw: object) -> T:
    """Baut einen Eintrag. Unbekannte Felder und falsche Typen werden abgelehnt."""
    if not isinstance(raw, dict):
        raise ProtocolError("Ungültiger Eintrag im Sollzustand.")
    try:
        item = cls(**raw)
    except TypeError as exc:
        raise ProtocolError("Unbekannte Felder im Sollzustand.") from exc
    expected = get_type_hints(cls)
    for name, value in vars(item).items():
        if type(value) is not (get_origin(expected[name]) or expected[name]):
            raise ProtocolError(_INVALID)
    return item


def _items(raw: object, key: str) -> tuple[Any, ...]:
    values = raw.get(key, []) if isinstance(raw, dict) else None
    if not isinstance(values, list):
        raise ProtocolError("Ungültiger Eintrag im Sollzustand.")
    return tuple(values)


def parse_form(raw: Any) -> Form:
    fields = tuple(_typed(FormField, item) for item in _items(raw, "fields"))
    form = _typed(Form, {**raw, "fields": fields})
    if not form.path.startswith("/api/") or form.max_body_bytes > MAX_BODY_BYTES:
        raise ProtocolError(_INVALID)
    return form


def _site(raw: Any) -> Site:
    forms = tuple(parse_form(item) for item in _items(raw, "forms"))
    site = _typed(Site, {**raw, "forms": forms})
    published = bool(site.revision)
    if (
        not is_uuid(site.uuid)
        or not _is_hostname(site.hostname)
        or published != bool(site.artifact)
        or (published and not (is_uuid(site.revision) and is_hash(site.artifact)))
        or (site.certificate and not is_hash(site.certificate))
        or bool(site.username) != bool(site.password_hash)
        or (site.username and not is_username(site.username))
        or (site.password_hash and not is_password_hash(site.password_hash))
    ):
        raise ProtocolError(_INVALID)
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
