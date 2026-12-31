"""Auftragsentwürfe im Portal, getrennt nach Person und Domain."""

from io import BytesIO

import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from PIL import Image
from playwright.sync_api import Page, expect, sync_playwright

from apps.domains.models import DomainMembership
from apps.editor.models import EditDraft, RepositoryCheck


def test_visibility(client, site):
    url = reverse("portal:editor", args=[site.domain.uuid])
    tab = reverse("portal:revisions", args=[site.domain.uuid])
    assert "KI-Editor" in client.get(tab).content.decode()
    assert "nicht verfügbar" in client.get(url).content.decode()
    RepositoryCheck.objects.create(repository=site)
    assert "wird eingelesen" in client.get(url).content.decode()
    site.enabled = False
    site.save()
    assert "KI-Editor" not in client.get(tab).content.decode()
    assert client.get(url).status_code == 404
    site.enabled = True
    site.save()
    DomainMembership.objects.update(can_publish_source=True, can_edit_source=False)
    assert client.get(url).status_code == 403
    assert client.post(url, {}).status_code == 403
    DomainMembership.objects.all().delete()
    assert client.get(url).status_code == 404


def test_private_draft(client, site, data):
    url = reverse("portal:editor", args=[site.domain.uuid])
    response = client.get(url)
    assert response["Cache-Control"] == "no-store"
    assert '<option value="/contact/">' in response.content.decode()
    assert client.post(url, data).status_code == 302
    draft = EditDraft.objects.get()
    assert draft.path == "/contact/"
    assert draft.commit == "f" * 40
    assert "Unterseite" in str(draft)
    html = client.get(url, HTTP_HX_REQUEST="true").content.decode()
    assert "<html" not in html
    assert data["instruction"] in html
    assert "Bitte neu laden" in client.post(url, data).content.decode()
    other = User.objects.create_user("other")
    DomainMembership.objects.create(domain=site.domain, user=other, can_edit_source=True)
    client.force_login(other)
    assert data["instruction"] not in client.get(url).content.decode()
    client.force_login(draft.author)
    updated = {
        **data,
        "version": draft.updated.isoformat(),
        "scope": "site",
        "instruction": "Footer",
    }
    result = client.post(url, updated, HTTP_HX_REQUEST="true")
    assert "Entwurf gespeichert" in result.content.decode()
    draft.refresh_from_db()
    assert draft.path == ""
    assert draft.instruction == "Footer"
    client.post(url, {**updated, "action": "discard"})
    assert EditDraft.objects.exists()
    client.post(url, {"action": "discard", "version": draft.updated.isoformat()})
    assert not EditDraft.objects.exists()


@pytest.mark.parametrize(
    ("scope", "path"),
    [
        ("new", "/api/status/"),
        ("new", "/contact/"),
        ("new", "/media/photo/"),
        ("new", "/../file.html"),
        ("new", "/a/index.html"),
        ("new", "/"),
        ("new", "other"),
        ("page", "/unknown/"),
        ("page", ""),
        ("bad", "/"),
    ],
)
def test_bad_path(client, site, data, scope, path):
    url = reverse("portal:editor", args=[site.domain.uuid])
    result = client.post(url, {**data, "scope": scope, "path": path, "title": "Test"})
    assert result.status_code == 200
    assert not EditDraft.objects.exists()


def test_create_page(client, site, data):
    url = reverse("portal:editor", args=[site.domain.uuid])
    data.update(scope="new", path="/team/")
    assert "Seitentitel" in client.post(url, data).content.decode()
    assert client.post(url, {**data, "title": "Team"}).status_code == 302
    assert EditDraft.objects.get().title == "Team"
    RepositoryCheck.objects.update(commit="a" * 40)
    assert "inzwischen aktualisiert" in client.get(url).content.decode()


def _upload_in_background(page: Page, image: bytes) -> None:
    # Ohne Speichern hochgeladen, die übrigen Eingaben bleiben stehen.
    expect(page.get_by_text("Datei wird geprüft")).to_be_visible()
    expect(page.get_by_label("Titel der neuen Unterseite")).to_have_value("Team")
    # HTMX bindet das ausgetauschte Feld erst kurz nach dem Einfügen.
    ready = page.locator("#editor-media:not(.htmx-added)")
    expect(ready).to_be_visible()
    page.get_by_label("Dateien hinzufügen").set_input_files(
        {"name": "raus.png", "mimeType": "image/png", "buffer": image + b"x"}
    )
    remove = page.get_by_role("button", name="raus.png entfernen")
    expect(remove).to_be_visible()
    expect(ready).to_be_visible()
    remove.click()
    expect(page.get_by_text("raus.png")).to_have_count(0)
    expect(ready).to_be_visible()
    page.get_by_label("Dateien hinzufügen").set_input_files(
        {"name": "falsch.svg", "mimeType": "image/svg+xml", "buffer": b"<svg/>"}
    )
    expect(page.locator("#editor-media [data-upload-status]")).to_contain_text(
        "falsch.svg: Erlaubt sind"
    )
    expect(ready).to_be_visible()
    page.route("**/editor/upload/media/", lambda route: route.abort())
    page.get_by_label("Dateien hinzufügen").set_input_files(
        {"name": "weg.png", "mimeType": "image/png", "buffer": image}
    )
    expect(page.locator("#editor-media [data-upload-status]")).to_contain_text(
        "Upload fehlgeschlagen"
    )
    page.unroute("**/editor/upload/media/")


@pytest.mark.browser
@pytest.mark.parametrize("javascript", [True, False])
def test_browser_draft(live_server, client, site, data, javascript):
    host = "admin.example.net"
    base = f"http://{host}:{live_server.thread.port}"
    picture = BytesIO()
    Image.new("RGB", (10, 10)).save(picture, "PNG")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=[f"--host-resolver-rules=MAP {host} 127.0.0.1"])
        page = browser.new_page(
            java_script_enabled=javascript, viewport={"width": 390, "height": 844}
        )
        page.context.add_cookies(
            [{"name": "sessionid", "value": client.cookies["sessionid"].value, "url": base}]
        )
        page.goto(f"{base}/domains/{site.domain.uuid}/")
        page.get_by_role("link", name="KI-Editor").click()
        expect(page.get_by_role("heading", name="KI-Editor")).to_be_visible()
        if javascript:
            page.evaluate("window.marker = 'edit'")
        title = page.get_by_label("Titel der neuen Unterseite")
        expect(title).to_be_hidden()
        page.get_by_label("Keine Einschränkung").check()
        expect(title).to_be_hidden()
        expect(page.get_by_label("URL-Pfad")).to_be_hidden()
        page.get_by_label("Neue Unterseite", exact=True).check()
        expect(title).to_be_visible()
        expect(page.get_by_label("Welche Stelle?")).to_be_hidden()
        page.get_by_label("URL-Pfad").fill("/team/")
        page.get_by_label("Titel der neuen Unterseite").fill("Team")
        page.get_by_label("Was möchtest du ändern?").fill("Unser Team vorstellen")
        page.get_by_label("Dateien hinzufügen").set_input_files(
            {"name": "team.png", "mimeType": "image/png", "buffer": picture.getvalue()}
        )
        if javascript:
            _upload_in_background(page, picture.getvalue())
        page.get_by_role("button", name="Für später speichern").click()
        expect(page.locator(".messages")).to_contain_text("Entwurf gespeichert")
        if javascript:
            assert page.evaluate("window.marker") == "edit"
        expect(page.get_by_text("team.png", exact=True)).to_be_visible()
        page.reload()
        expect(page.get_by_label("URL-Pfad")).to_have_value("/team/")
        page.once("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Entwurf verwerfen").click()
        expect(page.locator(".messages")).to_contain_text("Auftragsentwurf verworfen")
        browser.close()
    assert not EditDraft.objects.exists()
