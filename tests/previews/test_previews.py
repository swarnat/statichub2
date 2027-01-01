"""Tests der Draft-Vorschau: Zugriffsschutz, Freigabelinks, Auslieferung."""

import io
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import Client
from django.utils import timezone

from apps.domains.models import DeployToken, Domain, DomainMembership
from apps.previews.access import credentials
from apps.previews.models import ShareLink
from apps.previews.services import (
    create_link,
    lookup_link,
    revoke_link,
)
from apps.releases import storage
from apps.releases.models import Revision
from apps.releases.services import UploadMeta, accept_upload, approve_draft, discard_draft
from tests.previews.helpers import basic
from tests.releases.helpers import SITE, make_zip

User = get_user_model()


@pytest.fixture(autouse=True)
def release_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "releases"
    settings.RELEASE_ROOT = root
    settings.MIN_FREE_BYTES = 0
    return root


@pytest.fixture
def domain(db: None) -> Domain:
    return Domain.objects.create(hostname="shop.example.de", mode=Domain.Mode.APPROVAL)


@pytest.fixture
def reviewer(domain: Domain) -> Any:
    user = User.objects.create_user("rev", password="x")
    DomainMembership.objects.create(user=user, domain=domain, can_review=True)
    return user


def upload(domain: Domain, html: bytes, extra: dict[str, bytes] | None = None) -> Revision:
    token, _ = DeployToken.issue(domain, "ci")
    data = make_zip({**SITE, **(extra or {}), "index.html": html})
    return accept_upload(token, io.BytesIO(data), UploadMeta()).revision


def get(client: Client, domain: Domain, path: str = "/") -> Any:
    return client.get(path, headers={"Host": domain.draft_hostname})


def open_link(client: Client, domain: Domain, plaintext: str) -> Any:
    client.defaults["HTTP_AUTHORIZATION"] = basic(plaintext)
    return get(client, domain)


def test_no_draft_shows_notice_to_everyone(client: Client, domain: Domain) -> None:
    response = get(client, domain)
    assert response.status_code == 200
    assert "keinen Draft" in response.content.decode()
    assert response["X-Robots-Tag"] == "noindex, nofollow"
    assert response["Cache-Control"] == "no-store"


def test_draft_requires_link(client: Client, domain: Domain) -> None:
    upload(domain, b"<h1>Draft</h1>")
    response = get(client, domain)
    assert response.status_code == 401
    assert "Draft" not in response.content.decode()
    assert get(client, domain, "/kontakt/").status_code == 401


def test_link_grants_access_to_draft(client: Client, domain: Domain, reviewer: Any) -> None:
    upload(domain, b"<h1>Draft</h1>")
    _link, plaintext = create_link(reviewer, domain, "Review", timedelta(hours=1))
    entered = open_link(client, domain, plaintext)
    assert entered.status_code == 200
    assert "statichub_preview" not in entered.cookies
    home = get(client, domain)
    assert home.status_code == 200
    assert b"<h1>Draft</h1>" in b"".join(home.streaming_content)
    kontakt = get(client, domain, "/kontakt/")
    assert b"Kontakt" in b"".join(kontakt.streaming_content)
    assert get(client, domain, "/kontakt").status_code == 301
    assert get(client, domain, "/gibtsnicht").status_code == 404
    assert get(client, domain, "/../../etc/passwd").status_code == 404


def test_access_stays_valid_for_following_drafts(
    client: Client, domain: Domain, reviewer: Any
) -> None:
    upload(domain, b"<h1>Eins</h1>")
    _l, plain = create_link(reviewer, domain, "Kunde", timedelta(hours=1))
    realm = get(client, domain)["WWW-Authenticate"]
    assert open_link(client, domain, plain).status_code == 200
    upload(domain, b"<h1>Zwei</h1>")
    assert b"<h1>Zwei</h1>" in b"".join(get(client, domain).streaming_content)
    # Gleicher Realm, damit der Browser nicht erneut nach dem Passwort fragt
    assert get(Client(), domain)["WWW-Authenticate"] == realm


def test_unlimited_link_until_revoked(client: Client, domain: Domain, reviewer: Any) -> None:
    # Auch ohne aktiven Draft möglich
    link, plain = create_link(reviewer, domain, "Dauerhaft", None)
    assert link.expires_at is None
    upload(domain, b"<h1>D</h1>")
    assert open_link(client, domain, plain).status_code == 200
    revoke_link(reviewer, domain, link)
    assert get(client, domain).status_code == 401


def test_link_expiry_and_revocation(client: Client, domain: Domain, reviewer: Any) -> None:
    upload(domain, b"<h1>D</h1>")
    link, plaintext = create_link(reviewer, domain, "x", timedelta(hours=1))
    open_link(client, domain, plaintext)
    assert get(client, domain).status_code == 200
    ShareLink.objects.filter(pk=link.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    assert get(client, domain).status_code == 401
    assert open_link(Client(), domain, plaintext).status_code == 401

    link2, plain2 = create_link(reviewer, domain, "y", timedelta(hours=1))
    other = Client()
    open_link(other, domain, plain2)
    assert get(other, domain).status_code == 200
    revoke_link(reviewer, domain, link2)
    assert get(other, domain).status_code == 401
    assert "WWW-Authenticate" in get(other, domain)
    revoke_link(reviewer, domain, link2)  # idempotent


def test_unknown_link_and_wrong_host(client: Client, domain: Domain, reviewer: Any) -> None:
    upload(domain, b"x")
    assert open_link(client, domain, "pl_unbekannt").status_code == 401
    _l, plain = create_link(reviewer, domain, "x", timedelta(hours=1))
    other = Domain.objects.create(hostname="b.example.de", mode=Domain.Mode.APPROVAL)
    upload(other, b"b")
    # Ein Link der Domain A gilt nicht auf der Draft-Domain von B
    assert open_link(client, other, plain).status_code == 401
    unknown_host = client.get("/", headers={"Host": "d-zzzzzz.preview.example.net"})
    assert unknown_host.status_code == 404


def test_link_survives_approval_and_discard(client: Client, domain: Domain, reviewer: Any) -> None:
    draft = upload(domain, b"<h1>D</h1>")
    _l, plain = create_link(reviewer, domain, "x", timedelta(hours=1))
    open_link(client, domain, plain)
    approve_draft(reviewer, domain, draft, None)
    # Nach der Freigabe: Hinweis auf fehlenden Draft, gleiche Adresse
    after = get(client, domain)
    assert after.status_code == 200
    assert "keinen Draft" in after.content.decode()

    draft2 = upload(domain, b"<h1>E</h1>")
    assert b"<h1>E</h1>" in b"".join(get(client, domain).streaming_content)
    domain.refresh_from_db()
    discard_draft(reviewer, domain, draft2)
    assert "keinen Draft" in get(client, domain).content.decode()
    upload(domain, b"<h1>F</h1>")
    assert b"<h1>F</h1>" in b"".join(get(client, domain).streaming_content)


def test_create_link_rules(domain: Domain, reviewer: Any) -> None:
    nobody = User.objects.create_user("nobody", password="x")
    with pytest.raises(PermissionDenied):
        create_link(nobody, domain, "x", None)
    link, _ = create_link(reviewer, domain, "x", timedelta(days=365))
    assert link.expires_at is not None
    assert link.expires_at - timezone.now() <= timedelta(days=30, seconds=5)
    with pytest.raises(PermissionDenied):
        revoke_link(nobody, domain, link)
    other = Domain.objects.create(hostname="c.example.de")
    with pytest.raises(PermissionDenied):
        revoke_link(reviewer, other, link)
    assert lookup_link(other, "egal") is None
    assert lookup_link(domain, "pl_abc") is None
    assert str(link).startswith("x (")


def test_link_token_is_hashed(domain: Domain, reviewer: Any) -> None:
    upload(domain, b"x")
    link, plaintext = create_link(reviewer, domain, "x", timedelta(hours=1))
    assert plaintext not in {link.token_hash, link.lookup_prefix, link.label}
    assert len(link.token_hash) == 64


def test_preview_has_no_admin_or_portal_routes_and_ignores_sessions(
    client: Client, domain: Domain, reviewer: Any
) -> None:
    upload(domain, b"x")
    client.force_login(reviewer)
    for path in ("/admin/", "/login/", "/healthz", f"/domains/{domain.uuid}/"):
        assert get(client, domain, path).status_code == 401  # kein Portal, kein Admin
    # Die angemeldete Sitzung gibt keinen Zugriff auf die Vorschau
    assert get(client, domain).status_code == 401
    # Antworten setzen keine Sitzungs- oder CSRF-Cookies
    response = get(client, domain)
    assert "sessionid" not in response.cookies
    assert "csrftoken" not in response.cookies


def test_preview_only_serves_get(client: Client, domain: Domain) -> None:
    assert client.post("/", headers={"Host": domain.draft_hostname}).status_code == 405


def test_preview_serves_assets_inside_revision_only(
    client: Client, domain: Domain, reviewer: Any
) -> None:
    upload(domain, b"x", extra={"a.css": b"body{}"})
    _l, plain = create_link(reviewer, domain, "x", timedelta(hours=1))
    open_link(client, domain, plain)
    css = get(client, domain, "/a.css")
    assert css["Content-Type"].startswith("text/css")
    assert css["X-Content-Type-Options"] == "nosniff"


def test_portal_has_no_csp_on_preview_but_default_has(client: Client, domain: Domain) -> None:
    assert "Content-Security-Policy" not in get(client, domain)
    assert "Content-Security-Policy" in client.get("/login/")


def test_basic_is_scoped(client: Client, domain: Domain, reviewer: Any) -> None:
    upload(domain, b"private")
    domain.refresh_from_db()
    access = credentials(domain)
    response = get(client, domain)
    assert response["WWW-Authenticate"].startswith("Basic ")
    assert access.password not in response.content.decode()
    for invalid in ("Basic !!!", "Basic /w==", "Bearer invalid", basic(access.password, "wrong")):
        client.defaults["HTTP_AUTHORIZATION"] = invalid
        assert get(client, domain).status_code == 401
    client.defaults["HTTP_AUTHORIZATION"] = basic(access.password, access.username)
    assert get(client, domain).status_code == 200
    other = Domain.objects.create(hostname="different.example.de", mode=Domain.Mode.APPROVAL)
    upload(other, b"private")
    assert get(client, other).status_code == 401
    # Das Passwort bleibt beim nächsten Draft gleich
    upload(domain, b"new")
    domain.refresh_from_db()
    assert credentials(domain) == access
    assert get(client, domain).status_code == 200
    client.defaults.clear()
    _, plain = create_link(reviewer, domain, "guest", timedelta(hours=1))
    client.cookies["statichub_preview"] = plain
    assert get(client, domain, f"/__share/{plain}/").status_code == 401
    assert get(client, domain, "/api/example").status_code == 401


# --- Live-Stand -----------------------------------------------------------------


def get_live(client: Client, domain: Domain, path: str = "/") -> Any:
    return client.get(path, headers={"Host": domain.live_preview_hostname})


def test_live_address_follows_the_live_revision(
    client: Client, domain: Domain, reviewer: Any
) -> None:
    assert domain.live_preview_hostname == domain.draft_hostname.replace("d-", "l-", 1)
    first = upload(domain, b"<h1>Eins</h1>")
    notice = get_live(client, domain)
    assert notice.status_code == 200
    assert "noch nicht veröffentlicht" in notice.content.decode()
    approve_draft(reviewer, domain, first, None)
    upload(domain, b"<h1>Zwei</h1>")
    access = credentials(domain)
    client.defaults["HTTP_AUTHORIZATION"] = basic(access.password, access.username)
    live = get_live(client, domain)
    assert b"<h1>Eins</h1>" in b"".join(live.streaming_content)
    assert live["X-Robots-Tag"] == "noindex, nofollow"
    assert live["Cache-Control"] == "no-store"
    assert b"<h1>Zwei</h1>" in b"".join(get(client, domain).streaming_content)


def test_live_address_uses_the_same_pointer_as_caddy(
    client: Client, domain: Domain, reviewer: Any
) -> None:
    first = upload(domain, b"<h1>Eins</h1>")
    approve_draft(reviewer, domain, first, None)
    second = upload(domain, b"<h1>Zwei</h1>")
    # Abbruch nach dem Umschalten der Dateien, bevor die Datenbank den neuen Stand kennt
    storage.set_live_pointer(domain.uuid, second.uuid)
    domain.refresh_from_db()
    assert domain.live_revision == first
    access = credentials(domain)
    client.defaults["HTTP_AUTHORIZATION"] = basic(access.password, access.username)
    assert b"<h1>Zwei</h1>" in b"".join(get_live(client, domain).streaming_content)


def test_live_address_needs_the_credentials_of_this_domain(
    client: Client, domain: Domain, reviewer: Any
) -> None:
    approve_draft(reviewer, domain, upload(domain, b"<h1>Live</h1>"), None)
    locked = get_live(client, domain)
    assert locked.status_code == 401
    assert "Live" not in locked.content.decode()
    assert get_live(client, domain, "/kontakt/").status_code == 401
    assert get_live(client, domain, "/api/contact").status_code == 401
    client.force_login(reviewer)
    assert get_live(client, domain).status_code == 401

    link, plain = create_link(reviewer, domain, "Kunde", None)
    guest = Client(HTTP_AUTHORIZATION=basic(plain))
    assert get_live(guest, domain).status_code == 200
    revoke_link(reviewer, domain, link)
    assert get_live(guest, domain).status_code == 401

    other = Domain.objects.create(hostname="b.example.de")
    foreign = credentials(other)
    stranger = Client(HTTP_AUTHORIZATION=basic(foreign.password, foreign.username))
    assert get_live(stranger, domain).status_code == 401
