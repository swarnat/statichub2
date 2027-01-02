"""`churchtools.v1`: Anmeldung, Auswahl, Umwandlung, Bilder und Veröffentlichung."""

import io
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.test import Client as Browser
from django.utils import timezone

from apps.domains.models import DeployToken, Domain
from apps.functions import ssrf
from apps.functions.errors import BlockedTargetError, UpstreamError
from apps.functions.models import Environment
from apps.functions.secrets import set_secret
from apps.releases import churchtools, hugo, hugo_service, refresh, services, storage
from apps.releases.errors import InvalidArchiveError, ReleaseError
from apps.releases.management.commands import run_hugo_worker
from apps.releases.models import DataSchedule, DataSource, Revision
from apps.releases.provenance import original_matches
from config.features import Features

from .church import HOST, PASSWORD, TOKEN, URL, Church, appointment, picture, post, serve
from .helpers import make_zip
from .hugo_helpers import BINARY, hugo_server

NOW = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
CONFIG: dict[str, Any] = {"type": "churchtools.v1", "url": URL, "interval": "1h"}
TOKEN_AUTH = {"auth": {"token_secret": "CHURCHTOOLS_TOKEN"}}
LOGIN_AUTH = {"auth": {"username_secret": "CT_USER", "password_secret": "CT_PASSWORD"}}
EXAMPLE = Path("examples/churchtools")


@pytest.fixture
def church(monkeypatch: pytest.MonkeyPatch, settings: Any) -> Any:
    with serve(monkeypatch, settings) as server:
        yield server


class Clock:
    now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(timezone, "now", clock)
    return clock


@pytest.fixture
def admin(db: None, settings: Any) -> User:
    settings.SECRETS_KEY = Fernet.generate_key().decode()
    return User.objects.create_superuser("root")


def secret(admin: User, domain: Domain, **values: str) -> None:
    for name, value in values.items():
        set_secret(admin, domain, Environment.PRODUCTION, name, value)


def source(domain: Domain, **config: Any) -> DataSource:
    definition = CONFIG | config
    churchtools.validate(definition)
    return DataSource.objects.create(
        domain=domain,
        name="churchtools",
        digest=str(DataSource.objects.count()),
        config=definition,
        approved=True,
    )


def events(values: dict[str, Any]) -> list[dict[str, Any]]:
    return list(values["events"]["rows"])


def posts(values: dict[str, Any]) -> list[dict[str, Any]]:
    return list(values["posts"]["rows"])


# --- Definition ---


@pytest.mark.parametrize(
    "change",
    [
        {"url": "http://gemeinde.church.tools"},
        {"url": "https://gemeinde.church.tools/pfad"},
        {"url": "https://gemeinde.church.tools?x=1"},
        {"url": "https://a:b@gemeinde.church.tools"},
        {"url": "https://gemeinde.church.tools:8443"},
        {"url": "https://[kaputt"},
        {"url": 5},
        {"interval": "1s"},
        {"interval": None},
        {"unbekannt": 1},
        {"auth": None},
        {"auth": {}},
        {"auth": {"token_secret": "A", "username_secret": "B"}},
        {"auth": {"username_secret": "B"}},
        {"auth": {"token_secret": "kein name"}},
        {"months": 0},
        {"months": True},
        {"months": 25},
        {"posts": 101},
        {"internal": {"calendars": [42]}},
        {"internal": {"calendars": ["42"]}, **TOKEN_AUTH},
        {"internal": {"people": []}, **TOKEN_AUTH},
        {"internal": []},
        {"calendars": {"zwei": {}}},
        {"calendars": {"2": {"farbe": "x"}}},
        {"calendars": {"2": {"location": 5}}},
        {"calendars": {"2": {"color": "red;background:url(x)"}}},
        {"files": {"events": "../termine"}},
        {"files": {"events": "Termine"}},
        {"files": {"events": 5}},
        {"lists": {"a/b": {"title": ["x"]}}},
        {"lists": {"a": {}}},
        {"lists": {"a": {"title": "x"}}},
        {"lists": {"a": {"title": [""]}}},
        {"lists": {"a": {"ort": ["x"]}}},
        {"lists": {"a": {"calendars": [0]}}},
        {"lists": {f"l{n}": {"title": ["x"]} for n in range(21)}},
        {"calendars": {"2": {"category": "x" * 20_000}}},
    ],
)
def test_invalid_definitions_name_the_field(change: dict[str, Any]) -> None:
    with pytest.raises(InvalidArchiveError, match="ChurchTools-Quelle: Angabe"):
        churchtools.validate(CONFIG | change)


def test_documented_definition_is_valid() -> None:
    churchtools.validate(json.loads((EXAMPLE / ".statichub/sources/churchtools.json").read_text()))
    churchtools.validate(
        CONFIG | TOKEN_AUTH | {"internal": {"calendars": [42], "groups": []}, "url": URL + "/"}
    )


# --- Auswahl ---


def test_guest_sees_only_public_content(church: Church, domain: Domain) -> None:
    church.appointments += [
        appointment(2, title="Sitzung", calendar=42),
        appointment(3, title="Nur intern", isInternal=True),
    ]
    church.posts += [post(8, title="Intern", groupVisibility="intern")]
    values = churchtools.fetch(source(domain))
    assert [e["title"] for e in events(values)] == ["Gottesdienst"]
    assert [p["title"] for p in posts(values)] == ["Gebetswoche"]
    assert "/api/whoami" not in church.paths()
    assert "Erika" not in json.dumps(values)
    query = next(path for _, path, _ in church.requests if "appointments" in path)
    assert query.endswith("?calendar_ids%5B%5D=2&from=2027-01-01&to=2027-05-01")


@pytest.mark.parametrize("auth", [TOKEN_AUTH, LOGIN_AUTH])
def test_login_alone_publishes_nothing_internal(
    church: Church, domain: Domain, admin: User, auth: dict[str, Any]
) -> None:
    secret(admin, domain, CHURCHTOOLS_TOKEN=TOKEN, CT_USER="erika", CT_PASSWORD=PASSWORD)
    church.appointments += [
        appointment(2, title="Sitzung", calendar=42, isInternal=True),
        appointment(3, title="Nur intern", isInternal=True),
    ]
    church.posts += [post(8, title="Intern", groupVisibility="intern")]
    values = churchtools.fetch(source(domain, **auth))
    assert [e["title"] for e in events(values)] == ["Gottesdienst"]
    assert [p["title"] for p in posts(values)] == ["Gebetswoche"]
    assert "/api/whoami" in church.paths()
    values = churchtools.fetch(source(domain, **auth, internal={"calendars": [42], "groups": [5]}))
    # Ein öffentlicher Kalender gibt seine internen Termine weiterhin nicht frei.
    assert [e["title"] for e in events(values)] == ["Gottesdienst", "Sitzung"]
    assert [p["title"] for p in posts(values)] == ["Intern", "Gebetswoche"]
    values = churchtools.fetch(source(domain, **auth, internal={"groups": [6]}))
    assert [p["title"] for p in posts(values)] == ["Gebetswoche"]


def test_members_only_posts_of_public_groups_stay_private(
    church: Church, domain: Domain, admin: User
) -> None:
    secret(admin, domain, CHURCHTOOLS_TOKEN=TOKEN)
    church.posts += [post(8, title="Nur Mitglieder", visibility="group_intern")]
    values = churchtools.fetch(source(domain, **TOKEN_AUTH))
    assert [p["title"] for p in posts(values)] == ["Gebetswoche"]
    values = churchtools.fetch(source(domain, **TOKEN_AUTH, internal={"groups": [5]}))
    assert len(posts(values)) == 2
    del church.posts[1]["visibility"]
    with pytest.raises(ReleaseError, match="Sichtbarkeit"):
        churchtools.fetch(source(domain, **TOKEN_AUTH))


@pytest.mark.parametrize(
    ("internal", "message"),
    [({"calendars": [42, 77]}, r"Interne Kalender \[77\]"), ({"groups": [99]}, "groups/99")],
)
def test_invisible_internal_entries_stop_the_fetch(
    church: Church, domain: Domain, admin: User, internal: dict[str, Any], message: str
) -> None:
    secret(admin, domain, CHURCHTOOLS_TOKEN=TOKEN)
    with pytest.raises(ReleaseError, match=message):
        churchtools.fetch(source(domain, **TOKEN_AUTH, internal=internal))


def test_unexpected_answers_stop_the_fetch(church: Church, domain: Domain) -> None:
    item = source(domain)
    del church.appointments[0]["appointment"]["base"]["isInternal"]
    with pytest.raises(ReleaseError, match="unerwartete Daten"):
        churchtools.fetch(item)
    church.appointments = [appointment(start="2027-01-17T09:00:00")]
    with pytest.raises(ReleaseError, match="unerwartete Daten"):
        churchtools.fetch(item)
    church.appointments = [appointment(description=["x"])]
    with pytest.raises(ReleaseError, match="unerwartete Daten"):
        churchtools.fetch(item)
    church.images["/api/posts"] = b'{"data": {"kein": "Feld"}}'
    church.appointments = []
    with pytest.raises(ReleaseError, match="auf /api/posts"):
        churchtools.fetch(item)
    church.calendars = [church.calendars[1]]
    with pytest.raises(ReleaseError, match="keinen öffentlichen Kalender"):
        churchtools.fetch(item)


# --- Umwandlung ---


def test_events_are_converted(church: Church, domain: Domain) -> None:
    address = {"name": "Kirche", "street": "Musterstr. 1", "zip": "12345", "city": "Musterstadt"}
    church.appointments = [
        appointment(1, title="Sommer", start="2027-04-01T17:00:00Z", end="2027-04-01T17:00:00Z"),
        appointment(2, title="Freizeit", allDay=True, start="2027-01-20", end="2027-01-22"),
        appointment(3, subtitle="im Gemeindezentrum", link="https://example.org/a"),
        appointment(4, subtitle="doppelt"),
        appointment(5, title="Konzert", address=address, subtitle="mit Chor", link="javascript:a"),
        appointment(6, title="  ", description=None),
        appointment(7, title="Andacht", subtitle="Nur Text"),
    ]
    config = {"lists": {"gd": {"title": ["GOTTES"]}, "beides": {"title": ["x"], "calendars": [2]}}}
    values = churchtools.fetch(source(domain, **config))
    rows = events(values)
    assert [(r["title"], r["start"], r.get("end")) for r in rows] == [
        ("Andacht", "2027-01-17 10:00", "2027-01-17 11:30"),
        ("Gottesdienst", "2027-01-17 10:00", "2027-01-17 11:30"),
        ("Konzert", "2027-01-17 10:00", "2027-01-17 11:30"),
        ("Freizeit", "2027-01-20", "2027-01-22"),
        ("Sommer", "2027-04-01 19:00", None),
    ]
    service, concert = rows[1], rows[2]
    assert service["location"] == "Gemeindezentrum"
    assert service["link"] == "https://example.org/a"
    assert service["category"] == "Gemeinde"
    assert concert["location"] == "Kirche, Musterstr. 1, 12345 Musterstadt"
    assert concert["text"] == "**mit Chor**\n\n**Herzlich** willkommen"
    assert "link" not in concert
    assert rows[0]["text"].startswith("**Nur Text**")
    written = churchtools.files(values)
    assert set(written) == {"termine", "neuigkeiten", "gd", "beides"}
    assert written["gd"] == {"events": [service]}
    assert written["beides"] == {"events": []}


def test_calendar_settings_win(church: Church, domain: Domain) -> None:
    info = {"category": "Zentrum", "location": "Musterstr. 1", "color": "#b8860b"}
    church.appointments = [
        appointment(subtitle="in der Kapelle"),
        appointment(title="B", subtitle="x"),
    ]
    rows = events(churchtools.fetch(source(domain, calendars={"2": info})))
    assert rows[1]["location"] == "Musterstr. 1"
    assert (rows[1]["category"], rows[1]["color"]) == ("Zentrum", "#b8860b")
    assert rows[1]["text"] == "**Herzlich** willkommen"
    assert rows[0]["text"].startswith("**x**")


def test_posts_are_converted(church: Church, domain: Domain) -> None:
    church.posts = [
        post(9, title="Größe & Maß", publishedDate="2026-12-31T09:00:00Z"),
        post(8, content="neu", publishedDate=None, publicationDate="2026-12-24T09:00:00Z"),
        post(7, expirationDate="2027-01-17T22:00:00Z"),
        post(6, title="Vorbei", expirationDate="2027-01-01T00:00:00Z"),
        post(5, title="Gesperrt", isBanned=True),
        post(4, title="日本", publishedDate=None, meta={"createdDate": "2026-12-01T00:00:00Z"}),
        post(3, title=None),
    ]
    rows = posts(churchtools.fetch(source(domain)))
    assert [row["slug"] for row in rows] == [
        "groesse-mass",
        "gebetswoche-8",
        "gebetswoche",
        "beitrag",
    ]
    assert rows[2]["expires"] == "2027-01-17T22:00:00Z"
    assert set(rows[1]) == {"slug", "title", "date", "text"}


def test_period_crosses_the_year() -> None:
    first, last = churchtools._period(datetime(2027, 11, 30, tzinfo=UTC).date(), 2)
    assert (str(first), str(last)) == ("2027-11-01", "2028-01-01")


# --- Anmeldung ---


REJECTED = [
    (TOKEN_AUTH, {"CHURCHTOOLS_TOKEN": "abgelaufenes-token"}, "success", "erkennt das Konto"),
    (TOKEN_AUTH, {"CHURCHTOOLS_TOKEN": "zeile\r\nX-Kopf: 1"}, "success", "ungültige Zeichen"),
    (LOGIN_AUTH, {"CT_USER": "erika", "CT_PASSWORD": "falsches-pw"}, "success", "Passwort ab"),
    (LOGIN_AUTH, {"CT_USER": "erika", "CT_PASSWORD": PASSWORD}, "totp", "Token verwenden"),
]


@pytest.mark.parametrize("case", REJECTED, ids=["token", "zeichen", "passwort", "zwei-faktor"])
def test_rejected_login_waits_for_a_new_secret(
    church: Church,
    domain: Domain,
    admin: User,
    clock: Clock,
    caplog: pytest.LogCaptureFixture,
    case: Any,
) -> None:
    auth, values, church.login_status, message = case
    secret(admin, domain, **values)
    item = source(domain, **auth)
    with caplog.at_level(logging.DEBUG), pytest.raises(ReleaseError, match=message) as error:
        churchtools.fetch(item)
    item.refresh_from_db()
    seen = caplog.text + str(error.value)
    assert not any(value in seen for value in values.values())
    count = len(church.requests)
    with pytest.raises(ReleaseError, match="neu eintragen"):
        churchtools.fetch(item)
    assert len(church.requests) == count
    # Ein neues Secret hebt die Sperre auf.
    clock.now += timedelta(minutes=1)
    church.login_status = "success"
    secret(admin, domain, CHURCHTOOLS_TOKEN=TOKEN, CT_PASSWORD=PASSWORD)
    assert events(churchtools.fetch(item))
    item.refresh_from_db()
    assert item.rejected_at is None


def test_only_tokens_lose_surrounding_whitespace(
    church: Church, domain: Domain, admin: User
) -> None:
    church.password = f" {PASSWORD} "
    secret(admin, domain, CT_USER="erika", CT_PASSWORD=church.password)
    secret(admin, domain, CHURCHTOOLS_TOKEN=f"{TOKEN}\n")
    for auth in (LOGIN_AUTH, TOKEN_AUTH):
        assert events(churchtools.fetch(source(domain, **auth)))


def test_rejection_expires_after_a_day(
    church: Church, domain: Domain, admin: User, clock: Clock
) -> None:
    secret(admin, domain, CHURCHTOOLS_TOKEN=TOKEN)
    item = source(domain, **TOKEN_AUTH)
    church.status["/api/whoami"] = 401
    with pytest.raises(ReleaseError, match="erkennt das Konto"):
        churchtools.fetch(item)
    item.refresh_from_db()
    church.status.clear()
    clock.now += timedelta(hours=25)
    assert events(churchtools.fetch(item))


@pytest.mark.parametrize("path", ["/api/whoami", "/api/login"])
def test_server_errors_during_login_do_not_block(
    church: Church, domain: Domain, admin: User, path: str
) -> None:
    secret(admin, domain, CT_USER="erika", CT_PASSWORD=PASSWORD)
    item = source(domain, **LOGIN_AUTH)
    church.status[path] = 503
    with pytest.raises(ReleaseError, match="HTTP 503") as error:
        churchtools.fetch(item)
    assert "interne Antwort" not in str(error.value)
    item.refresh_from_db()
    assert item.rejected_at is None


def test_missing_secret_and_unreachable_server(
    church: Church, domain: Domain, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ReleaseError, match=r"'CHURCHTOOLS_TOKEN'.*nicht angelegt"):
        churchtools.fetch(source(domain, **TOKEN_AUTH))

    def slow(*_args: Any) -> Any:
        raise UpstreamError("Das Ziel ist nicht erreichbar (TimeoutError).")

    with monkeypatch.context() as patch:
        patch.setattr(ssrf, "_send", slow)
        with pytest.raises(ReleaseError, match="TimeoutError"):
            churchtools.fetch(source(domain))
    settings.FUNCTIONS_HTTP_ALLOWED_HOSTS = []
    with pytest.raises(ReleaseError, match="nicht freigegeben"):
        churchtools.fetch(source(domain))
    assert not church.requests


@pytest.mark.parametrize("auth", [TOKEN_AUTH, LOGIN_AUTH])
@pytest.mark.parametrize("path", ["/api/login", "/api/whoami", "/api/calendars", "/images/1/abc"])
def test_credentials_never_reach_another_host(
    church: Church, domain: Domain, admin: User, auth: dict[str, Any], path: str
) -> None:
    secret(admin, domain, CHURCHTOOLS_TOKEN=TOKEN, CT_USER="erika", CT_PASSWORD=PASSWORD)
    church.appointments = [appointment(image={"imageUrl": f"{URL}/images/1/abc"})]
    church.redirects[path] = "https://fremd.example.org/falle"
    if path == "/images/1/abc" or (path == "/api/login" and auth is TOKEN_AUTH):
        churchtools.fetch(source(domain, **auth))
    else:
        with pytest.raises(ReleaseError, match="Weiterleitung"):
            churchtools.fetch(source(domain, **auth))
    assert {host for host, _, _ in church.requests} == {HOST}


def test_redirects_within_the_host(church: Church) -> None:
    church.redirects["/alt"] = "/api/calendars"
    church.redirects["/kreis"] = "/kreis"
    church.redirects["/kaputt"] = "https://[x"
    church.redirects["/unsicher"] = f"http://{HOST}/api/calendars"
    options: dict[str, Any] = {"headers": {}, "timeout": 5, "max_bytes": 1000}
    assert ssrf.fetch_same_origin(f"{URL}/alt", **options).status == 200
    with pytest.raises(UpstreamError):
        ssrf.fetch_same_origin(f"{URL}/kreis", **options)
    for path in ("/kaputt", "/unsicher"):
        with pytest.raises(BlockedTargetError):
            ssrf.fetch_same_origin(URL + path, **options)
    with pytest.raises(BlockedTargetError):
        ssrf.fetch_same_origin(f"{URL}/alt", payload=b'{"password": ""}', **options)
    with pytest.raises(BlockedTargetError, match="HTTPS"):
        ssrf.fetch_same_origin(f"http://{HOST}/", **options)


# --- Bilder ---


def test_images_are_loaded_once_and_never_block(
    church: Church, domain: Domain, monkeypatch: pytest.MonkeyPatch
) -> None:
    good, other = f"{URL}/images/1/abc?w=150", f"{URL}/images/2/def"
    church.images = {
        "/images/1/abc": picture(),
        "/images/2/def": picture(kind="JPEG"),
        "/images/3/png": picture(kind="PNG"),
        "/images/4/html": b"<html>kein Bild</html>",
        "/images/5/gross": picture() + b"x" * 5000,
    }
    foreign = [
        "https://fremd.example.org/images/1/abc",
        f"{URL}.example.org/x",
        "file:///etc/passwd",
    ]
    urls = [good, other, *(f"{URL}/images/{n}" for n in ("3/png", "4/html", "5/gross", "6/fehlt"))]
    church.posts = [post(images=[*urls, *foreign, None, ""])]
    church.appointments = [appointment(image={"imageUrl": good})]
    monkeypatch.setattr(churchtools, "MAX_IMAGE", 4000)
    item = source(domain)
    values = churchtools.fetch(item)
    names = posts(values)[0]["images"]
    assert [name.rsplit(".", 1)[1] for name in names] == ["webp", "jpg", "png"]
    assert events(values)[0]["image"] == names[0]
    requested = [path for _, path, _ in church.requests if "/images/1/" in path]
    assert requested == ["/images/1/abc?w=auto&h=1080&fm=webp&crop=original"]
    assert {host for host, _, _ in church.requests} == {HOST}
    church.requests.clear()
    assert churchtools.fetch(item) == values
    assert not any("/images/1/" in path for _, path, _ in church.requests)
    # Ist die Gesamtgrenze erreicht, fehlen nur weitere Bilder.
    monkeypatch.setattr(churchtools, "IMAGE_SECONDS", -1)
    church.images["/images/7/neu"] = picture("red")
    church.posts = [post(images=[good, f"{URL}/images/7/neu"])]
    assert posts(churchtools.fetch(item))[0]["images"] == [names[0]]


def test_unused_images_are_removed_late(domain: Domain, clock: Clock, release_root: Path) -> None:
    folder = churchtools.image_folder(domain.uuid.hex)
    folder.mkdir(parents=True)
    used, unused = f"{'a' * 32}.webp", f"{'b' * 32}.webp"
    for name in (used, unused):
        (folder / name).write_bytes(picture())
    item = source(domain)
    item.values = {"posts": {"rows": [{"images": [f"churchtools/{used}"]}]}}
    item.save()
    clock.now = datetime.now(UTC)
    hugo.prune_images(domain.pk)
    assert len(list(folder.iterdir())) == 2
    clock.now += timedelta(days=91)
    hugo.prune_images(domain.pk)
    assert [path.name for path in folder.iterdir()] == [used]


# --- Veröffentlichung ---


@pytest.fixture
def _service(tmp_path: Path, settings: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    settings.FEATURES = Features(True, True, True, True, hugo=True)
    settings.HUGO_BUILD_SOCKET = str(tmp_path / "build.sock")
    monkeypatch.setattr(hugo_service, "BINARY", str(BINARY))
    with hugo_server(Path(settings.HUGO_BUILD_SOCKET)):
        yield


def example(**config: Any) -> dict[str, bytes]:
    files = {
        path.relative_to(EXAMPLE).as_posix(): path.read_bytes()
        for path in EXAMPLE.rglob("*")
        if path.is_file()
    }
    definition = json.loads(files[".statichub/sources/churchtools.json"]) | config
    files[".statichub/sources/churchtools.json"] = json.dumps(definition).encode()
    # Themes geben HTML aus Markdown oft ungefiltert aus.
    files["hugo.yaml"] += b"markup: {goldmark: {renderer: {unsafe: true}}}\n"
    files["data/bleibt.json"] = b"{}"
    return files


def upload(token: DeployToken, files: dict[str, bytes]) -> Revision:
    return services.accept_upload(
        token, io.BytesIO(make_zip(files)), services.UploadMeta()
    ).revision


def publish(token: DeployToken, files: dict[str, bytes]) -> Revision:
    with pytest.raises(ReleaseError, match="freigeben"):
        upload(token, files)
    DataSource.objects.update(approved=True)
    return upload(token, files)


def page(domain: Domain, name: str = "index.html") -> str:
    return (storage.live_path(domain.uuid) / name).read_text()


def refetch() -> None:
    DataSource.objects.update(next_run=timezone.now())
    assert run_hugo_worker.step()


@pytest.mark.usefixtures("_service")
def test_changes_appear_without_ci(church: Church, token: Any, domain: Domain) -> None:
    church.images = {"/images/1/abc": picture()}
    church.appointments = [appointment(image={"imageUrl": f"{URL}/images/1/abc"})]
    live = publish(token[0], example())
    root = storage.live_path(domain.uuid)
    assert "Gemeindezentrum, Musterstr. 1" in page(domain)
    assert ".webp" in page(domain)
    assert "Gottesdienste: 1" in page(domain)
    for name in (
        "hugo.yaml",
        ".statichub/sources/churchtools.json",
        "data/termine.json",
        ".statichub/hugo.json",
    ):
        assert not (root / name).exists()
    assert original_matches(live)
    refetch()
    assert domain.revisions.count() == 1
    church.appointments = [appointment(title="Familiengottesdienst")]
    church.posts = [post(11, title="Neuer Beitrag")]
    refetch()
    assert domain.revisions.count() == 2
    assert "Familiengottesdienst" in page(domain)
    assert "Jeden Abend" in page(domain, "neuigkeiten/neuer-beitrag/index.html")
    assert not (root / "neuigkeiten/gebetswoche").exists()
    # Ausfall: Die Website bleibt, das Portal nennt die Ursache.
    church.status["/api/calendars"] = 500
    refetch()
    item = DataSource.objects.get()
    assert "HTTP 500" in item.history[0]["message"]
    assert "Familiengottesdienst" in page(domain)
    assert domain.revisions.count() == 2


@pytest.mark.usefixtures("_service")
def test_hostile_texts_appear_as_text(church: Church, token: Any, domain: Domain) -> None:
    text = '<script>alert(1)</script> {{< ref "x" >}} [x](javascript:alert(1)) <b onclick=a>'
    church.appointments = [appointment(title=f"Abend {text}", description=text)]
    church.posts = [post(title="Böse", content=text)]
    publish(token[0], example())
    for html in (page(domain), page(domain, "neuigkeiten/boese/index.html")):
        assert "alert(1)" in html
        assert "<script" not in html
        assert "<b onclick" not in html
        assert 'href="javascript' not in html


@pytest.mark.usefixtures("_service")
def test_missing_stored_image_keeps_the_site(church: Church, token: Any, domain: Domain) -> None:
    church.images = {"/images/1/abc": picture()}
    church.appointments = [appointment(image={"imageUrl": f"{URL}/images/1/abc"})]
    publish(token[0], example())
    for path in churchtools.image_folder(domain.uuid.hex).iterdir():
        path.unlink()
    DataSchedule.objects.update(rebuild_at=timezone.now())
    assert refresh.run_night()
    assert "Datenquelle aktualisieren" in DataSchedule.objects.get().rebuild_error
    refetch()
    assert domain.revisions.count() == 1
    with pytest.raises(ReleaseError, match="lässt sich nicht schreiben"):
        upload(token[0], example() | {"assets": b"Datei statt Ordner"})


@pytest.mark.usefixtures("_service")
def test_files_must_not_collide(token: Any) -> None:
    files = example(files={"events": "gottesdienste"})
    with pytest.raises(ReleaseError, match="mehrfach"):
        upload(token[0], files)
    with pytest.raises(ReleaseError, match="Angabe „months“"):
        upload(token[0], example(months="viele"))


@pytest.mark.usefixtures("_service")
def test_portal_highlights_internal_content(
    church: Church, token: Any, domain: Domain, admin: User, client: Browser
) -> None:
    client.force_login(admin)
    url = f"/domains/{domain.uuid}/sources/"
    with pytest.raises(ReleaseError, match="freigeben"):
        upload(token[0], example())
    assert "veröffentlicht interne Inhalte" not in client.get(url).content.decode()
    config = {**TOKEN_AUTH, "internal": {"calendars": [42], "groups": [5]}}
    with pytest.raises(ReleaseError, match="freigeben"):
        upload(token[0], example(**config))
    html = client.get(url).content.decode()
    assert "veröffentlicht interne Inhalte" in html
    assert "Interne Kalender: 42" in html
    assert "Interne Gruppen: 5" in html
    assert not church.requests
