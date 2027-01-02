"""Passwortschutz der Live-Website: Eingabe, Speicherung und Auslieferung mit echtem Caddy."""

import base64
import shutil
import subprocess
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

import bcrypt
import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import Client

from apps.domains.access import hash_password, is_password_hash, is_username
from apps.domains.models import Domain, DomainMembership
from apps.ops import caddy
from apps.ops.caddy import RenderOptions, render_caddyfile
from apps.ops.logformat import OPT_IN_PATH, OPT_OUT_COOKIE, OPT_OUT_PATH
from tests.ops.test_acceptance_two_sites import _free_port, _wait

User = get_user_model()
PROTECT = {
    "mode": "direct",
    "certificate_enabled": "on",
    "access_enabled": "on",
    "access_username": "kunde",
}


@pytest.fixture
def domain(db: None) -> Domain:
    return Domain.objects.create(hostname="shop.example.de")


@pytest.fixture
def admin(db: None) -> Client:
    client = Client()
    client.force_login(User.objects.create_superuser("root", password="x"))
    return client


def _url(domain: Domain) -> str:
    return f"/domains/{domain.uuid}/settings/"


def test_short_password_is_accepted_and_stored_as_hash(admin: Client, domain: Domain) -> None:
    response = admin.post(_url(domain), {**PROTECT, "access_password": "1"}, follow=True)
    domain.refresh_from_db()
    assert domain.access_enabled
    assert is_password_hash(domain.access_password_hash)
    assert bcrypt.checkpw(b"1", domain.access_password_hash.encode())
    html = response.content.decode()
    assert domain.access_password_hash not in html
    assert "Leer lassen, um es beizubehalten." in html
    assert "<strong>Passwortschutz</strong>" in html


def test_empty_password_keeps_the_stored_one(admin: Client, domain: Domain) -> None:
    admin.post(_url(domain), {**PROTECT, "access_password": " ä mit Leerzeichen "})
    domain.refresh_from_db()
    before = domain.access_password_hash
    assert bcrypt.checkpw(" ä mit Leerzeichen ".encode(), before.encode())
    admin.post(_url(domain), {**PROTECT, "access_username": "neu", "access_password": ""})
    domain.refresh_from_db()
    assert (domain.access_username, domain.access_password_hash) == ("neu", before)
    admin.post(_url(domain), {"mode": "direct", "access_username": "neu"})
    domain.refresh_from_db()
    assert not domain.access_enabled
    assert domain.access_password_hash == before


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"access_password": ""}, "ein Passwort nötig"),
        ({"access_password": "x", "access_username": ""}, "ein Benutzername nötig"),
        ({"access_password": "x", "access_username": "a:b"}, "Erlaubt sind"),
        ({"access_password": "x", "access_username": "{$SECRET}"}, "Erlaubt sind"),
        ({"access_password": "x", "access_username": 'a"b'}, "Erlaubt sind"),
        ({"access_password": "x", "access_username": "import"}, "nicht möglich"),
        ({"access_password": "ä" * 37}, "Höchstens 72"),
        ({"access_password": "a\x01b"}, "Steuerzeichen"),
    ],
)
def test_invalid_credentials_never_enable_protection(
    admin: Client, domain: Domain, change: dict[str, str], message: str
) -> None:
    response = admin.post(_url(domain), {**PROTECT, **change})
    html = response.content.decode()
    assert message in html
    assert "<strong>Passwortschutz</strong>" not in html
    domain.refresh_from_db()
    assert not domain.access_enabled
    assert domain.access_password_hash == ""


def test_only_platform_admins_change_protection(domain: Domain) -> None:
    user = User.objects.create_user("member", password="x")
    DomainMembership.objects.create(user=user, domain=domain, can_review=True, can_view_stats=True)
    client = Client()
    client.force_login(user)
    assert client.post(_url(domain), {**PROTECT, "access_password": "x"}).status_code == 403
    domain.refresh_from_db()
    assert not domain.access_enabled


def test_database_refuses_protection_without_credentials(domain: Domain) -> None:
    for values in ({}, {"access_username": "kunde"}, {"access_password_hash": "x"}):
        stored = Domain.objects.filter(pk=domain.pk)
        with pytest.raises(IntegrityError), transaction.atomic():
            stored.update(access_enabled=True, **values)


def test_usernames_and_hashes() -> None:
    assert is_username("max.muster+1@example.de")
    for bad in ("", "a b", "a\n", "a}", "ü", "x" * 65, "import"):
        assert not is_username(bad)
    assert not is_password_hash("")
    assert not is_password_hash(hash_password("x") + "\n")


def test_portal_reports_when_caddy_did_not_take_over(
    admin: Client, domain: Domain, settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.CADDY_CONFIG_PATH = tmp_path / "Caddyfile"
    settings.CADDY_BIN = "caddy"
    settings.CADDY_AUTO_SYNC = True

    def fail_reload(cmd: list[str]) -> None:
        if cmd[1] == "reload":
            raise caddy.CaddyError("nicht erreichbar")

    monkeypatch.setattr(caddy, "_run", fail_reload)
    with pytest.raises(caddy.CaddyError):
        caddy.sync()
    assert not caddy.is_applied()  # geschrieben, aber nicht geladen
    response = admin.post(_url(domain), {**PROTECT, "access_password": "x"}, follow=True)
    assert "wirkt noch nicht" in response.content.decode()
    calls: list[str] = []
    monkeypatch.setattr(caddy, "_run", lambda cmd: calls.append(cmd[1]))
    caddy.sync()
    assert calls == ["validate", "reload"]
    assert caddy.is_applied()
    response = admin.post(_url(domain), {**PROTECT, "access_password": ""}, follow=True)
    assert "Einstellungen wurden gespeichert." in response.content.decode()


def test_failed_reload_is_repeated_without_a_change(
    domain: Domain, settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.CADDY_CONFIG_PATH = tmp_path / "Caddyfile"
    settings.CADDY_BIN = "caddy"

    def fail(cmd: list[str]) -> None:
        if cmd[1] == "reload":
            raise caddy.CaddyError("nicht erreichbar")

    monkeypatch.setattr(caddy, "_run", fail)
    for _ in range(2):
        with pytest.raises(caddy.CaddyError):
            caddy.sync()
    calls: list[str] = []
    monkeypatch.setattr(caddy, "_run", lambda cmd: calls.append(cmd[1]))
    assert caddy.sync(reload=False) is False
    assert calls == []
    assert caddy.sync() is False
    assert calls == ["validate", "reload"]
    assert caddy.sync() is False
    assert len(calls) == 2


class _Site:
    def __init__(self, port: int, host: str) -> None:
        self.port, self.host = port, host

    def get(
        self, path: str, password: str = "", agent: str = "Mozilla/5.0", cookie: str = ""
    ) -> tuple[int, Any]:
        headers = {"Host": f"{self.host}:{self.port}", "User-Agent": agent}
        if password:
            value = base64.b64encode(f"kunde:{password}".encode()).decode()
            headers["Authorization"] = f"Basic {value}"
        if cookie:
            headers["Cookie"] = cookie
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
                return response.status, response.headers
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker nicht verfügbar")
def test_real_caddy_protects_and_counts_only_visitors(
    db: None, tmp_path: Path, settings: Any
) -> None:
    settings.CADDY_RELEASE_ROOT = "/releases"
    settings.CADDY_ACCESS_LOG = "/tmp/access.log"  # noqa: S108 - Pfad im Testcontainer
    shop = Domain(hostname="shop.example.de", loglynx_enabled=True, access_enabled=True)
    shop.access_username = "kunde"
    shop.set_access_password("1")
    shop.save()
    open_site = Domain.objects.create(hostname="offen.example.de")
    for site in (shop, open_site):
        live = tmp_path / f"releases/domains/{site.uuid}/live"
        live.mkdir(parents=True)
        (live / "index.html").write_text("x")
    port = _free_port()
    (tmp_path / "Caddyfile").write_text(
        render_caddyfile(RenderOptions(https=False, http_port=port))
    )
    name = f"statichub-access-{uuid.uuid4().hex[:8]}"
    docker = ["docker", "run", "-d", "--rm", "--name", name, "--network", "host"]
    mounts = ["-v", f"{tmp_path}:/x:ro", "-v", f"{tmp_path}/releases:/releases:ro"]
    command = ["caddy", "run", "--adapter", "caddyfile", "--config", "/x/Caddyfile"]
    started = subprocess.run(
        [*docker, *mounts, "caddy:2", *command], capture_output=True, text=True, check=False
    )
    if started.returncode != 0:
        pytest.skip(f"Caddy-Container nicht startbar: {started.stderr[-200:]}")
    try:
        _wait(port, "offen.example.de")
        visitor = _Site(port, "shop.example.de")
        for path in ("/", "/fehlt", "/api/kontakt", OPT_OUT_PATH):
            status, headers = visitor.get(path)
            assert status == 401
            assert headers["WWW-Authenticate"] == 'Basic realm="shop.example.de"'
        assert visitor.get("/", "falsch")[0] == 401
        assert visitor.get("/gezaehlt", "1")[0] == 404
        assert visitor.get("/", "1")[0] == 200

        for agent in ("curl/8.5.0", "python-requests/2.32", "node", "Mozilla/5.0 HeadlessChrome/1"):
            assert visitor.get("/werkzeug", "1", agent)[0] == 404
        status, headers = visitor.get(OPT_OUT_PATH, "1")
        assert status == 200
        cookie, _, attributes = headers["Set-Cookie"].partition("; ")
        assert cookie == f"{OPT_OUT_COOKIE}=1"
        assert "Max-Age=34560000; Secure; HttpOnly; SameSite=Lax" in attributes
        assert visitor.get("/eigener", "1", cookie=f"a=b; {cookie}")[0] == 404
        assert "Max-Age=0;" in visitor.get(OPT_IN_PATH, "1")[1]["Set-Cookie"]
        assert visitor.get("/knoten", "1", "NodeBrowser/1")[0] == 404  # kein Werkzeug

        log = subprocess.run(
            ["docker", "exec", name, "cat", "/tmp/access.log"],  # noqa: S108
            capture_output=True, text=True, check=True,
        ).stdout  # fmt: skip
        assert log.count("\n") == 3
        for path in ('"/gezaehlt"', '"/"', '"/knoten"'):
            assert f'"uri":{path}' in log
        assert "user_id" not in log
    finally:
        subprocess.run(["docker", "stop", "-t", "1", name], capture_output=True, check=False)
