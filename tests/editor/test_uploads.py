"""Uploadordner aus dem Repository und asynchroner Upload im Portal."""

from collections.abc import Iterator
from threading import Event
from unittest.mock import Mock

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import Page, expect, sync_playwright

from apps.domains.models import DomainMembership
from apps.editor import agent, folders, git, media, memory, submodules, worker
from apps.editor.models import (
    EditDraft,
    EditMedia,
    EditRun,
    ImageRequest,
    RepositoryCheck,
    SourceRepository,
)
from apps.portal import editor_views
from tests.editor.browser_coverage import portal_coverage
from tests.editor.test_media import pdf, picture

HX = {"HTTP_HX_REQUEST": "true"}
CONFIG = """
folders:
  - title: Bilder für Inhaltsseiten
    path: assets/images
  - title: Dokumente
    path: static/downloads/
""".encode()
FOLDERS = [
    {"title": "Bilder für Inhaltsseiten", "path": "assets/images"},
    {"title": "Dokumente", "path": "/downloads"},
]


def one(path: object, title: object = "Test") -> bytes:
    return str({"folders": [{"title": title, "path": path}]}).encode()


def test_folder_file():
    assert folders.parse(CONFIG, "hugo") == FOLDERS
    assert folders.parse(one("images/team"), "static")[0]["path"] == "/images/team"
    assert folders.parse(one("public/pdf"), "templates")[0]["path"] == "/pdf"
    # Nur bei Hugo ist assets/ kein öffentlicher Ordner.
    assert folders.parse(one("assets/images"), "static")[0]["path"] == "/assets/images"


@pytest.mark.parametrize(
    ("data", "kind", "message"),
    [
        (b"[", "static", "YAML"),
        (b"\xff\xfe\x00", "static", "YAML"),
        (b"[]", "static", "folders"),
        (b"folders: []", "static", "folders"),
        (b"folders: [images]", "static", "title"),
        (b"folders: [{title: A, path: images, url: x}]", "static", "title"),
        (one(12), "static", "Text"),
        (one("images", " "), "static", "Titel"),
        (one("images", "x" * 81), "static", "Titel"),
        (one("downloads"), "hugo", "unterhalb von static/ oder assets/"),
        (one("static"), "hugo", "unterhalb"),
        (one("static/assets/images"), "hugo", "verwechselbar"),
        (one("static/assets"), "hugo", "verwechselbar"),
        (one("images"), "templates", "unterhalb von public/"),
        (one("../images"), "static", "ungültig"),
        (one("/images"), "static", "ungültig"),
        (one("static/../layouts"), "hugo", "ungültig"),
        (one("assets/.git"), "hugo", "ungültig"),
        (one("bilder/übersicht"), "static", "ungültig"),
        (one("a/" * 60), "static", "ungültig"),
        (one(""), "static", "ungültig"),
        (one("api/files"), "static", "gesperrt"),
        (one("assets/private"), "hugo", "gesperrt"),
        (b"folders: [{title: A, path: a}, {title: B, path: a/}]", "static", "mehrfach"),
    ],
)
def test_invalid_folder_file(data, kind, message):
    with pytest.raises(folders.FolderError, match=message):
        folders.parse(data, kind)


def tree(files: dict[str, bytes]) -> Iterator[dict[str, str]]:
    return iter(
        {"path": name, "type": "blob", "mode": "100644", "id": submodules.blob_oid(data)}
        for name, data in files.items()
    )


def test_inventory_uses_folder_file(site, monkeypatch):
    files = {
        "hugo.toml": b"",
        "content/_index.md": b"",
        "assets/images/old.png": b"old",
        "static/downloads/plan.pdf": b"plan",
        folders.CONFIG_FILE: CONFIG,
        ".statichub/other.yaml": b"",
    }
    inventory = git._inventory("f" * 40, tree(files), "")
    assert folders.CONFIG_FILE not in inventory.blobs
    assert inventory.media_paths == ["assets/images/old.png", "/downloads/plan.pdf"]
    reader = Mock(spec=git.GitReader)
    reader._blob.return_value = CONFIG
    assert git.GitReader.upload_folders(reader, inventory) == FOLDERS
    reader._blob.assert_called_once_with(inventory.upload_config, folders.MAX_CONFIG)
    reader._blob.return_value = b"folders: 1"
    with pytest.raises(git.GitError, match=r"\.statichub/uploads\.yaml: Unter"):
        git.GitReader.upload_folders(reader, inventory)
    assert inventory.git_files({"assets/images/new.png": b"a", "downloads/new.pdf": b"b"}) == {
        "assets/images/new.png": b"a",
        "static/downloads/new.pdf": b"b",
    }
    for path in ("assets/images/old.png", "downloads/plan.pdf"):
        with pytest.raises(git.GitError, match="existiert bereits"):
            inventory.git_files({path: b"overwrite"})
    del files[folders.CONFIG_FILE]
    assert git.GitReader.upload_folders(reader, git._inventory("f" * 40, tree(files), "")) == []


def test_theme_and_binary_folders_in_analysis():
    files = {"README.md": b"", "assets/images/a.jpg": b"", "assets/images/b.jpg": b""}
    inventory = git.Inventory("f" * 40, dict.fromkeys(files, "a" * 40), {})
    themes = {
        "themes/hub/layouts/shortcodes/card.html": b"<div>{{ .Get 0 }}</div>",
        "themes/hub/layouts/bad.html": b"\xff",
    }
    reader = Mock()
    explorer = memory.Explorer(reader, inventory, themes)
    assert explorer.listing("", 0)["data"] == ["README.md", "assets/", "themes/"]
    assert explorer.listing("assets/images", 0)["other_files"] == {".jpg": 2}
    assert ".Get 0" in explorer.read("themes/hub/layouts/shortcodes/card.html", 0)["data"]
    assert "error" in explorer.read("themes/hub/layouts/bad.html", 0)
    reader.analysis_text.assert_not_called()


def test_theme_update_changes_fingerprint(site):
    plain = git.Inventory("f" * 40, {}, {}, kind="hugo")
    first = git.Inventory("f" * 40, {}, {}, kind="hugo", submodules={"themes/hub": "a" * 40})
    second = git.Inventory("f" * 40, {}, {}, kind="hugo", submodules={"themes/hub": "b" * 40})
    assert len({memory.fingerprint(site, item) for item in (plain, first, second)}) == 3


def upload_url(site: SourceRepository, kind: str = "media") -> str:
    return reverse("portal:editor_upload", args=[site.domain.uuid, kind])


def test_upload_without_saving(client, site, data):
    RepositoryCheck.objects.update(project_type="hugo", upload_folders=FOLDERS)
    editor = reverse("portal:editor", args=[site.domain.uuid])
    page = client.get(editor).content.decode()
    assert "Bilder für Inhaltsseiten · assets/images" in page
    form = {**data, "instruction": "", "folder": "/downloads"}
    result = client.post(
        upload_url(site), {**form, "media": SimpleUploadedFile("Plan.pdf", pdf())}, **HX
    )
    html = result.content.decode()
    assert result["Cache-Control"] == "no-store"
    draft = EditDraft.objects.get()
    document = draft.media.get()
    assert document.path.startswith("/downloads/plan-")
    # Neuer Entwurf: Version und Verwerfen-Knopf folgen, der gewählte Ordner bleibt stehen.
    assert draft.updated.isoformat() in html
    assert 'id="editor-discard" hx-swap-oob' in html
    assert '<option value="/downloads" selected>' in html
    assert "wird geprüft" in html
    status = reverse("portal:editor_upload_status", args=[site.domain.uuid, "media", document.pk])
    assert "hx-get" in client.get(status).content.decode()
    assert worker.run_next_job()
    assert "hx-get" not in client.get(status).content.decode()

    picture_file = SimpleUploadedFile("Haus.png", picture())
    form |= {"folder": "assets/images", f"description_{document.pk}": "Lageplan"}
    form["version"] = draft.updated.isoformat()
    result = client.post(upload_url(site), {**form, "media": picture_file}, **HX)
    assert "Lageplan" in result.content.decode()
    version = draft.updated
    draft.refresh_from_db()
    assert draft.updated > version
    assert draft.updated.isoformat() in result.content.decode()
    assert worker.run_next_job()
    first, second = media.list_media(draft)
    assert first["url"] == document.path
    assert second["resource"].startswith("images/haus-")
    assert "url" not in second

    data["version"] = draft.updated.isoformat()
    assert client.post(editor, {**data, "action": "start"}).status_code == 302
    assert EditRun.objects.exists()
    blocked = client.post(upload_url(site), {"remove_media": document.pk}, **HX)
    assert "laufende Bearbeitung" in blocked.content.decode()
    assert draft.media.count() == 2


def test_second_window(client, site, data):
    """Ein veraltetes Fenster ändert und verwirft keine neueren Dateien."""
    client.post(upload_url(site), {"media": SimpleUploadedFile("a.pdf", pdf())}, **HX)
    draft = EditDraft.objects.get()
    old = draft.updated.isoformat()
    form = {"media": SimpleUploadedFile("b.png", picture()), "version": old}
    client.post(upload_url(site), form, **HX)
    item = draft.media.first()
    assert item
    for version in (old, ""):
        form = {"version": version, "remove_media": str(item.pk)}
        html = client.post(upload_url(site), form, **HX).content.decode()
        assert "anderen Fenster" in html
        assert "hx-swap-oob" not in html
    client.post(
        reverse("portal:editor", args=[site.domain.uuid]), {"action": "discard", "version": old}
    )
    assert draft.media.count() == 2
    draft.refresh_from_db()
    ImageRequest.objects.create(
        draft=draft, version=draft.updated, profile_id=1, endpoint="", model="m", prompt="p"
    )
    form = {"version": draft.updated.isoformat(), "remove_media": str(item.pk)}
    assert "Bildanfrage abwarten" in client.post(upload_url(site), form, **HX).content.decode()
    assert draft.media.count() == 2


def test_upload_errors(client, site, data):
    RepositoryCheck.objects.update(upload_folders=FOLDERS)
    file = SimpleUploadedFile("a.pdf", pdf())
    for folder in ("/media", "layouts", "../x"):
        result = client.post(upload_url(site), {"media": file, "folder": folder}, **HX)
        assert "angebotenen Ordner" in result.content.decode()
    assert not EditDraft.objects.exists()
    assert client.post(upload_url(site), {"folder": "x", "media": file}).status_code == 302
    assert client.post(upload_url(site, "other"), {}).status_code == 404
    assert client.get(upload_url(site)).status_code == 405
    RepositoryCheck.objects.update(commit="")
    assert "Seitenliste fehlt" in client.post(upload_url(site), {}, **HX).content.decode()


def test_upload_permissions(client, site, data):
    client.post(upload_url(site), {"media": SimpleUploadedFile("a.png", picture())}, **HX)
    item = EditMedia.objects.get()
    status = reverse("portal:editor_upload_status", args=[site.domain.uuid, "media", item.pk])
    other = User.objects.create_user("other")
    membership = DomainMembership.objects.create(
        domain=site.domain, user=other, can_edit_source=True
    )
    client.force_login(other)
    assert client.get(status).status_code == 404
    # Eine fremde Datei bleibt auch bei bekannter Nummer erhalten.
    client.post(upload_url(site), {"remove_media": item.pk}, **HX)
    assert EditMedia.objects.filter(pk=item.pk).exists()
    assert client.get(status).status_code == 404
    membership.can_edit_source = False
    membership.save()
    assert client.get(status).status_code == 403
    assert client.post(upload_url(site), {}, **HX).status_code == 403
    client.force_login(item.draft.author)
    site.enabled = False
    site.save()
    assert client.get(status).status_code == 404
    assert client.post(upload_url(site), {}, **HX).status_code == 404


def test_upload_size_limit(client, site, data, settings):
    settings.EDITOR_MEDIA_TOTAL_BYTES = 1024
    big = SimpleUploadedFile("test.png", b"x" * 1100000)
    assert client.post(upload_url(site), {"media": big}, **HX).status_code == 413
    assert not EditMedia.objects.exists()


def test_reference_upload(client, site, data):
    site.text_profile.supports_vision = True
    site.text_profile.save()
    url = upload_url(site, "references")
    files = [SimpleUploadedFile(f"{n}.png", picture()) for n in (1, 2)]
    html = client.post(url, {"references": files}, **HX).content.decode()
    assert "Bild 2 · 2.png" in html
    draft = EditDraft.objects.get()
    second = draft.references.latest("pk")
    status = reverse(
        "portal:editor_upload_status", args=[site.domain.uuid, "references", second.pk]
    )
    assert "Bild 2 · 2.png" in client.get(status).content.decode()
    form = {"remove_reference": second.pk, "version": draft.updated.isoformat()}
    html = client.post(url, form, **HX).content.decode()
    assert "2.png" not in html


def test_run_waits_for_media_check(client, site, data):
    editor = reverse("portal:editor", args=[site.domain.uuid])
    file = SimpleUploadedFile("a.png", picture())
    client.post(editor, {**data, "media": file, "action": "start"})
    assert agent._claim_run() is None
    EditMedia.objects.update(finished="2026-01-01T00:00:00Z")
    assert agent._claim_run()


def _edit_during_upload(
    page: Page, first: int, second: int, posted: Event, release: Event, new_description: str
) -> None:
    description = page.locator(f"#desc-{first}")
    untouched = page.locator(f"#desc-{second}")
    instruction = page.get_by_label("Was möchtest du ändern?")
    expect(description).to_have_value("Vorher")
    # Der Server normalisiert bereits abgeschickte Werte.
    untouched.fill("  Normalisiert  ")
    old_version = page.locator("#id_version").input_value()
    try:
        page.locator("#editor-files").set_input_files(
            {"name": "drittes.png", "mimeType": "image/png", "buffer": picture()}
        )
        assert posted.wait(10)
        instruction.fill("Auftrag ergänzt")
        description.fill(new_description)
        if new_description:
            description.press("Home")
        else:
            instruction.focus()
    finally:
        release.set()
    expect(page.get_by_text("drittes.png", exact=True)).to_be_visible()
    expect(page.locator("#id_version")).not_to_have_value(old_version)
    expect(description).to_have_value(new_description)
    if new_description:
        expect(description).to_be_focused()
        assert description.evaluate("input => input.selectionStart") == 0
    else:
        expect(instruction).to_be_focused()
    expect(untouched).to_have_value("Normalisiert")
    expect(instruction).to_have_value("Auftrag ergänzt")
    expect(page.locator("#editor-media:not(.htmx-added)")).to_be_visible()
    page.get_by_role("button", name="Für später speichern").click()
    expect(page.locator(".messages")).to_contain_text("Entwurf gespeichert")


@pytest.mark.browser
@pytest.mark.parametrize("new_description", ["Vorher Nachtrag", ""])
def test_description_changed_during_upload(
    live_server, client, site, data, monkeypatch, settings, new_description
):
    """Eingaben nach dem POST bleiben beim HTMX-Fragmentwechsel bis zum Speichern erhalten."""
    editor = reverse("portal:editor", args=[site.domain.uuid])
    uploads = [SimpleUploadedFile(name, picture()) for name in ("vorher.png", "zweites.png")]
    assert client.post(editor, {**data, "media": uploads}).status_code == 302
    draft = EditDraft.objects.get()
    first, second = draft.media.order_by("pk")
    draft.media.update(description="Vorher", finished=timezone.now(), width=32, height=24)

    posted, release = Event(), Event()
    store = editor_views._store

    def delayed_store(request, domain):
        version = store(request, domain)
        posted.set()
        assert release.wait(15)
        return version

    monkeypatch.setattr(editor_views, "_store", delayed_store)
    settings.ADMIN_HOST = "localhost"
    base = live_server.url
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.context.add_cookies(
            [{"name": "sessionid", "value": client.cookies["sessionid"].value, "url": base}]
        )
        with portal_coverage(
            page, "upload-edit" if new_description else "upload-clear", "upload.js"
        ):
            page.goto(f"{base}{editor}")
            _edit_during_upload(page, first.pk, second.pk, posted, release, new_description)
        page.reload()
        expect(page.locator(f"#desc-{first.pk}")).to_have_value(new_description)
        expect(page.get_by_text("drittes.png", exact=True)).to_be_visible()
        browser.close()

    first.refresh_from_db()
    second.refresh_from_db()
    assert first.description == new_description
    assert second.description == "Normalisiert"
    assert draft.media.count() == 3
