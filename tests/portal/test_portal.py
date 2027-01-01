"""Tests des HTMX-Portals: Rechte, Fragmente, Aktionen."""

import io
import re
from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from apps.domains.models import DeployToken, Domain, DomainMembership
from apps.releases import storage
from apps.releases.models import ReleaseEvent, Revision
from apps.releases.services import UploadMeta, accept_upload
from tests.releases.helpers import SITE, make_zip

User = get_user_model()
HX = {"HX-Request": "true"}


@pytest.fixture(autouse=True)
def release_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "releases"
    settings.RELEASE_ROOT = root
    settings.MIN_FREE_BYTES = 0
    return root


def upload(domain: Domain, html: bytes) -> Revision:
    token, _ = DeployToken.issue(domain, "ci")
    data = make_zip({**SITE, "index.html": html})
    return accept_upload(token, io.BytesIO(data), UploadMeta(git_commit="abcdef1234567")).revision


@pytest.fixture
def domain_a(db: None) -> Domain:
    return Domain.objects.create(hostname="a.example.de")


@pytest.fixture
def domain_b(db: None) -> Domain:
    return Domain.objects.create(hostname="b.example.de")


@pytest.fixture
def admin(db: None) -> Any:
    return User.objects.create_superuser("root", password="pw")


def member(domain: Domain, name: str = "anna", **rights: bool) -> Any:
    user = User.objects.create_user(name, password="pw")
    DomainMembership.objects.create(user=user, domain=domain, **rights)
    return user


# --- Anmeldung und Sichtbarkeit -------------------------------------------------


def test_anonymous_redirected_to_login(client: Client, domain_a: Domain) -> None:
    for url in ("/", f"/domains/{domain_a.uuid}/", f"/domains/{domain_a.uuid}/tokens/"):
        response = client.get(url)
        assert response.status_code == 302
        assert response["Location"].startswith("/login/")


def test_login_and_logout(client: Client, db: None) -> None:
    User.objects.create_user("anna", password="pw")
    assert client.get("/login/").status_code == 200
    bad = client.post("/login/", {"username": "anna", "password": "falsch"})
    assert bad.status_code == 200
    ok = client.post("/login/", {"username": "anna", "password": "pw"})
    assert ok.status_code == 302
    assert client.get("/").status_code == 200
    assert client.post("/logout/").status_code == 302
    assert client.get("/").status_code == 302


def test_dashboard_lists_only_own_domains(
    client: Client, domain_a: Domain, domain_b: Domain
) -> None:
    client.force_login(member(domain_a, can_view_stats=True))
    body = client.get("/").content.decode()
    assert "a.example.de" in body
    assert "b.example.de" not in body
    assert "Domain anlegen" not in body


def test_dashboard_empty_and_admin(client: Client, domain_a: Domain, admin: Any) -> None:
    client.force_login(User.objects.create_user("leer", password="pw"))
    assert "noch keine Domain" in client.get("/").content.decode()
    client.force_login(admin)
    body = client.get("/").content.decode()
    assert "a.example.de" in body
    assert "Domain anlegen" in body


def test_user_cannot_see_foreign_domain(client: Client, domain_a: Domain, domain_b: Domain) -> None:
    client.force_login(member(domain_a, can_review=True))
    assert client.get(f"/domains/{domain_b.uuid}/").status_code == 404
    rev = upload(domain_b, b"x")
    assert (
        client.post(f"/domains/{domain_b.uuid}/revisions/{rev.uuid}/rollback/").status_code == 404
    )
    # Revision von B über die URL von A
    assert (
        client.post(f"/domains/{domain_a.uuid}/revisions/{rev.uuid}/rollback/").status_code == 404
    )


# --- Revisionen und Rollback ----------------------------------------------------


def test_revision_history_states(client: Client, domain_a: Domain, admin: Any) -> None:
    upload(domain_a, b"v1")
    upload(domain_a, b"v2")
    client.force_login(admin)
    body = client.get(f"/domains/{domain_a.uuid}/").content.decode()
    assert "badge-live" in body
    assert "früher live" in body
    assert body.count("Live schalten") == 1
    assert "abcdef1234" in body
    assert "Upload live geschaltet" in body


def test_file_count_difference_across_pages(
    client: Client, domain_a: Domain, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload(domain_a, b"v1")
    upload(domain_a, b"v2")
    Revision.objects.filter(domain=domain_a, number=2).update(file_count=9)
    Revision.objects.filter(domain=domain_a, number=1).update(file_count=5)
    monkeypatch.setattr("apps.portal.views._PAGE_SIZE", 1)
    client.force_login(admin)
    first = client.get(f"/domains/{domain_a.uuid}/")
    assert [(rev.number, delta) for rev, _state, delta in first.context["rows"]] == [(2, 4)]
    last = client.get(f"/domains/{domain_a.uuid}/?page=2")
    assert [(rev.number, delta) for rev, _state, delta in last.context["rows"]] == [(1, None)]


def test_navigation_follows_only_navigation_clicks(
    client: Client, domain_a: Domain, admin: Any
) -> None:
    client.force_login(admin)
    url = f"/domains/{domain_a.uuid}/members/"
    clicked = client.get(url, headers={**HX, "HX-Trigger": "nav-members"}).content.decode()
    assert 'id="domain-nav" hx-swap-oob="true"' in clicked
    assert 'id="domain-nav"' not in client.get(url, headers=HX).content.decode()
    full = client.get(url).content.decode()
    assert 'id="domain-nav"' in full
    assert "hx-swap-oob" not in full
    restored = client.get(url, headers={**HX, "HX-History-Restore-Request": "true"})
    assert "<html" in restored.content.decode()
    assert "HX-History-Restore-Request" in restored["Vary"]


def test_fragment_vs_full_page_and_vary(client: Client, domain_a: Domain, admin: Any) -> None:
    client.force_login(admin)
    url = f"/domains/{domain_a.uuid}/"
    full = client.get(url)
    fragment = client.get(url, headers=HX)
    assert "<html" in full.content.decode()
    assert "<html" not in fragment.content.decode()
    assert 'id="domain-content"' in fragment.content.decode()
    assert "HX-Request" in full["Vary"]
    assert "HX-Request" in fragment["Vary"]


def test_security_headers(client: Client, domain_a: Domain, admin: Any) -> None:
    client.force_login(admin)
    csp = client.get("/")["Content-Security-Policy"]
    assert "script-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "Content-Security-Policy" not in client.get("/admin/login/")


def test_rollback_via_htmx_and_plain_post(
    client: Client, domain_a: Domain, admin: Any, release_root: Path
) -> None:
    first = upload(domain_a, b"v1")
    second = upload(domain_a, b"v2")
    client.force_login(admin)
    response = client.post(f"/domains/{domain_a.uuid}/revisions/{first.uuid}/rollback/", headers=HX)
    assert response.status_code == 200
    assert "Revision 1 ist jetzt live" in response.content.decode()
    assert "<html" not in response.content.decode()
    domain_a.refresh_from_db()
    assert domain_a.live_revision == first
    assert (storage.live_path(domain_a.uuid) / "index.html").read_bytes() == b"v1"
    plain = client.post(f"/domains/{domain_a.uuid}/revisions/{second.uuid}/rollback/")
    assert plain.status_code == 302
    domain_a.refresh_from_db()
    assert domain_a.live_revision == second


def test_rollback_to_live_revision_shows_error(
    client: Client, domain_a: Domain, admin: Any
) -> None:
    rev = upload(domain_a, b"v1")
    client.force_login(admin)
    response = client.post(f"/domains/{domain_a.uuid}/revisions/{rev.uuid}/rollback/", headers=HX)
    assert "bereits live" in response.content.decode()


def test_rollback_requires_review_right(client: Client, domain_a: Domain) -> None:
    first = upload(domain_a, b"v1")
    upload(domain_a, b"v2")
    client.force_login(member(domain_a, can_view_stats=True))
    page = client.get(f"/domains/{domain_a.uuid}/").content.decode()
    assert "Live schalten" not in page
    assert (
        client.post(f"/domains/{domain_a.uuid}/revisions/{first.uuid}/rollback/").status_code == 403
    )
    domain_a.refresh_from_db()
    assert domain_a.live_revision is not None
    assert domain_a.live_revision.number == 2
    DomainMembership.objects.update(can_review=True)
    assert (
        client.post(f"/domains/{domain_a.uuid}/revisions/{first.uuid}/rollback/").status_code == 302
    )


def test_rollback_get_not_allowed(client: Client, domain_a: Domain, admin: Any) -> None:
    rev = upload(domain_a, b"v1")
    client.force_login(admin)
    assert client.get(f"/domains/{domain_a.uuid}/revisions/{rev.uuid}/rollback/").status_code == 405


def test_pagination(client: Client, domain_a: Domain, admin: Any, settings: Any) -> None:
    for i in range(27):
        upload(domain_a, f"v{i}".encode())
    client.force_login(admin)
    first = client.get(f"/domains/{domain_a.uuid}/").content.decode()
    assert "Seite 1 von 2" in first
    second = client.get(f"/domains/{domain_a.uuid}/?page=2", headers=HX).content.decode()
    assert "Seite 2 von 2" in second
    assert "Neuere" in second


def test_csrf_enforced_for_htmx_post(domain_a: Domain, admin: Any) -> None:
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(admin)
    rev = upload(domain_a, b"v1")
    upload(domain_a, b"v2")
    url = f"/domains/{domain_a.uuid}/revisions/{rev.uuid}/rollback/"
    assert strict.post(url, headers=HX).status_code == 403
    page = strict.get(f"/domains/{domain_a.uuid}/")
    token = page.cookies["csrftoken"].value
    assert strict.post(url, headers={**HX, "X-CSRFToken": token}).status_code == 200


# --- Tokens ---------------------------------------------------------------------


def test_tokens_admin_only(client: Client, domain_a: Domain) -> None:
    client.force_login(
        member(domain_a, can_review=True, can_view_stats=True, can_configure_functions=True)
    )
    page = client.get(f"/domains/{domain_a.uuid}/").content.decode()
    assert "Deploy-Tokens" not in page
    assert client.get(f"/domains/{domain_a.uuid}/tokens/").status_code == 403
    assert client.post(f"/domains/{domain_a.uuid}/tokens/", {"name": "x"}).status_code == 403
    assert DeployToken.objects.count() == 0


def test_token_shown_once_and_works(client: Client, domain_a: Domain, admin: Any) -> None:
    client.force_login(admin)
    url = f"/domains/{domain_a.uuid}/tokens/"
    response = client.post(url, {"name": "GitLab CI"}, headers=HX)
    body = response.content.decode()
    assert "nicht noch einmal angezeigt" in body
    assert response["Cache-Control"] == "no-store"
    plaintext = body.split('<code class="token">')[1].split("</code>")[0]
    assert plaintext.startswith("sh_")
    assert DeployToken.authenticate(plaintext) is not None
    again = client.get(url).content.decode()
    assert plaintext not in again
    assert "nicht noch einmal angezeigt" not in again
    assert "GitLab CI" in again
    assert plaintext not in client.get(f"/domains/{domain_a.uuid}/", headers=HX).content.decode()


def test_token_form_validation(client: Client, domain_a: Domain, admin: Any) -> None:
    client.force_login(admin)
    response = client.post(f"/domains/{domain_a.uuid}/tokens/", {"name": ""}, headers=HX)
    assert response.status_code == 200
    assert DeployToken.objects.count() == 0
    assert "errorlist" in response.content.decode()


def test_token_revoke_and_rotate(
    client: Client, domain_a: Domain, domain_b: Domain, admin: Any
) -> None:
    client.force_login(admin)
    token, plaintext = DeployToken.issue(domain_a, "ci")
    rotate = client.post(f"/domains/{domain_a.uuid}/tokens/{token.pk}/rotate/", headers=HX)
    assert rotate.status_code == 200
    new_plain = rotate.content.decode().split('<code class="token">')[1].split("</code>")[0]
    assert DeployToken.authenticate(plaintext) is None
    assert DeployToken.authenticate(new_plain) is not None
    new = DeployToken.objects.get(
        token_hash=__import__("apps.domains.models", fromlist=["x"]).hash_token(new_plain)
    )
    revoke = client.post(f"/domains/{domain_a.uuid}/tokens/{new.pk}/revoke/")
    assert revoke.status_code == 302
    assert DeployToken.authenticate(new_plain) is None
    # revidierte Tokens lassen sich nicht rotieren, fremde Tokens sind unerreichbar
    assert client.post(f"/domains/{domain_a.uuid}/tokens/{new.pk}/rotate/").status_code == 404
    foreign, _ = DeployToken.issue(domain_b, "x")
    assert client.post(f"/domains/{domain_a.uuid}/tokens/{foreign.pk}/revoke/").status_code == 404
    assert DeployToken.objects.get(pk=foreign.pk).is_active
    done = client.post(f"/domains/{domain_a.uuid}/tokens/{token.pk}/revoke/", headers=HX)
    assert "wurde widerrufen" in done.content.decode()


# --- Domain anlegen, Mitglieder, Einstellungen ----------------------------------


def test_create_domain(client: Client, admin: Any, db: None) -> None:
    client.force_login(admin)
    assert client.get("/domains/new/").status_code == 200
    response = client.post("/domains/new/", {"hostname": " Neu.Example.DE ", "mode": "approval"})
    assert response.status_code == 302
    domain = Domain.objects.get(hostname="neu.example.de")
    assert domain.mode == "approval"
    assert response["Location"] == f"/domains/{domain.uuid}/"


def test_certificate_switch(client: Client, admin: Any, db: None) -> None:
    """Schon beim Anlegen abschaltbar, denn danach bestellt Caddy sofort."""
    client.force_login(admin)
    form = client.get("/domains/new/").content.decode()
    assert re.search(r'<input[^>]*name="certificate_enabled"[^>]*checked', form)
    client.post("/domains/new/", {"hostname": "umzug.example.de", "mode": "direct"})
    domain = Domain.objects.get(hostname="umzug.example.de")
    assert domain.certificate_enabled is False
    url = f"/domains/{domain.uuid}/settings/"
    assert "Zertifikat aus" in client.get(url).content.decode()
    client.post(url, {"mode": "direct", "certificate_enabled": "on"})
    domain.refresh_from_db()
    assert domain.certificate_enabled is True
    assert "Zertifikat aus" not in client.get(url).content.decode()


@pytest.mark.parametrize("hostname", ["admin.example.net", "kaputt", "neu.example.de"])
def test_create_domain_rejects(client: Client, admin: Any, hostname: str, db: None) -> None:
    Domain.objects.create(hostname="neu.example.de")
    client.force_login(admin)
    before = Domain.objects.count()
    response = client.post("/domains/new/", {"hostname": hostname, "mode": "direct"})
    assert response.status_code == 200
    assert Domain.objects.count() == before


def test_create_domain_requires_admin(client: Client, domain_a: Domain) -> None:
    client.force_login(member(domain_a, can_review=True))
    assert client.get("/domains/new/").status_code == 403
    assert (
        client.post("/domains/new/", {"hostname": "x.example.de", "mode": "direct"}).status_code
        == 403
    )


def test_members_add_update_remove(client: Client, domain_a: Domain, admin: Any) -> None:
    other = User.objects.create_user("bert", password="pw")
    client.force_login(admin)
    url = f"/domains/{domain_a.uuid}/members/"
    assert "bert" in client.get(url).content.decode()
    added = client.post(url, {"user": other.pk, "can_review": "on"}, headers=HX)
    assert "bert wurde hinzugefügt" in added.content.decode()
    membership = DomainMembership.objects.get(user=other, domain=domain_a)
    assert membership.can_review
    assert not membership.can_view_stats
    prefix = f"m{membership.pk}"
    update = client.post(
        f"{url}{membership.pk}/update/", {f"{prefix}-can_view_stats": "on"}, headers=HX
    )
    assert update.status_code == 200
    membership.refresh_from_db()
    assert membership.can_view_stats
    assert not membership.can_review
    # kein zweites Mal hinzufügbar
    again = client.post(url, {"user": other.pk}, headers=HX)
    assert DomainMembership.objects.filter(domain=domain_a).count() == 1
    assert "errorlist" in again.content.decode()
    removed = client.post(f"{url}{membership.pk}/remove/")
    assert removed.status_code == 302
    assert DomainMembership.objects.count() == 0


def test_members_scoped_to_domain(
    client: Client, domain_a: Domain, domain_b: Domain, admin: Any
) -> None:
    other_member = DomainMembership.objects.create(
        user=User.objects.create_user("c", password="x"), domain=domain_b
    )
    client.force_login(admin)
    for action in ("update", "remove"):
        response = client.post(f"/domains/{domain_a.uuid}/members/{other_member.pk}/{action}/")
        assert response.status_code == 404
    assert DomainMembership.objects.filter(pk=other_member.pk).exists()


def test_members_admin_only(client: Client, domain_a: Domain) -> None:
    user = member(domain_a, can_review=True)
    client.force_login(user)
    membership = DomainMembership.objects.get(user=user)
    assert client.get(f"/domains/{domain_a.uuid}/members/").status_code == 403
    assert (
        client.post(f"/domains/{domain_a.uuid}/members/{membership.pk}/remove/").status_code == 403
    )
    assert client.get(f"/domains/{domain_a.uuid}/settings/").status_code == 403
    assert DomainMembership.objects.filter(pk=membership.pk).exists()


def test_settings_change_mode(client: Client, domain_a: Domain, admin: Any) -> None:
    client.force_login(admin)
    url = f"/domains/{domain_a.uuid}/settings/"
    assert client.get(url).status_code == 200
    response = client.post(url, {"mode": "approval"}, headers=HX)
    assert "gespeichert" in response.content.decode()
    domain_a.refresh_from_db()
    assert domain_a.mode == "approval"
    assert client.post(url, {"mode": "direct"}).status_code == 302
    domain_a.refresh_from_db()
    assert domain_a.mode == "direct"
    invalid = client.post(url, {"mode": "kaputt"}, headers=HX)
    assert "errorlist" in invalid.content.decode()


def test_events_show_token_actor(client: Client, domain_a: Domain, admin: Any) -> None:
    upload(domain_a, b"v1")
    assert ReleaseEvent.objects.count() == 1
    client.force_login(admin)
    assert "CI-Token" in client.get(f"/domains/{domain_a.uuid}/").content.decode()
