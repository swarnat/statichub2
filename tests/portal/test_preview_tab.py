"""Portal: Vorschau, Freigabelinks, Freigabe und Verwerfen."""

import io
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from apps.domains.models import DeployToken, Domain, DomainMembership
from apps.previews.access import credentials
from apps.previews.models import ShareLink
from apps.previews.services import create_link, revoke_link
from apps.releases.models import ReleaseEvent, Revision
from apps.releases.services import UploadMeta, accept_upload
from tests.previews.helpers import basic
from tests.releases.helpers import SITE, make_zip

User = get_user_model()
HX = {"HX-Request": "true"}


@pytest.fixture(autouse=True)
def release_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "releases"
    settings.RELEASE_ROOT = root
    settings.MIN_FREE_BYTES = 0
    return root


@pytest.fixture
def domain(db: None) -> Domain:
    return Domain.objects.create(hostname="shop.example.de", mode=Domain.Mode.APPROVAL)


def upload(domain: Domain, html: bytes, absolute: bool = False) -> Revision:
    token, _ = DeployToken.issue(domain, "ci")
    files = {**SITE, "index.html": html}
    if absolute:
        files["index.html"] = (
            b'<link rel="canonical" href="https://shop.example.de/">'
            b'<a href="https://shop.example.de/kontakt/">k</a>'
            b'<script src="https://cdn.example.org/x.js"></script>'
        )
    return accept_upload(token, io.BytesIO(make_zip(files)), UploadMeta()).revision


@pytest.fixture
def reviewer_client(domain: Domain) -> tuple[Client, Any]:
    user = User.objects.create_user("rev", password="x")
    DomainMembership.objects.create(user=user, domain=domain, can_review=True)
    client = Client()
    client.force_login(user)
    return client, user


def url(domain: Domain, suffix: str = "") -> str:
    return f"/domains/{domain.uuid}/preview/{suffix}"


def test_preview_tab_visibility(domain: Domain, reviewer_client: tuple[Client, Any]) -> None:
    client, _ = reviewer_client
    assert "Vorschau und Freigabe" in client.get(f"/domains/{domain.uuid}/").content.decode()
    stats = User.objects.create_user("stats", password="x")
    DomainMembership.objects.create(user=stats, domain=domain, can_view_stats=True)
    other = Client()
    other.force_login(stats)
    assert "Vorschau und Freigabe" not in other.get(f"/domains/{domain.uuid}/").content.decode()
    assert other.get(url(domain)).status_code == 403
    assert other.post(url(domain, "links/"), {"label": "x", "ttl": "1h"}).status_code == 403
    assert other.post(url(domain, "approve/")).status_code == 403
    assert other.post(url(domain, "discard/")).status_code == 403


def test_no_draft_message(domain: Domain, reviewer_client: tuple[Client, Any]) -> None:
    body = reviewer_client[0].get(url(domain)).content.decode()
    assert "keinen Entwurf" in body
    assert domain.draft_hostname in body


def test_draft_panel_and_report(domain: Domain, reviewer_client: tuple[Client, Any]) -> None:
    upload(domain, b"", absolute=True)
    body = reviewer_client[0].get(url(domain)).content.decode()
    assert "Revision 1" in body
    assert "keinen Live-Stand" in body
    assert "führen aus der Vorschau auf die Live-Site" in body
    assert "cdn.example.org" in body
    # Gemeinsame Website einmal nennen, in der Liste genügt der Pfad.
    assert "Alle verweisen auf <code>https://shop.example.de</code>" in body


def test_share_link_flow(domain: Domain, reviewer_client: tuple[Client, Any]) -> None:
    client, _ = reviewer_client
    upload(domain, b"<h1>Draft</h1>")
    response = client.post(url(domain, "links/"), {"label": "Kunde", "ttl": "7d"}, headers=HX)
    body = response.content.decode()
    assert response["Cache-Control"] == "no-store"
    assert "nicht noch einmal angezeigt" in body
    guest_password = body.split('<code class="token">')[1].split("</code>")[0]
    assert guest_password.startswith("pg_")
    again = client.get(url(domain)).content.decode()
    assert guest_password not in again
    assert "Kunde" in again
    visitor = Client(HTTP_AUTHORIZATION=basic(guest_password))
    shown = visitor.get("/", headers={"Host": domain.draft_hostname})
    assert b"<h1>Draft</h1>" in b"".join(shown.streaming_content)  # type: ignore[attr-defined]
    # Widerrufen
    link = ShareLink.objects.get()
    revoked = client.post(url(domain, f"links/{link.pk}/revoke/"), headers=HX)
    assert "wurde widerrufen" in revoked.content.decode()
    assert visitor.get("/", headers={"Host": domain.draft_hostname}).status_code == 401


def test_share_link_validation(domain: Domain, reviewer_client: tuple[Client, Any]) -> None:
    client, _ = reviewer_client
    upload(domain, b"x")
    invalid = client.post(url(domain, "links/"), {"label": "", "ttl": "99"}, headers=HX)
    assert "errorlist" in invalid.content.decode()
    assert ShareLink.objects.count() == 0


def test_unlimited_share_link_without_draft(
    domain: Domain, reviewer_client: tuple[Client, Any]
) -> None:
    client, _ = reviewer_client
    form = client.get(url(domain)).content.decode()
    assert "Unbegrenzt" in form
    body = client.post(
        url(domain, "links/"), {"label": "Kunde", "ttl": "unlimited"}, headers=HX
    ).content.decode()
    assert "nicht noch einmal angezeigt" in body
    assert f"https://{domain.draft_hostname}/" in body
    assert "Unbegrenzt gültig" in body
    assert ShareLink.objects.get().expires_at is None


def test_valid_links_stay_listed_and_revocable(
    domain: Domain, reviewer_client: tuple[Client, Any]
) -> None:
    client, user = reviewer_client
    oldest, _ = create_link(user, domain, "Ältester Zugang", None)
    for number in range(25):
        link, _ = create_link(user, domain, f"Beendet {number}", None)
        revoke_link(user, domain, link)
    body = client.get(url(domain)).content.decode()
    assert "Ältester Zugang" in body
    assert url(domain, f"links/{oldest.pk}/revoke/") in body
    assert body.count('<span class="muted">widerrufen</span>') == 20


def test_revoke_foreign_link_not_found(domain: Domain, reviewer_client: tuple[Client, Any]) -> None:
    client, user = reviewer_client
    other = Domain.objects.create(hostname="b.example.de", mode=Domain.Mode.APPROVAL)
    DomainMembership.objects.create(user=user, domain=other, can_review=True)
    upload(other, b"x")
    link, _ = create_link(user, other, "x", timedelta(hours=1))
    assert client.post(url(domain, f"links/{link.pk}/revoke/")).status_code == 404


def test_approve_via_portal(domain: Domain, reviewer_client: tuple[Client, Any]) -> None:
    client, _ = reviewer_client
    draft = upload(domain, b"v1")
    page = client.get(url(domain)).content.decode()
    assert f'name="draft" value="{draft.uuid}"' in page
    response = client.post(
        url(domain, "approve/"), {"draft": str(draft.uuid), "baseline": ""}, headers=HX
    )
    assert "freigegeben und ist jetzt live" in response.content.decode()
    domain.refresh_from_db()
    assert domain.live_revision == draft
    assert domain.draft_revision is None


def test_approve_stale_draft_shows_error(
    domain: Domain, reviewer_client: tuple[Client, Any]
) -> None:
    client, _ = reviewer_client
    old = upload(domain, b"v1")
    upload(domain, b"v2")
    response = client.post(
        url(domain, "approve/"), {"draft": str(old.uuid), "baseline": ""}, headers=HX
    )
    assert "ersetzt" in response.content.decode()
    domain.refresh_from_db()
    assert domain.live_revision is None


def test_approve_bad_input(domain: Domain, reviewer_client: tuple[Client, Any]) -> None:
    client, _ = reviewer_client
    draft = upload(domain, b"v1")
    for data in ({"draft": "kein-uuid"}, {}, {"draft": str(draft.uuid), "baseline": "xx"}):
        response = client.post(url(domain, "approve/"), data, headers=HX)
        assert "unbekannt" in response.content.decode()
    other = Domain.objects.create(hostname="b.example.de")
    foreign = upload(other, b"x") if False else None  # noqa: F841
    domain.refresh_from_db()
    assert domain.live_revision is None


def test_discard_via_portal_and_state_label(
    domain: Domain, reviewer_client: tuple[Client, Any]
) -> None:
    client, _ = reviewer_client
    draft = upload(domain, b"v1")
    response = client.post(url(domain, "discard/"), {"draft": str(draft.uuid)}, headers=HX)
    assert "wurde verworfen" in response.content.decode()
    history = client.get(f"/domains/{domain.uuid}/").content.decode()
    assert "verworfen" in history
    assert ReleaseEvent.objects.filter(action=ReleaseEvent.Action.DISCARDED).count() == 1
    assert (
        "unbekannt"
        in client.post(url(domain, "discard/"), {"draft": "x"}, headers=HX).content.decode()
    )
    again = client.post(url(domain, "discard/"), {"draft": str(draft.uuid)}, headers=HX)
    assert "keinen aktiven Entwurf" in again.content.decode()


def test_plain_post_redirects(domain: Domain, reviewer_client: tuple[Client, Any]) -> None:
    client, _ = reviewer_client
    draft = upload(domain, b"v1")
    response = client.post(url(domain, "discard/"), {"draft": str(draft.uuid)})
    assert response.status_code == 302


def test_preview_credentials_only_for_reviewers(
    domain: Domain, reviewer_client: tuple[Client, Any]
) -> None:
    upload(domain, b"draft")
    domain.refresh_from_db()
    password = credentials(domain).password
    address = f"/domains/{domain.uuid}/"
    for tab in (address, url(domain)):
        response = reviewer_client[0].get(tab)
        assert response["Cache-Control"] == "no-store"
        assert password in response.content.decode()
        assert f"https://{domain.draft_hostname}/" in response.content.decode()
    user = User.objects.create_user("reader")
    DomainMembership.objects.create(user=user, domain=domain, can_view_stats=True)
    visitor = Client()
    visitor.force_login(user)
    assert password not in visitor.get(address).content.decode()


def test_old_report_keeps_distinct_canonical_targets(
    domain: Domain, reviewer_client: tuple[Client, Any]
) -> None:
    report = upload(domain, b"", absolute=True).report
    entry = report.data["canonical"][0]
    report.data["canonical"].extend(
        [entry, dict(entry, page="/a/"), dict(entry, url="https://other.example/")]
    )
    report.save()
    html = reviewer_client[0].get(url(domain)).content.decode()
    compact = re.sub(r"\s*\n\s*", "", html)
    for page, target, count in (
        ("/", "https://shop.example.de/", 1),
        ("/a/", "https://shop.example.de/", 1),
        ("/", "https://other.example/", 1),
    ):
        row = (
            f'<th scope="row"><code>{page}</code></th><td class="muted"><code>{target}</code></td>'
        )
        assert compact.count(row) == count
    assert "Alle verweisen auf" not in html


def test_renew_preview_password(domain: Domain, reviewer_client: tuple[Client, Any]) -> None:
    client, user = reviewer_client
    other = Domain.objects.create(hostname="b.example.de", mode=Domain.Mode.APPROVAL)
    other_password = credentials(other).password
    upload(domain, b"draft")
    _, guest = create_link(user, domain, "Kunde", None)
    old = credentials(domain)
    assert url(domain, "password/renew/") in client.get(url(domain)).content.decode()

    response = client.post(url(domain, "password/renew/"), headers=HX)
    body = response.content.decode()
    domain.refresh_from_db()
    new = credentials(domain)
    assert new.password != old.password
    assert new.password in body
    assert old.password not in body
    assert "wurde erneuert" in body
    assert response["Cache-Control"] == "no-store"

    def status(password: str, username: str) -> int:
        visitor = Client(HTTP_AUTHORIZATION=basic(password, username))
        return visitor.get("/", headers={"Host": domain.draft_hostname}).status_code

    assert status(old.password, old.username) == 401
    assert status(new.password, new.username) == 200
    assert status(guest, "guest") == 200
    other.refresh_from_db()
    assert credentials(other).password == other_password


def test_renew_preview_password_requires_review_right(domain: Domain) -> None:
    user = User.objects.create_user("stats", password="x")
    client = Client()
    client.force_login(user)
    assert client.post(url(domain, "password/renew/")).status_code == 404
    DomainMembership.objects.create(user=user, domain=domain, can_view_stats=True)
    assert client.post(url(domain, "password/renew/")).status_code == 403
    domain.refresh_from_db()
    assert domain.preview_password_version == 1
    admin = User.objects.create_superuser("root", password="x")
    client.force_login(admin)
    assert client.get(url(domain, "password/renew/")).status_code == 405
    assert client.post(url(domain, "password/renew/")).status_code == 302


def test_live_address_appears_after_approval(
    domain: Domain, reviewer_client: tuple[Client, Any]
) -> None:
    client, _ = reviewer_client
    draft = upload(domain, b"<h1>Live</h1>")
    assert "Live-Stand öffnen" not in client.get(url(domain)).content.decode()
    approved = client.post(
        url(domain, "approve/"), {"draft": str(draft.uuid), "baseline": ""}, headers=HX
    )
    # Schon die Antwort auf die Freigabe nennt den neuen Stand, nicht erst das nächste Laden.
    for response in (approved, client.get(url(domain))):
        body = response.content.decode()
        assert f'href="https://{domain.live_preview_hostname}/"' in body
        assert "Live-Stand öffnen" in body
        assert "Vorschau öffnen" not in body
        assert credentials(domain).password in body
        assert response["Cache-Control"] == "no-store"
    revisions = client.get(f"/domains/{domain.uuid}/").content.decode()
    assert credentials(domain).password not in revisions
