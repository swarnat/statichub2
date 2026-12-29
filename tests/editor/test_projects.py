"""Echte Hugo-Ausgabe, projektgebundene Analyse und isolierte Bearbeitung."""

import json
from unittest.mock import Mock

import pytest
from django.urls import reverse

from apps.editor import git, hugo, memory, review, text_api, worker
from apps.editor.harness import HarnessError, restore
from apps.editor.models import EditReview, EditRun, RepositoryCheck, SourceRepository
from apps.functions.crypto import encrypt, generate_key
from tests.editor.test_harness import call
from tests.editor.test_live import ENDPOINT, MODEL

ROOM = "content/rooms/double.md"
URL = "/zimmer/doppelzimmer/"
HOTEL = {
    "hugo.toml": b'baseURL="https://hotel.example.org/"',
    ROOM: b"---\ntitle: Doppelzimmer\nurl: /zimmer/doppelzimmer/\n---\nMit Balkon.",
    "content/hidden.md": b"---\ndraft: true\n---\nTest",
    "layouts/_default/single.html": b"<html><title>{{ .Title }}</title><body>{{ .Content }}</body></html>",
    "static/media/map.pdf": b"map",
}
NOTES = "Hotel pages live in content/rooms."


@pytest.fixture
def project(site, settings, monkeypatch, hugo_socket):
    settings.SECRETS_KEY = generate_key()
    site.ciphertext = encrypt("test-token")
    site.instructions = "Preserve room names."
    site.save()
    files = HOTEL | {
        "data/secrets.json": b"hidden",
        ".github/workflows/test.yml": b"hidden",
        "public/index.html": b"old",
    }

    def entries(self):
        tree = [
            {"path": path, "type": "blob", "mode": "100644", "sha": f"{n:040x}"}
            for n, path in enumerate(files)
        ]
        return git._inventory("f" * 40, iter(tree), "", self.kind)

    def blob(self, oid, limit):
        return list(files.values())[int(oid, 16)]

    monkeypatch.setattr(git.GitReader, "_inventory", entries)
    monkeypatch.setattr(git.GitReader, "_blob", blob)
    return files


def queue(*, analyze: bool = False) -> RepositoryCheck:
    worker.enqueue_checks(SourceRepository.objects.all(), analyze=analyze)
    assert worker.run_next_job()
    return RepositoryCheck.objects.get()


@pytest.mark.browser
def test_hotel(site, project, admin_client, client, socket_path, browser_socket, monkeypatch):
    request = Mock(return_value=json.dumps({"choices": [{"message": {"content": NOTES}}]}).encode())
    monkeypatch.setattr(text_api, "request", request)
    url = reverse("admin:editor_sourcerepository_changelist")
    assert (
        admin_client.post(
            url, {"action": "analyze_project", "_selected_action": [site.pk]}
        ).status_code
        == 302
    )
    assert worker.run_next_job()
    site.refresh_from_db()
    probe = site.probe
    assert not probe.error, probe.error
    assert probe.pages == {URL: ROOM}
    assert probe.media_paths == ["/media/map.pdf"]
    assert site.memory == NOTES
    assert site.memory_commit == probe.commit
    body = request.call_args.args[1].decode()
    for name in ("test-token", "secrets.json", "workflows", "public/index.html"):
        assert name not in body
    assert ROOM in body
    calls = Mock(
        side_effect=[
            ([call("read_file", path=ROOM)], 1),
            ([call("replace_text", path=ROOM, old="Mit Balkon.", new="Mit Seeblick.")], 1),
            ([call("finish", summary="Beschreibung aktualisiert.")], 1),
        ]
    )
    monkeypatch.setattr(text_api, "complete", calls)
    url = reverse("portal:editor", args=[site.domain.uuid])
    client.post(
        url,
        {
            "scope": "page",
            "path": URL,
            "instruction": "Balkon durch Seeblick ersetzen.",
            "inventory": probe.pk,
            "action": "start",
        },
    )
    assert worker.run_next_job()
    run = EditRun.objects.get()
    assert run.state == "ready", run.error
    assert run.target == ROOM
    task = json.loads(calls.call_args_list[0].args[1][1]["content"])
    assert task["repository_memory"] == NOTES
    assert task["project_instructions"] == site.instructions
    assert task["writable"] == [ROOM]
    assert worker.run_next_job()
    report = EditReview.objects.get()
    assert report.finished
    assert not report.error, report.error
    assert report.shots.filter(url=URL, pixels__gt=0).count() == 2
    run.suggestions.update(changes={ROOM: "---\nurl: /other/\n---\nMoved."})
    with pytest.raises(HarnessError, match="Pfade"):
        review.sites(EditReview.objects.get())


def test_failed_proposal_corrected_only_once(site, project, client, socket_path, monkeypatch):
    probe = queue()
    url = reverse("portal:editor", args=[site.domain.uuid])
    client.post(
        url,
        {
            "scope": "page",
            "path": URL,
            "instruction": "Test",
            "inventory": probe.pk,
            "action": "start",
        },
    )
    calls = Mock(
        side_effect=[
            ([call("read_file", path=ROOM)], 1),
            ([call("replace_text", path=ROOM, old="title:", new="title: [")], 1),
            ([call("finish", summary="Test")], 1),
            ([call("read_file", path=ROOM)], 1),
            ([call("replace_text", path=ROOM, old="Mit Balkon.", new="Mit Seeblick.")], 1),
            ([call("finish", summary="Test")], 1),
        ]
    )
    monkeypatch.setattr(text_api, "complete", calls)
    for _ in range(4):
        assert worker.run_next_job()
    assert EditRun.objects.get().state == "ready"
    assert EditReview.objects.filter(proposal_failed=True).count() == 2
    assert "Hugo rejected" in str(calls.call_args_list[3])
    assert not worker.run_next_job()


def test_incremental_analysis(site, project, monkeypatch):
    describe = Mock(return_value=NOTES)
    monkeypatch.setattr(memory, "describe", describe)
    assert queue().commit
    describe.assert_not_called()
    site.auto_analyze = True
    site.save()
    assert queue().commit
    project[ROOM] += b" Changed."
    assert queue().commit
    assert describe.call_count == 1
    project["layouts/partials/header.html"] = b"New header"
    assert queue().commit
    assert describe.call_count == 2
    describe.side_effect = HarnessError("Fehler")
    assert queue(analyze=True).error == "Fehler"
    site.refresh_from_db()
    assert site.memory == NOTES
    assert site.instructions == "Preserve room names."


def test_new_page(site, project, client):
    probe = queue()
    url = reverse("portal:editor", args=[site.domain.uuid])
    data = {
        "scope": "new",
        "title": "Spa",
        "instruction": "Neue Seite",
        "inventory": probe.pk,
        "action": "start",
    }
    client.post(url, {**data, "path": "/spa.html"})
    assert not EditRun.objects.exists()
    client.post(url, {**data, "path": "/spa/"})
    assert EditRun.objects.get().target == "content/spa/index.md"


def test_media_and_permissions(site, project):
    inventory, workspace, assets = git.GitReader(site).checkout(writable=frozenset())
    assert set(assets) == {"hugo.toml", "static/media/map.pdf"}
    assert inventory.git_files({"media/new.pdf": b"new"}) == {"static/media/new.pdf": b"new"}
    with pytest.raises(git.GitError, match="existiert"):
        inventory.git_files({"media/map.pdf": b"new"})
    assert ROOM in workspace.list_files()
    for path in [
        "data/secrets.json",
        "static/media/new.js",
        "config/production.yaml",
        "hugo.toml",
        "../content/index.md",
        ".github/workflows/test.yml",
        "public/test.html",
    ]:
        with pytest.raises(ValueError, match="Quellpfad"):
            restore({}, None, {path: "bad"}, "hugo")
    with pytest.raises(PermissionError):
        restore({}, [ROOM], {"data/prices.yaml": "test"}, "hugo")
    assert restore({}, None, {"src/test.scss": "test"}, "custom").list_files() == ["src/test.scss"]


def test_individual_analysis_without_rendered_output(site, project, monkeypatch):
    project.clear()
    project["src/pages/rooms.md"] = b"room"
    monkeypatch.setattr(memory, "describe", Mock(return_value=NOTES))
    probe = queue(analyze=True)
    assert probe.project_type == "custom"
    assert not probe.commit
    assert "Build-Profil" in probe.error
    site.refresh_from_db()
    assert site.memory == NOTES
    site.project_type = "templates"
    site.save()
    assert "Manifest fehlt" in queue().error
    project["statichub.templates.json"] = b"{}"
    site.project_type = "hugo"
    site.save()
    assert "Projekttyp" in queue().error


def test_removed_taxonomy_blocks_review(hugo_socket):
    base = HOTEL | {
        ROOM: HOTEL[ROOM].replace(b"title:", b"tags: [Hotel]\ntitle:"),
        "layouts/_default/list.html": b"<h1>{{ .Title }}</h1>",
    }
    output, pages = hugo.build(base)
    assert "/tags/hotel/" in hugo.html_urls(output)
    assert "/tags/hotel/" not in pages
    with pytest.raises(review.ProposalBuildError, match="HTML-Pfade"):
        review.hugo_sites(EditRun(), base, {ROOM: HOTEL[ROOM]})


def test_invalid_hugo(hugo_socket, monkeypatch):
    with pytest.raises(HarnessError, match="Hugo-Build"):
        hugo.build(HOTEL | {"hugo.toml": b"[]["})
    with pytest.raises(HarnessError):
        hugo.build({"../test.md": b"err"})
    with pytest.raises(HarnessError):
        hugo.compile_site({"evil.sh": b"err"})
    with pytest.raises(HarnessError):
        hugo.decode({".secret": ""})
    monkeypatch.setattr(hugo, "MAX_SITE", 1)
    with pytest.raises(HarnessError):
        hugo.encode(HOTEL)


def test_analysis_limits(site, project, monkeypatch):
    inventory, workspace, _ = git.GitReader(site).checkout(writable=None)
    monkeypatch.setattr(text_api, "request", Mock(return_value=b"{}"))
    with pytest.raises(HarnessError, match="Ungültige"):
        memory.describe(site, inventory, workspace)
    site.text_profile.max_context = 1
    with pytest.raises(HarnessError, match="Kontextlimit"):
        memory.describe(site, inventory, workspace)
    site.text_profile.max_calls = 0
    with pytest.raises(HarnessError, match="gesperrt"):
        memory.describe(site, inventory, workspace)


@pytest.mark.browser
def test_hotel_live(site, project, settings, client, socket_path, browser_socket):
    """Optional mit demselben Test-Endpunkt wie der Café-Test."""
    if not ENDPOINT or not MODEL:
        pytest.skip("Kein Test-Endpunkt und Modell konfiguriert")
    settings.EDITOR_ENDPOINTS = [ENDPOINT]
    profile = site.text_profile
    profile.endpoint = ENDPOINT
    profile.model = MODEL
    profile.save()
    assert not profile.ciphertext
    probe = queue(analyze=True)
    assert probe.commit, probe.error
    site.refresh_from_db()
    assert site.memory
    url = reverse("portal:editor", args=[site.domain.uuid])
    client.post(
        url,
        {
            "scope": "page",
            "path": URL,
            "instruction": "Ersetze ausschließlich den Satz 'Mit Balkon.' durch 'Mit Seeblick.'. Behalte das Frontmatter exakt bei.",
            "inventory": probe.pk,
            "action": "start",
        },
    )
    assert worker.run_next_job()
    run = EditRun.objects.get()
    assert run.state == "ready", run.error
    assert run.suggestions.get().changes == {
        ROOM: HOTEL[ROOM].decode().replace("Balkon", "Seeblick")
    }
    assert worker.run_next_job()
    report = EditReview.objects.get()
    assert not report.error, report.error
    assert report.shots.filter(url=URL, pixels__gt=0).count() == 2
