"""Datenquelle `churchtools.v1`: Termine, Beiträge und Bilder für Hugo-Projekte.

Alles, was diese Quelle liefert, ist danach öffentlich. Ohne ausdrückliche Angabe unter
`internal` erscheint deshalb nur, was ChurchTools selbst öffentlich zeigt. Gespeichert
werden nur die benötigten Felder, nie Rohantworten.
"""

import hashlib
import json
import logging
import re
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

from django.utils import timezone

from apps.functions import ssrf
from apps.functions.errors import FunctionError
from apps.functions.models import Environment, Secret
from apps.functions.secrets import read_secret
from apps.functions.services import SECRET_NAME
from config.errorlog import log_failure

from . import sources, storage
from .errors import InvalidArchiveError
from .markdown import clean, title
from .models import DataSource

logger = logging.getLogger(__name__)

TYPE = "churchtools.v1"
ZONE = ZoneInfo("Europe/Berlin")
FILE = re.compile(r"[a-z0-9-]{1,64}", re.ASCII)
IMAGE = re.compile(r"[0-9a-f]{32}\.(?:webp|jpg|png)", re.ASCII)
FOLDER = "churchtools"
OPTIONS = {
    "type",
    "url",
    "interval",
    "auth",
    "months",
    "posts",
    "files",
    "internal",
    "calendars",
    "lists",
}
MAX_MONTHS, MAX_POSTS, MAX_LISTS = 24, 100, 20
TIMEOUT = 30
MAX_ANSWER = 10 * 1024 * 1024
MAX_IMAGE = 10 * 1024 * 1024
MAX_IMAGES = 100 * 1024 * 1024
# Fehlende Bilder holt der nächste Abruf nach.
IMAGE_SECONDS = 300
KEEP_IMAGES = timedelta(days=90)
# Solange dasselbe Secret gilt, folgt auf eine Ablehnung so lange kein weiterer Versuch.
# Häufige Fehlversuche könnten das Konto sperren.
REJECTED_FOR = timedelta(hours=24)
OK, UNAUTHORIZED = 200, {400, 401, 403}
Json = dict[str, Any]


class ConnectorError(InvalidArchiveError):
    """Fehler mit einer Ursache für das Portal, ohne Inhalte aus Antworten."""


class RejectedError(ConnectorError):
    """ChurchTools hat die Anmeldung abgelehnt."""


# --- Definition ---------------------------------------------------------------


def _require(valid: object, name: str) -> None:
    if not valid:
        raise ConnectorError(f"ChurchTools-Quelle: Angabe „{name}“ ist ungültig.")


def _numbers(value: object) -> bool:
    return isinstance(value, list) and all(type(number) is int and number > 0 for number in value)


def _object(config: Json, name: str, keys: set[str] | None = None) -> Json:
    value = config.get(name, {})
    _require(isinstance(value, dict) and (keys is None or not value.keys() - keys), name)
    return dict(value)


def _check_auth(config: Json) -> None:
    if "auth" not in config:
        return
    auth = config["auth"]
    _require(
        isinstance(auth, dict)
        and set(auth) in ({"token_secret"}, {"username_secret", "password_secret"})
        and all(isinstance(name, str) and SECRET_NAME.fullmatch(name) for name in auth.values()),
        "auth",
    )


def _check_url(value: object) -> None:
    try:
        parts = urlsplit(value) if isinstance(value, str) else None
        valid = parts and parts.scheme == "https" and parts.hostname == parts.netloc.lower()
        _require(valid and parts and parts.path in {"", "/"}, "url")
        _require(parts and not parts.query and not parts.fragment, "url")
    except ValueError:
        _require(valid=False, name="url")


def _check_lists(lists: Json) -> None:
    _require(len(lists) <= MAX_LISTS, "lists")
    for rule in lists.values():
        _require(isinstance(rule, dict) and rule, "lists")
        _require(not rule.keys() - {"title", "calendars"}, "lists")
        words = rule.get("title", [])
        _require(isinstance(words, list) and all(isinstance(w, str) and w for w in words), "lists")
        _require(_numbers(rule.get("calendars", [])), "lists")


def _check_calendars(calendars: Json) -> None:
    for number, info in calendars.items():
        _require(number.isdecimal() and isinstance(info, dict), "calendars")
        _require(not info.keys() - {"category", "location", "color"}, "calendars")
        _require(all(isinstance(value, str) for value in info.values()), "calendars")
        # Farben landen in Layouts oft ungeprüft in einem style-Attribut.
        _require(re.fullmatch(r"(?:#[0-9a-fA-F]{3,8})?", info.get("color", "")), "calendars")


def validate(config: Json) -> None:
    _require(not set(config) - OPTIONS, ", ".join(sorted(set(config) - OPTIONS))[:100])
    _check_url(config.get("url"))
    try:
        sources.interval(config["interval"])
    except sources.INVALID:
        _require(valid=False, name="interval")
    _check_auth(config)
    for name, default, limit in (("months", 4, MAX_MONTHS), ("posts", 50, MAX_POSTS)):
        number = config.get(name, default)
        _require(type(number) is int and 1 <= number <= limit, name)
    internal = _object(config, "internal", {"calendars", "groups"})
    _require(all(_numbers(value) for value in internal.values()), "internal")
    _require("auth" in config or not any(internal.values()), "internal ohne auth")
    _check_calendars(_object(config, "calendars"))
    _object(config, "files", {"events", "posts"})
    _check_lists(_object(config, "lists"))
    names = outputs(config)
    _require(all(isinstance(n, str) and FILE.fullmatch(n) for n in names), "files oder lists")
    _require(len(sources.encode(config)) <= sources.MAX_CONFIG, "Größe")


def outputs(config: Json) -> list[str]:
    """Namen der Dateien unter `data/`, ohne Endung."""
    files = config.get("files", {})
    return [
        files.get("events", "termine"),
        files.get("posts", "neuigkeiten"),
        *config.get("lists", {}),
    ]


# --- Verbindung ---------------------------------------------------------------


class Client:
    """Eine Sitzung. Token und Cookie gehen ausschließlich an den Host aus `url`."""

    def __init__(self, config: Json) -> None:
        self.base = str(config["url"]).rstrip("/")
        self._login: dict[str, str] = {}
        self._cookies: dict[str, str] = {}

    def request(self, url: str, *, limit: int, payload: bytes | None = None) -> ssrf.FetchResult:
        headers = {"User-Agent": "StaticHub", "Accept": "application/json, image/*", **self._login}
        if self._cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        if payload is not None:
            headers["Content-Type"] = "application/json"
        result = ssrf.fetch_same_origin(
            url, headers=headers, payload=payload, timeout=TIMEOUT, max_bytes=limit
        )
        for raw in result.cookies:
            try:
                self._cookies.update({k: m.value for k, m in SimpleCookie(raw).items()})
            except CookieError as exc:
                log_failure(logger, exc, "ChurchTools-Cookie übergangen", level=logging.WARNING)
        return result

    def api(self, path: str, query: list[tuple[str, Any]] | None = None) -> Any:
        suffix = f"?{urlencode(query)}" if query else ""
        result = self.request(f"{self.base}/api/{path}{suffix}", limit=MAX_ANSWER)
        if result.status != OK:
            raise ConnectorError(f"ChurchTools antwortet auf /api/{path} mit HTTP {result.status}.")
        return _data(result)

    def listing(self, path: str, query: list[tuple[str, Any]] | None = None) -> list[Json]:
        data = self.api(path, query)
        if not isinstance(data, list):
            raise ConnectorError(f"Unerwartete Antwort von ChurchTools auf /api/{path}.")
        return data

    def login(self, source: DataSource) -> None:
        auth = source.config.get("auth")
        if not auth:
            return
        secrets = {
            kind: read_secret(source.domain, Environment.PRODUCTION, name)
            for kind, name in auth.items()
        }
        if "token_secret" in secrets:
            # Beim Kopieren gerät leicht ein Zeilenende mit. Passwörter bleiben unverändert.
            token = secrets["token_secret"].strip()
            if not token.isascii() or not token.isprintable():
                raise RejectedError("Das ChurchTools-Token enthält ungültige Zeichen.")
            self._login = {"Authorization": f"Login {token}"}
        else:
            self._password(secrets["username_secret"], secrets["password_secret"])
        # Ein abgelaufenes Token gilt in ChurchTools als Gast. Internes verschwände unbemerkt.
        result = self.request(f"{self.base}/api/whoami", limit=MAX_ANSWER)
        if result.status not in {OK, *UNAUTHORIZED}:
            raise ConnectorError(f"ChurchTools antwortet mit HTTP {result.status}.")
        person = _data(result).get("id") if result.status == OK else 0
        if type(person) is not int or person <= 0:
            raise RejectedError("ChurchTools erkennt das Konto nicht. Secret prüfen und erneuern.")

    def _password(self, username: str, password: str) -> None:
        payload = json.dumps({"username": username, "password": password}).encode()
        result = self.request(f"{self.base}/api/login", limit=MAX_ANSWER, payload=payload)
        if result.status in UNAUTHORIZED:
            raise RejectedError("ChurchTools lehnt Benutzername oder Passwort ab.")
        if result.status != OK:
            raise ConnectorError(f"ChurchTools antwortet mit HTTP {result.status}.")
        if _data(result).get("status") != "success":
            raise RejectedError("Anmeldung nicht abgeschlossen. Bitte Token verwenden.")


def _data(result: ssrf.FetchResult) -> Any:
    return json.loads(result.body)["data"]


# --- Bilder -------------------------------------------------------------------


def image_folder(domain_hex: str) -> Path:
    return storage.root() / "churchtools-images" / domain_hex


def _suffix(body: bytes) -> str:
    """Endung nach dem tatsächlichen Inhalt. Andere Formate und HTML-Seiten fallen weg."""
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "webp"
    if body.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    raise ConnectorError("Die Antwort ist kein Bild im Format JPEG, PNG oder WebP.")


@dataclass
class Pictures:
    """Lädt jedes Bild einmal. Der Name hängt an der Adresse und ändert sich mit dem Bild."""

    client: Client
    folder: Path
    started: float = field(default_factory=time.monotonic)
    loaded: int = 0
    known: dict[str, str | None] = field(default_factory=dict)

    def name(self, url: object) -> str | None:
        """Pfad unter `assets/` oder nichts. Ein fehlendes Bild verhindert keinen Termin."""
        if not isinstance(url, str) or not url:
            return None
        if url not in self.known:
            try:
                self.known[url] = self._load(url)
            except (ConnectorError, FunctionError, OSError, ValueError) as exc:
                log_failure(logger, exc, "ChurchTools-Bild fehlt", level=logging.WARNING)
                self.known[url] = None
        return self.known[url]

    def _load(self, url: str) -> str:
        key = hashlib.sha256(url.encode()).hexdigest()[:32]
        for path in self.folder.glob(f"{key}.*"):
            if IMAGE.fullmatch(path.name):
                return f"{FOLDER}/{path.name}"
        address = url.split("?", maxsplit=1)[0]
        if not address.startswith(f"{self.client.base}/"):
            raise ConnectorError("Das Bild liegt auf einem anderen Host.")
        if time.monotonic() - self.started > IMAGE_SECONDS or self.loaded > MAX_IMAGES:
            raise ConnectorError("Grenze für Bilder erreicht, der nächste Abruf holt es nach.")
        # Ohne diese Angaben liefert ChurchTools ein Quadrat mit 150 Pixeln.
        size = "w=auto&h=1080&fm=webp&crop=original"
        result = self.client.request(f"{address}?{size}", limit=MAX_IMAGE)
        if result.status != OK:
            raise ConnectorError(f"ChurchTools antwortet mit HTTP {result.status}.")
        self.loaded += len(result.body)
        name = f"{key}.{_suffix(result.body)}"
        self.folder.mkdir(parents=True, exist_ok=True)
        part = self.folder / f"{key}.neu"
        part.write_bytes(result.body)
        part.replace(self.folder / name)
        return f"{FOLDER}/{name}"


def referenced(values: Any) -> set[str]:
    """Bilder aus den gespeicherten Daten einer oder mehrerer Quellen."""
    if isinstance(values, str):
        folder, _, name = values.partition("/")
        return {values} if folder == FOLDER and IMAGE.fullmatch(name) else set()
    if isinstance(values, dict):
        values = list(values.values())
    if isinstance(values, list):
        return set[str]().union(*(referenced(value) for value in values))
    return set()


# --- Umwandlung ---------------------------------------------------------------


def _text(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError
    return value


def _filled(entry: Json) -> Json:
    return {key: value for key, value in entry.items() if value}


def _moment(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError
    return moment


def _place(base: Json, location: str) -> tuple[str, str]:
    """Ort und übriger Untertitel. Dort steht der Ort oft als „im Gemeindezentrum“."""
    subtitle = title(_text(base.get("subtitle")))
    match = re.match(r"(?:im|in)\s+(.+)", subtitle, re.IGNORECASE)
    if location:
        return location, "" if match else subtitle
    address = base.get("address") or {}
    city = " ".join(filter(None, (_text(address.get("zip")), _text(address.get("city")))))
    name = _text(address.get("name")) or _text(address.get("meetingAt"))
    parts = [title(part) for part in (name, _text(address.get("street")), city)]
    if written := ", ".join(filter(None, parts)):
        return written, subtitle
    return (match[1], "") if match else ("", subtitle)


def _period(today: date, months: int) -> tuple[date, date]:
    """Ab Monatsbeginn, damit der Kalender des laufenden Monats vollständig ist."""
    first = today.replace(day=1)
    count = first.month - 1 + months
    return first, date(first.year + count // 12, count % 12 + 1, 1)


def _calendars(client: Client, internal: set[int]) -> dict[int, str]:
    """Nummer und Name der Kalender, die erscheinen dürfen."""
    chosen = {
        item["id"]: title(_text(item["name"]))
        for item in client.listing("calendars")
        if item["isPublic"] is True or item["id"] in internal
    }
    if missing := internal - chosen.keys():
        raise ConnectorError(
            f"Interne Kalender {sorted(missing)} fehlen oder sind für das Konto nicht sichtbar."
        )
    if not chosen:
        raise ConnectorError("ChurchTools zeigt keinen öffentlichen Kalender.")
    return chosen


def _times(base: Json, when: Json) -> Json:
    start, end = when["startDate"], when["endDate"]
    if base.get("allDay"):
        days = {"start": start[:10], "end": end[:10]}
        for day in days.values():
            date.fromisoformat(day)
        return days
    times = {
        name: _moment(value).astimezone(ZONE).strftime("%Y-%m-%d %H:%M")
        for name, value in (("start", start), ("end", end))
    }
    if times["end"] <= times["start"]:
        del times["end"]
    return times


def _event(base: Json, info: Json, category: str, pictures: Pictures) -> Json:
    where, extra = _place(base, info.get("location", ""))
    link = _text(base.get("link"))
    return {
        "location": where,
        "text": "\n\n".join(
            filter(None, (f"**{extra}**" if extra else "", clean(_text(base.get("description")))))
        ),
        "category": info.get("category") or category,
        "color": info.get("color"),
        "link": link if re.fullmatch(r"https?://[^\s<>\"']+", link) else "",
        "image": pictures.name((base.get("image") or {}).get("imageUrl")),
    }


def _events(client: Client, config: Json, pictures: Pictures) -> list[tuple[int, Json]]:
    internal = set(config.get("internal", {}).get("calendars", []))
    calendars = _calendars(client, internal)
    first, last = _period(timezone.now().astimezone(ZONE).date(), config.get("months", 4))
    query: list[tuple[str, Any]] = [("calendar_ids[]", number) for number in calendars]
    found: dict[tuple[str, str], tuple[int, Json]] = {}
    for item in client.listing("calendars/appointments", [*query, ("from", first), ("to", last)]):
        base, when = item["appointment"]["base"], item["appointment"]["calculated"]
        number, name = base["calendar"]["id"], title(_text(base.get("title")))
        hidden = base["isInternal"] is not False and number not in internal
        if number not in calendars or hidden or not name:
            continue
        times = _times(base, when)
        # Doppelt angelegte Termine nur einmal zeigen.
        if (times["start"], name) not in found:
            info = config.get("calendars", {}).get(str(number), {})
            details = _event(base, info, calendars[number], pictures)
            found[times["start"], name] = (number, _filled({"title": name, **times, **details}))
    return [found[key] for key in sorted(found)]


def slug(name: str) -> str:
    text = name.lower()
    for letter, plain in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(letter, plain)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:100].strip("-") or "beitrag"


def _check_groups(client: Client, groups: list[int]) -> None:
    """Eine nicht sichtbare Gruppe lieferte sonst nur stillschweigend keine Beiträge."""
    for number in groups:
        group = client.api(f"groups/{number}")
        if not isinstance(group, dict) or group.get("id") != number:
            raise ConnectorError(f"Die interne Gruppe {number} ist für das Konto nicht sichtbar.")


def _is_public(post: Json) -> bool:
    """Die Gruppe ist öffentlich und der Beitrag nicht nur für deren Mitglieder bestimmt."""
    if "visibility" not in post or "groupVisibility" not in post:
        raise ConnectorError("ChurchTools nennt die Sichtbarkeit eines Beitrags nicht.")
    return bool(post["groupVisibility"] == "public" and post["visibility"] == "group_visible")


def _posts(client: Client, config: Json, pictures: Pictures) -> list[Json]:
    groups = config.get("internal", {}).get("groups", [])
    _check_groups(client, groups)
    internal = {str(number) for number in groups}
    now = timezone.now()
    result: dict[str, Json] = {}
    # Nach Nummer, damit ein neuer Beitrag nie die Adresse eines älteren übernimmt.
    posts = client.listing("posts", [("limit", config.get("posts", 50))])
    for post in sorted(posts, key=lambda item: int(item["id"])):
        listed = str((post.get("group") or {}).get("domainIdentifier")) in internal
        name = title(_text(post.get("title")))
        expires = _text(post.get("expirationDate"))
        if (not _is_public(post) and not listed) or post["isBanned"] or not name:
            continue
        if expires and _moment(expires) < now:
            continue
        path = slug(name)
        while path in result:
            path = f"{path}-{int(post['id'])}"
        published = post.get("publishedDate") or post.get("publicationDate")
        published = _text(published or post["meta"]["createdDate"])
        _moment(published)
        images = [pictures.name(url) for url in post.get("images") or []]
        result[path] = _filled(
            {
                "slug": path,
                "title": name,
                "date": published,
                "expires": expires,
                "text": clean(_text(post.get("content"))),
                "images": [image for image in images if image],
            }
        )
    return sorted(
        result.values(), key=lambda p: (_moment(p["date"]).astimezone(UTC), p["slug"]), reverse=True
    )


def _selected(rule: Json, events: list[tuple[int, Json]]) -> list[int]:
    """Positionen der passenden Termine. Alle Regeln einer Liste gelten zusammen."""
    words = [word.lower() for word in rule.get("title", [])]
    return [
        index
        for index, (number, event) in enumerate(events)
        if ("calendars" not in rule or number in rule["calendars"])
        and ("title" not in rule or any(word in event["title"].lower() for word in words))
    ]


# --- Abruf und Ablage ---------------------------------------------------------


def _blocked(source: DataSource) -> bool:
    """Nach einer Ablehnung erst wieder anmelden, wenn sich ein Secret geändert hat."""
    if not source.rejected_at or timezone.now() - source.rejected_at > REJECTED_FOR:
        return False
    return not Secret.objects.filter(
        domain=source.domain,
        environment=Environment.PRODUCTION,
        name__in=source.config.get("auth", {}).values(),
        updated_at__gt=source.rejected_at,
    ).exists()


def _load(source: DataSource) -> Json:
    config = source.config
    client = Client(config)
    client.login(source)
    pictures = Pictures(client, image_folder(source.domain.uuid.hex))
    events = _events(client, config, pictures)
    posts = _posts(client, config, pictures)
    event_file, post_file, *_ = outputs(config)
    values: Json = {
        "events": {"file": event_file, "rows": [event for _, event in events]},
        "posts": {"file": post_file, "rows": posts},
        "lists": {name: _selected(rule, events) for name, rule in config.get("lists", {}).items()},
    }
    sources.check_size(values)
    return values


def fetch(source: DataSource) -> Json:
    """Lädt alles oder scheitert mit einer Ursache, die das Portal zeigen darf."""
    if _blocked(source):
        raise ConnectorError(
            "ChurchTools hat die Anmeldung abgelehnt. Bitte das Secret neu eintragen."
        )
    try:
        values = _load(source)
    except RejectedError:
        DataSource.objects.filter(pk=source.pk).update(rejected_at=timezone.now())
        raise
    except FunctionError as exc:
        raise ConnectorError(f"ChurchTools: {exc}") from None
    except sources.INVALID as exc:
        # Die Meldung könnte Inhalte nennen, der Fehlertyp genügt.
        log_failure(logger, exc, "ChurchTools-Antwort nicht verwertbar")
        raise ConnectorError("ChurchTools liefert unerwartete Daten.") from None
    DataSource.objects.filter(pk=source.pk, rejected_at__isnull=False).update(rejected_at=None)
    return values


def files(values: Json) -> dict[str, Json]:
    """Inhalt der Dateien unter `data/`."""
    events = values["events"]["rows"]
    return {
        values["events"]["file"]: {"events": events},
        values["posts"]["file"]: {"posts": values["posts"]["rows"]},
        **{
            name: {"events": [events[index] for index in chosen]}
            for name, chosen in values["lists"].items()
        },
    }
