"""Echte Hugo-Ausgabe, projektgebundene Analyse und isolierte Bearbeitung."""

import json
from unittest.mock import Mock

import pytest
from django.urls import reverse

from apps.editor import git, hugo, memory, review, text_api, worker
from apps.editor.checks import enqueue_checks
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
    enqueue_checks(SourceRepository.objects.all(), analyze=analyze)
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
    assert ROOM not in body
    assert json.loads(body)["messages"][1]["content"] == "{}"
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
    assert "writable" not in task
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
    assert set(assets) == {"static/media/map.pdf"}
    assert "hugo.toml" in workspace.list_files()
    assert inventory.git_files({"media/new.pdf": b"new"}) == {"static/media/new.pdf": b"new"}
    with pytest.raises(git.GitError, match="existiert"):
        inventory.git_files({"media/map.pdf": b"new"})
    assert ROOM in workspace.list_files()
    for path in [
        "data/secrets.json",
        "static/media/new.js",
        "config/_default/security.yaml",
        "config/_default/module.de.toml",
        "../content/index.md",
        ".github/workflows/test.yml",
        "public/test.html",
    ]:
        with pytest.raises(ValueError, match="Quellpfad"):
            restore({}, {path: "bad"}, "hugo")
    assert restore({}, {"src/test.scss": "test"}, "custom").list_files() == ["src/test.scss"]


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


@pytest.fixture
def fake_hugo(tmp_path, monkeypatch):
    def install(script):
        binary = tmp_path / "fake-hugo"
        binary.write_text(f"#!/bin/sh\n{script}\n")
        binary.chmod(0o700)
        monkeypatch.setattr(hugo, "BINARY", str(binary))

    return install


@pytest.mark.parametrize(
    ("script", "message", "logged"),
    [
        ("echo 'langsames Bild' >&2; exec /bin/sleep 20", "120 Sekunden", "langsames Bild"),
        ("kill -9 $$", "zu wenig Speicher", "Exit-Code -9"),
        ("echo 'ERROR im Theme' >&2; exit 1", "Hugo-Build abgelehnt", "hugo: ERROR im Theme"),
        ("echo zu viel", "überschreitet das Limit", "OutputLimitError"),
        ("echo path; echo x", "logs editor-hugo", "KeyError"),
    ],
)
def test_hugo_failures_are_specific_and_logged(
    hugo_socket, fake_hugo, monkeypatch, caplog, script, message, logged
):
    fake_hugo(script)
    monkeypatch.setattr(hugo, "TIMEOUT", 1)
    if "viel" in script:
        monkeypatch.setattr(hugo, "MAX_LIST", 3)
    with pytest.raises(HarnessError, match=message):
        hugo.build(HOTEL)
    assert logged in caplog.text


def test_hugo_service_unavailable(settings, tmp_path):
    settings.HUGO_SOCKET = str(tmp_path / "fehlt.sock")
    with pytest.raises(HarnessError, match="nicht erreichbar"):
        hugo.build(HOTEL)


def test_hugo_error_text_is_logged(hugo_socket, caplog):
    files = HOTEL | {"layouts/index.html": b'{{ partial "fehlt.html" . }}'}
    with pytest.raises(hugo.InvalidBuildError, match="abgelehnt"):
        hugo.build(files)
    assert 'partial "fehlt.html" not found' in caplog.text
    # Der temporäre Projektpfad entfällt
    assert '"src/layouts/index.html' in caplog.text


def test_failed_check_is_logged(site, project, monkeypatch, caplog):
    monkeypatch.setattr(
        worker, "inspect_site", Mock(side_effect=HarnessError(hugo.REASONS["timeout"]))
    )
    enqueue_checks(SourceRepository.objects.all())
    assert worker.run_next_job()
    error = RepositoryCheck.objects.get().error
    assert "120 Sekunden" in error
    assert error in caplog.text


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
    reader = git.GitReader(site)
    inventory = reader.inventory()
    monkeypatch.setattr(text_api, "request", Mock(return_value=b"{}"))
    with pytest.raises(HarnessError, match="Ungültige"):
        memory.describe(site, inventory, reader, active=lambda: True)
    site.text_profile.max_context = 1
    with pytest.raises(HarnessError, match="Kontextlimit"):
        memory.describe(site, inventory, reader, active=lambda: True)
    site.text_profile.max_calls = 0
    with pytest.raises(HarnessError, match="gesperrt"):
        memory.describe(site, inventory, reader, active=lambda: True)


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


def test_discovery_live(site, project, settings, monkeypatch):
    """Synthetische Website mit eigenem Build und getrennten Inhaltsdateien."""
    if not ENDPOINT or not MODEL:
        pytest.skip("Kein Test-Endpunkt und Modell konfiguriert")
    project.clear()
    project.update(
        {
            "AGENTS.md": b"Preserve room identifiers.",
            "README.md": b"Sample hotel website. Inspect the generator for page mappings.",
            "build.py": b"import json\nfrom pathlib import Path\nfor f in Path('content').glob('*.json'):\n    room = json.loads(f.read_text())\n    Path('public', room['slug'] + '.html').write_text(Path('views/room.j2').read_text().replace('TITLE',room['title']))",
            "views/room.j2": b"<h1>TITLE</h1>",
            "content/double.json": b'{"slug":"double","title":"Double room"}',
        }
    )
    settings.EDITOR_ENDPOINTS = [ENDPOINT]
    profile = site.text_profile
    profile.endpoint = ENDPOINT
    profile.model = MODEL
    profile.save()
    assert not profile.ciphertext
    request = Mock(wraps=text_api.request)
    monkeypatch.setattr(text_api, "request", request)
    probe = queue(analyze=True)
    site.refresh_from_db()
    assert site.memory, probe.error
    assert b"build.py" not in request.call_args_list[0].args[1]
    assert b"room['slug']" in request.call_args.args[1]
    assert "build.py" in site.memory


def response(*calls: dict[str, object], notes: str = NOTES, reason: str = "stop") -> bytes:
    message = {"tool_calls": list(calls)} if calls else {"content": notes}
    return json.dumps({"choices": [{"message": message, "finish_reason": reason}]}).encode()


def test_only_guides_then_explicit_reads(site, project, monkeypatch):
    project.clear()
    project.update(
        {
            "AGENTS.md": b"Keep URLs",
            "README.md": b"Hotel",
            "build.py": b"render rooms",
            "content/a.json": b"not selected",
            "data/credentials.json": b"password",
        }
    )
    reader = Mock(wraps=git.GitReader(site).analysis_text)
    monkeypatch.setattr(git.GitReader, "analysis_text", reader)
    request = Mock(
        side_effect=[
            response(call("list_files")),
            response(
                call("read_file", path="build.py"),
                {**call("read_file", path="data/credentials.json"), "id": "second"},
            ),
            response(),
        ]
    )
    monkeypatch.setattr(text_api, "request", request)
    probe = queue(analyze=True)
    assert not probe.commit
    site.refresh_from_db()
    assert site.memory == NOTES
    first, second, third = [json.loads(c.args[1]) for c in request.call_args_list]
    assert set(json.loads(first["messages"][1]["content"])) == {"AGENTS.md", "README.md"}
    assert {t["function"]["name"] for t in first["tools"]} == {"list_files", "read_file"}
    assert "build.py" not in str(first)
    assert "build.py" in str(second)
    assert "render rooms" not in str(second)
    assert "render rooms" in str(third)
    assert "Path unavailable" in str(third)
    assert "password" not in str(third)
    assert "not selected" not in str(third)
    assert reader.call_count == 3


def test_analysis_pages(site, project):
    project.clear()
    project.update({f"content/{i:03}.json": b"x" for i in range(400)})
    project.update(
        {
            "AGENTS.md": b"x" * memory.CHUNK + b"end",
            "media/test.json": b"media",
            "ci/job.py": b"blocked",
            "data/key.json": b"secret",
        }
    )
    reader = git.GitReader(site)
    inventory = reader.inventory()
    explorer = memory.Explorer(reader, inventory)
    assert explorer.listing("", 0)["data"] == ["AGENTS.md", "ci/", "content/", "data/", "media/"]
    assert explorer.listing("ci", 0) == {
        "data": [],
        "next_offset": None,
        "other_files": {".py": 1},
    }
    # Gesperrte Namen erscheinen nur als Anzahl.
    assert explorer.listing("data", 0)["protected_entries"] == 1
    assert "key" not in str(explorer.listing("data", 0)["data"])
    assert explorer.listing("static", 0) == {"error": "Path not found."}
    assert explorer.listing("content/", 360)["data"][-1] == "content/399.json"
    assert explorer.initial()["AGENTS.md"]["next_offset"] == memory.CHUNK
    assert explorer.read("AGENTS.md", memory.CHUNK)["data"] == "end"
    for path in ["../README.md", "media/test.json", "ci/job.py", "data/key.json", "/etc/passwd"]:
        assert "error" in explorer.read(path, 0)
    key = memory.fingerprint(site, inventory)
    inventory.blobs["AGENTS.md"] = "a" * 40
    assert key != memory.fingerprint(site, inventory)


@pytest.mark.parametrize(
    "reply",
    [
        response(call("replace_file", path=ROOM)),
        response(call("list_files"), call("list_files")),
        response(call("list_files", offset="-1")),
        response(call("read_file", unexpected="x")),
        response(notes=""),
        response(reason="length"),
        response(*[call("list_files")] * 9),
    ],
)
def test_invalid_discovery_does_not_replace_memory(site, project, monkeypatch, reply):
    site.memory = NOTES
    site.save()
    monkeypatch.setattr(text_api, "request", Mock(return_value=reply))
    probe = queue(analyze=True)
    assert probe.error
    assert probe.commit
    assert probe.pages == {URL: ROOM}
    assert "Memory unverändert" in str(probe)
    site.refresh_from_db()
    assert site.memory == NOTES


def test_discovery_limits(site, project, monkeypatch):
    reader = git.GitReader(site)
    inventory = reader.inventory()
    request = Mock(return_value=response(call("list_files")))
    monkeypatch.setattr(text_api, "request", request)
    with pytest.raises(HarnessError, match="ersetzt"):
        memory.describe(site, inventory, reader, active=lambda: False)
    request.assert_not_called()
    site.text_profile.max_calls = 2
    with pytest.raises(HarnessError, match="Ungültige"):
        memory.describe(site, inventory, reader, active=lambda: True)
    assert request.call_count == 2
    assert "tools" not in json.loads(request.call_args.args[1])


def test_analysis_budget(site, project, monkeypatch):
    site.text_profile.max_context = site.text_profile.max_output + 2500
    project["build.py"] = b"x" * memory.CHUNK
    reader = git.GitReader(site)
    inventory = reader.inventory()
    request = Mock(side_effect=[response(call("read_file", path="build.py")), response()])
    monkeypatch.setattr(text_api, "request", request)
    assert memory.describe(site, inventory, reader, active=lambda: True) == NOTES
    assert b"Omitted due to context" in request.call_args.args[1]
    assert "tools" not in json.loads(request.call_args.args[1])
    explorer = memory.Explorer(reader, inventory)
    explorer.remaining = 1
    with pytest.raises(HarnessError, match="Größenlimit"):
        explorer.read("build.py", 0)
    project["build.py"] = b"binary\x00"
    with pytest.raises(git.GitError, match="UTF-8"):
        explorer.read("build.py", 0)


@pytest.mark.parametrize(
    "broken",
    [
        response(notes="<tool_call>\n<function=read_file>"),
        response(notes="x" * 6001),
        response(reason="length"),
        response(notes=""),
    ],
)
def test_summary_recovers_with_evidence_and_no_tool_history(site, project, monkeypatch, broken):
    request = Mock(side_effect=[response(call("list_files")), broken, response()])
    monkeypatch.setattr(text_api, "request", request)
    probe = queue(analyze=True)
    assert not probe.error
    site.refresh_from_db()
    assert site.memory == NOTES
    assert request.call_count == 3
    final = json.loads(request.call_args.args[1])
    assert "tools" not in final
    assert [m["role"] for m in final["messages"]] == ["system", "user"]
    assert "Exploration is complete" in final["messages"][0]["content"]
    assert "layouts/" in final["messages"][1]["content"]


def test_static_inventory_survives_analysis_limit(site, project, monkeypatch, client):
    project.clear()
    project.update({f"room-{i}/index.html": b"<h1>Room</h1>" for i in range(68)})
    site.auto_analyze = True
    site.memory = NOTES
    site.save()
    site.text_profile.max_calls = 2
    site.text_profile.save()
    request = Mock(side_effect=[response(call("list_files")), response(reason="length")])
    monkeypatch.setattr(text_api, "request", request)
    probe = queue()
    assert "abgeschnitten" in probe.error
    assert "68 Seiten" in str(probe)
    site.refresh_from_db()
    assert site.memory == NOTES
    assert not site.memory_key
    page = client.get(reverse("portal:editor", args=[site.domain.uuid]))
    assert "/room-67/" in page.content.decode()
    assert request.call_count == 2


@pytest.mark.parametrize(
    ("name", "old", "new"),
    [
        ("hugo.toml", 'title="A"\n[params]\nphone="1"', 'title="B"\n[params]\nphone="2"'),
        ("config/_default/params.yaml", "phone: 1", "phone: 2"),
        ("hugo.json", '{"module":{"imports":[]},"title":"A"}', '{"module":{"imports":[]}}'),
        ("config/production/hugo.yml", None, "title: Neu"),
    ],
)
def test_hugo_config_is_editable(name, old, new):
    sources = {} if old is None else {name: old}
    assert restore(sources, {name: new}, "hugo").changes() == {name: new}


@pytest.mark.parametrize(
    ("name", "new"),
    [
        ("hugo.toml", '[security.exec]\nallow=[".*"]'),
        ("hugo.toml", '[module]\n[[module.imports]]\npath="example.org/x"'),
        ("hugo.toml", 'publishDir="/tmp"'),
        ("hugo.toml", '[languages.de]\ncontentDir="../x"'),
        ("hugo.yaml", "Security: {exec: {allow: ['.*']}}"),
        ("hugo.yaml", "a: &a [1]\nmodule: *a"),
        ("hugo.yaml", "a: &a\n  b: *a"),
        ("hugo.json", '{"module": {}}'),
        ("hugo.toml", "[]["),
        ("hugo.yaml", "a: ]"),
    ],
)
def test_hugo_config_keeps_protected_settings(name, new):
    with pytest.raises(ValueError, match=r"Hugo|line|column|Expected|Invalid"):
        restore({}, {name: new}, "hugo")


def test_hugo_config_rejects_alias_bomb():
    lines = ["a0: &a0 [x, x]"]
    lines += [f"a{n}: &a{n} [*a{n - 1}, *a{n - 1}, *a{n - 1}, *a{n - 1}]" for n in range(1, 15)]
    changed = {"hugo.yaml": "\n".join(lines)}
    with pytest.raises(ValueError, match="umfangreich"):
        restore({}, changed, "hugo")
