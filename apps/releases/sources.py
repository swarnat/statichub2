"""Private, explicitly approved JSON inputs for manifest v2."""

import hashlib
import json
import re
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from django.conf import settings
from django.utils import timezone

from apps.domains.models import Domain
from apps.functions import ssrf
from apps.functions.errors import FunctionError
from apps.functions.models import Environment
from apps.functions.secrets import read_secret
from apps.functions.services import SECRET_NAME

from . import metadata
from .errors import InvalidArchiveError
from .models import DataSchedule, DataSource, Revision

MAX_BYTES = 1_048_576
MIN_INTERVAL, MAX_INTERVAL = 5, 43200
MAX_CONFIG = 16384
VERSION = 2
HTTP_OK = 200
MAX_SOURCES = 16
KEY = re.compile(r"[A-Za-z_]\w{0,63}", re.ASCII)
OPTIONS = {"type", "url", "params", "select", "fields", "preview_file", "interval", "token_secret"}
Config = dict[str, Any]
Rows = list[Config]


def encode(values: object) -> bytes:
    return json.dumps(
        values, sort_keys=True, allow_nan=False, ensure_ascii=False, separators=(",", ":")
    ).encode()


def digest(values: object) -> str:
    return hashlib.sha256(encode(values)).hexdigest()


def unique(pairs: list[tuple[str, Any]]) -> Config:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def decode(raw: bytes) -> Any:
    if len(raw) > MAX_BYTES:
        raise ValueError
    return json.loads(raw.decode(), object_pairs_hook=unique)


def interval(value: str) -> timedelta:
    if not re.fullmatch(r"[1-9]\d{0,4}[mhd]", value, re.ASCII):
        raise ValueError
    minutes = int(value[:-1]) * {"m": 1, "h": 60, "d": 1440}[value[-1]]
    if not MIN_INTERVAL <= minutes <= MAX_INTERVAL:
        raise ValueError
    return timedelta(minutes=minutes)


def read_file(root: Path, folder: str, path: str) -> Any:
    if not re.fullmatch(rf"(?:_data|\.statichub)/{folder}/[A-Za-z0-9_-]+\.json", path):
        raise ValueError
    with (root / path).open("rb") as stream:
        return decode(stream.read(MAX_BYTES + 1))


def validate(config: Config) -> None:
    if config["type"] != "http.v1" or set(config) - OPTIONS:
        raise ValueError
    interval(config["interval"])
    fields = config["fields"]
    if not isinstance(fields, list) or not fields or not all(KEY.fullmatch(k) for k in fields):
        raise ValueError
    if config.get("select") and not all(KEY.fullmatch(k) for k in config["select"].split(".")):
        raise ValueError
    params = config.get("params", {})
    if not isinstance(params, dict) or not all(isinstance(v, str) for v in params.values()):
        raise ValueError
    if "token_secret" in config and not SECRET_NAME.fullmatch(config["token_secret"]):
        raise ValueError
    if not isinstance(config["url"], str) or not config["url"].startswith("https://"):
        raise ValueError
    if len(check_size(config)) > MAX_CONFIG:
        raise ValueError


def project(payload: Any, config: Config) -> Rows:
    if config.get("select"):
        for key in config["select"].split("."):
            payload = payload[key]
    if not isinstance(payload, list):
        raise TypeError
    rows = [{key: item[key] for key in config["fields"]} for item in payload]
    if any(isinstance(v, (list, dict)) for row in rows for v in row.values()):
        raise ValueError
    check_size(rows)
    return rows


def check_size(data: object) -> bytes:
    raw = encode(data)
    if len(raw) > MAX_BYTES or b"\\u0000" in raw:
        raise InvalidArchiveError("Datenquelle überschreitet das Limit oder enthält Nullzeichen.")
    return raw


INVALID = (
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    IndexError,
    RecursionError,
    OverflowError,
)


def definitions(root: Path) -> dict[str, Config]:
    try:
        with (root / metadata.locate(root, metadata.TEMPLATES)).open("rb") as stream:
            spec = decode(stream.read(MAX_BYTES + 1))
        if spec["version"] != VERSION:
            return {}
        refs = spec["sources"]
        if not isinstance(refs, dict) or not 1 <= len(refs) <= MAX_SOURCES:
            raise ValueError
        configs = {}
        for name, path in refs.items():
            if not KEY.fullmatch(name):
                raise ValueError
            config = read_file(root, "sources", path)
            validate(config)
            configs[name] = config
    except (*INVALID, OSError):
        raise InvalidArchiveError("Template-Manifest oder Datenquelle ungültig.") from None
    return configs


def preview(root: Path) -> Config:
    try:
        return {
            name: project(read_file(root, "preview", config["preview_file"]), config)
            for name, config in definitions(root).items()
        }
    except (*INVALID, OSError):
        raise InvalidArchiveError("Beispieldaten fehlen oder sind ungültig.") from None


def fetch(source: DataSource) -> Rows:
    config = source.config
    headers = {}
    try:
        if secret := config.get("token_secret"):
            token = read_secret(source.domain, Environment.PRODUCTION, secret)
            headers["Authorization"] = f"Bearer {token}"
        response = ssrf.fetch(
            config["url"], params=config.get("params"), headers=headers, max_bytes=MAX_BYTES
        )
        if response.status != HTTP_OK:
            raise InvalidArchiveError(f"Datenquelle antwortet mit HTTP {response.status}.")
        return project(decode(response.body), config)
    except FunctionError as exc:
        raise InvalidArchiveError(f"Datenabruf fehlgeschlagen ({exc.code}).") from None
    except (*INVALID, OSError):
        raise InvalidArchiveError("Ungültige Daten oder fehlende Ergebnisfelder.") from None


def record(source: DataSource, rows: Rows | None, error: str = "") -> None:
    now = timezone.now()
    source.history = [
        {"time": now.isoformat(timespec="seconds"), "message": error or "Erfolgreich"},
        *source.history[:19],
    ]
    if rows is None:
        source.failures += 1
        delay = timedelta(minutes=min(60, 2 ** min(source.failures, 6)))
    else:
        source.failures = 0
        source.success = now
        source.values = rows
        delay = interval(source.config["interval"])
    source.next_run = now + delay
    source.save(update_fields=["values", "history", "success", "next_run", "failures"])


def _approved_sources(domain: Domain, root: Path) -> dict[str, DataSource]:
    sources = {}
    configs = definitions(root)
    if configs and not settings.FEATURES.functions:
        raise InvalidArchiveError("Datenquellen sind in dieser Installation deaktiviert.")
    for name, config in configs.items():
        sources[name], _ = DataSource.objects.get_or_create(
            domain=domain, name=name, digest=digest(config), defaults={"config": config}
        )
    if any(not s.approved for s in sources.values()):
        raise InvalidArchiveError("Datenquellen im Portal freigeben und Upload wiederholen.")
    return sources


def prepare(domain: Domain, root: Path) -> tuple[Config, Config]:
    sources = _approved_sources(domain, root)
    values = {}
    for name, source in sources.items():
        if source.paused:
            if source.values is None:
                raise InvalidArchiveError("Pausierte Quelle ohne Daten.")
            values[name] = source.values
            continue
        try:
            rows = fetch(source)
        except InvalidArchiveError as exc:
            if not source.active:
                record(source, None, str(exc))
            raise
        # Entwürfe dürfen den zuletzt gültigen Live-Cache nicht ersetzen.
        if not source.active:
            record(source, rows)
        values[name] = rows
    return {name: s.pk for name, s in sources.items()}, values


def activate(domain: Domain, revision: Revision, *, rollback: bool) -> None:
    if (
        not rollback
        and revision.configured_from_id
        and revision.configured_from_id == domain.live_revision_id
    ):
        # Der Webroot bleibt identisch. Nur laufende Jobs entwerten, neuere Abrufe erhalten.
        DataSchedule.objects.filter(domain=domain).update(generation=uuid.uuid4(), lease_until=None)
        return
    domain.data_sources.filter(active=True).update(active=False)
    if not revision.source_ids:
        return
    schedule, _ = DataSchedule.objects.get_or_create(domain=domain)
    schedule.generation = uuid.uuid4()
    schedule.pending = False
    schedule.paused = schedule.paused or rollback
    schedule.lease_until = None
    schedule.save()
    for name, pk in revision.source_ids.items():
        domain.data_sources.filter(pk=pk, name=name).update(
            active=True, values=revision.source_data[name]
        )
