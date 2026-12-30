"""Skills per URL laden und Nachschlagewerke beim Bearbeiten nur lesend anbieten."""

import json
from typing import Any
from unittest.mock import Mock

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.editor import harness, skills, submodules, worker
from apps.editor.git import GitError, GitReader, Inventory
from apps.editor.models import EditorSkill, RepositoryCheck
from apps.editor.reading import directory, matches
from apps.editor.runs import configuration
from apps.editor.validators import raw_url
from apps.editor.workspace import MAX_FILE_BYTES, ReadOnlyError, Workspace
from apps.functions import ssrf
from apps.functions.errors import BlockedTargetError, UpstreamError
from tests.editor.test_harness import call, setup_run, start, url  # noqa: F401 - Fixtures
from tests.editor.test_submodules import (  # noqa: F401 - Fixtures
    API,
    FILES,
    GITHUB_URL,
    LAYOUT,
    entry,
    github,
    gitlab,
    link,
    repo,
    server,
)

RAW = "https://raw.githubusercontent.com/example/theme/main/skills/demo/SKILL.md"
SKILL = (
    b"---\nname: demo-theme\ndescription: Shortcodes of the demo theme.\n---\n# Cards\nUse title."
)


@pytest.fixture
def download(monkeypatch):
    fetch = Mock(return_value=ssrf.FetchResult(200, SKILL))
    monkeypatch.setattr(skills, "fetch_public", fetch)
    return fetch


@pytest.fixture
def skill(db, download):
    item = EditorSkill.objects.create(url=RAW)
    assert worker.run_next_job()
    item.refresh_from_db()
    return item


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://github.com/example/theme/blob/main/skills/demo/SKILL.md", RAW),
        (
            "https://git.example.org/a/b/-/blob/main/SKILL.md?ref_type=heads",
            "https://git.example.org/a/b/-/raw/main/SKILL.md",
        ),
        (RAW, RAW),
        ("https://github.com/example/theme", "https://github.com/example/theme"),
    ],
)
def test_file_view_becomes_direct_address(value, expected):
    assert raw_url(value) == expected


@pytest.mark.django_db
@pytest.mark.parametrize(
    "value",
    [
        "http://example.org/SKILL.md",
        "https://user:pw@example.org/SKILL.md",
        "https://example.org:8443/SKILL.md",
        "https://example.org:bad/SKILL.md",
    ],
)
def test_rejected_addresses(value):
    with pytest.raises(ValidationError):
        EditorSkill(url=value).full_clean()


def test_load_and_reload(skill, download):
    assert (skill.name, skill.status) == ("demo-theme", "Geladen")
    assert skill.description == "Shortcodes of the demo theme."
    assert skill.text == SKILL.decode()
    assert not worker.run_next_job()
    # Ein fehlgeschlagenes Neuladen behält den bisherigen Stand.
    download.return_value = ssrf.FetchResult(404, b"")
    EditorSkill.objects.update(requested=skill.loaded)
    assert worker.run_next_job()
    skill.refresh_from_db()
    assert "HTTP 404" in skill.status
    assert "bisheriger Stand aktiv" in skill.status
    assert skill.text == SKILL.decode()


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"<!doctype html>", "Kopfbereich"),
        (b"\xff\xfe", "UTF-8"),
        (b"---\nname: [\n---\n", "YAML"),
        (b"---\nname: ../x\ndescription: x\n---\n", "Kleinbuchstaben"),
        (b"---\n- list\n---\n", "Kleinbuchstaben"),
        (b"---\nname: demo\n---\n", "description fehlt"),
        (b"---\nname: demo\ndescription: " + b"x" * 1025 + b"\n---\n", "1.024"),
    ],
)
def test_invalid_files(data, message):
    with pytest.raises(skills.SkillError, match=message):
        skills.parse(data)


@pytest.mark.parametrize("failure", [BlockedTargetError("Gesperrt."), ValueError("x")])
def test_download_errors_are_shown(db, download, failure):
    download.side_effect = failure
    item = EditorSkill.objects.create(url=RAW)
    assert skills.load_next_skill()
    item.refresh_from_db()
    assert item.error
    assert not item.text


def test_duplicate_name(skill):
    other = EditorSkill.objects.create(url=RAW + "?2")
    skills.load_next_skill()
    other.refresh_from_db()
    assert "heißt bereits demo-theme" in other.status


def test_changed_address_during_download_is_not_overwritten(db, download):
    item = EditorSkill.objects.create(url=RAW)

    def change(*_args, **_kwargs):
        EditorSkill.objects.update(url=RAW + "?new")
        return ssrf.FetchResult(200, SKILL)

    download.side_effect = change
    skills.load_next_skill()
    item.refresh_from_db()
    assert item.requested
    assert not item.text


def test_admin_adds_selects_and_reloads(admin_client, site, skill, settings):
    settings.EDITOR_ENDPOINTS = [site.text_profile.endpoint]
    page = admin_client.get(reverse("admin:editor_sourcerepository_change", args=[site.pk]))
    assert "demo-theme" in page.content.decode()
    changelist = reverse("admin:editor_editorskill_changelist")
    action = {"action": "reload", "_selected_action": [skill.pk]}
    assert "1 Skill(s) eingereiht" in admin_client.post(changelist, action, follow=True).text
    add = reverse("admin:editor_editorskill_add")
    view = "https://github.com/example/other/blob/main/SKILL.md"
    assert admin_client.post(add, {"url": view}).status_code == 302
    assert EditorSkill.objects.filter(
        url="https://raw.githubusercontent.com/example/other/main/SKILL.md"
    ).exists()
    # Eine neue Adresse verwirft den Inhalt der alten.
    change = reverse("admin:editor_editorskill_change", args=[skill.pk])
    assert admin_client.post(change, {"url": RAW + "?v2"}).status_code == 302
    skill.refresh_from_db()
    assert (skill.name, skill.text, skill.status) == ("", "", "Wird geladen")


def test_members_cannot_manage_skills(client, site):
    assert client.get(reverse("admin:editor_editorskill_changelist")).status_code == 302


def test_only_selected_skills_reach_the_model(
    url,  # noqa: F811
    setup_run,  # noqa: F811
    site,
    skill,
    client,
    data,
):
    calls, responses, _ = setup_run
    assert "skills" not in configuration(site)
    EditorSkill.objects.create(
        url=RAW + "?other", name="other", text="UNSELECTED", sha256="x", requested=None
    )
    site.skills.add(skill)
    run = start(client, url, data)
    path = ".skills/demo-theme/SKILL.md"
    responses.extend(
        [
            call("read_file", path=path),
            call("replace_text", path=path, old="Use title.", new="Use text."),
            call("request_scope_extension", path=path, question="Darf ich?"),
            call("ask_user", question="Welche Karte?"),
        ]
    )
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "question"
    task = json.loads(calls[0]["messages"][1]["content"])
    assert task["skills"] == [
        {"name": "demo-theme", "description": "Shortcodes of the demo theme.", "file": path}
    ]
    assert task["read_only_roots"] == [".skills"]
    outputs = [m["content"] for m in calls[-1]["messages"] if m["role"] == "tool"]
    assert "Use title." in outputs[0]
    assert all("read-only" in output for output in outputs[1:])
    assert "UNSELECTED" not in json.dumps(calls)
    html = client.get(url).content.decode()
    assert "Skills · demo-theme" in html
    assert 'class="chat-user"' in html
    assert 'class="chat-ai"' in html
    # Ein geänderter Skill darf den laufenden Dialog nicht unbemerkt verändern.
    EditorSkill.objects.filter(pk=skill.pk).update(sha256="changed")
    answer = {"turn": str(run.turn), "action": "answer", "answer": "Die erste."}
    client.post(url, answer)
    worker.run_next_job()
    run.refresh_from_db()
    assert "Konfiguration" in run.error


def test_hugo_references(repo, server):  # noqa: F811
    """Submodul, eingechecktes Theme und Konfiguration sind lesbar, Beispielseite und Bilder nicht."""
    vendored = {
        "themes/local/layouts/x.html": b"local",
        "themes/local/exampleSite/content/a.md": b"example",
        "themes/local/static/a.png": b"image",
        "themes/local/data/api-token.json": b"private",
        "themes/local/static/bundle.js": b"x" * (MAX_FILE_BYTES + 1),
    }
    gitlab(server, GITHUB_URL, [link(), *(entry(p, d) for p, d in vendored.items())])
    base = f"{API}/projects/group%2Fsite/repository/blobs/"
    for data in vendored.values():
        server.routes[f"{base}{submodules.blob_oid(data)}/raw"] = data
    files = FILES | {"data/bad.json": b"\xff", "static/logo.png": b"image"}
    github(server, files, files)
    reader = GitReader(repo)
    references = reader.references(reader.inventory())
    assert set(references) == {
        "hugo.toml",
        "themes/local/layouts/x.html",
        "themes/simple/layouts/_default/single.html",
        "themes/simple/static/theme.css",
    }
    assert references["themes/simple/layouts/_default/single.html"] == LAYOUT.decode()


def test_missing_theme_stops_with_reason(repo, server):  # noqa: F811
    gitlab(server, GITHUB_URL)
    reader = GitReader(repo)
    with pytest.raises(GitError, match="Theme-Submodul themes/simple"):
        reader.references(reader.inventory())


def test_theme_is_searchable_and_overridable():
    card = "themes/simple/layouts/shortcodes/card.html"
    own = "layouts/shortcodes/card.html"
    space = Workspace(
        {"content/a.md": "card"},
        writable=frozenset({own, card}),
        kind="hugo",
        references={card: "{{ .Get 0 }} card"},
    )
    assert space.list_files() == ["content/a.md"]
    assert [hit["path"] for hit in matches(space, "card")] == ["content/a.md", card]
    assert list(directory(space, "themes")) == [card]
    source = space.read_file(card)
    with pytest.raises(ReadOnlyError):
        space.replace_file(card, source.sha256, "x")
    with pytest.raises(ReadOnlyError):
        space.replace_text(card, "card", "x")
    with pytest.raises(ReadOnlyError):
        space.create_file("themes/simple/layouts/new.html", "x")
    space.create_file(own, "x")
    assert space.changes() == {own: "x"}
    # Außerhalb von Hugo ist themes/ ein gewöhnlicher Ordner.
    static = Workspace({}, writable=None)
    static.create_file("themes/a.css", "x")


def test_batch_with_theme_is_rolled_back():
    card = "themes/simple/layouts/card.html"
    job: dict[str, Any] = {
        "sources": {"content/a.md": "old"},
        "allowed": None,
        "changes": {},
        "media": [],
        "task": {},
        "instructions": "",
        "images": False,
        "project_type": "hugo",
        "references": {card: "x"},
    }
    runner = harness.Harness(job, Mock())
    result = runner._outputs(
        [
            ("create_file", {"path": "content/b.md", "content": "b"}),
            ("create_file", {"path": card, "content": "b"}),
        ]
    )
    assert "read-only" in str(result[0])
    assert runner.workspace.changes() == {}


def test_agent_passes_theme_to_runner(
    url,  # noqa: F811
    setup_run,  # noqa: F811
    client,
    data,
    monkeypatch,
):
    calls, responses, inventory = setup_run
    card = "themes/simple/layouts/shortcodes/card.html"
    worker_reader = Mock()
    page = "content/contact/index.md"
    RepositoryCheck.objects.update(project_type="hugo", pages={"/contact/": page})
    worker_reader.checkout.return_value = (
        Inventory(inventory.commit, {}, {}, kind="hugo"),
        Workspace({page: "Hello"}, writable=frozenset(), kind="hugo"),
        {},
    )
    worker_reader.references.return_value = {card: 'title={{ .Get "title" }}'}
    monkeypatch.setattr("apps.editor.agent.GitReader", Mock(return_value=worker_reader))
    run = start(client, url, data)
    responses.extend([call("read_file", path=card), call("ask_user", question="Text?")])
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "question"
    assert ".Get" in calls[-1]["messages"][-1]["content"]
    assert json.loads(calls[0]["messages"][1]["content"])["read_only_roots"] == ["themes"]


class Response:
    status = 200

    def read(self, limit: int) -> bytes:
        return SKILL[:limit]


def test_public_download(monkeypatch):
    connection = Mock()
    connection.getresponse.return_value = Response()
    connect = Mock(return_value=connection)
    monkeypatch.setattr(ssrf, "_connection", connect)
    monkeypatch.setattr("socket.getaddrinfo", lambda *_a, **_k: [(0, 0, 0, "", ("8.8.8.8", 0))])
    assert ssrf.fetch_public(RAW + "?a=1", timeout=1, max_bytes=1000).body == SKILL
    assert connect.call_args.args[:3] == ("https", "raw.githubusercontent.com", "8.8.8.8")
    assert connection.request.call_args.args[1].endswith("SKILL.md?a=1")
    with pytest.raises(UpstreamError, match="zu groß"):
        ssrf.fetch_public(RAW, timeout=1, max_bytes=5)
    connection.request.side_effect = OSError
    with pytest.raises(UpstreamError, match="nicht erreichbar"):
        ssrf.fetch_public(RAW, timeout=1, max_bytes=5)


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254"])
def test_download_never_reaches_private_addresses(monkeypatch, settings, address):
    settings.FUNCTIONS_HTTP_ALLOW_PRIVATE = True
    monkeypatch.setattr("socket.getaddrinfo", lambda *_a, **_k: [(0, 0, 0, "", (address, 0))])
    with pytest.raises(BlockedTargetError):
        ssrf.fetch_public(RAW, timeout=1, max_bytes=5)


@pytest.mark.parametrize(
    "value", ["http://example.org/x", "https://a:b@example.org/x", "https://example.org:22/x"]
)
def test_download_requires_plain_https(value):
    with pytest.raises(BlockedTargetError):
        ssrf.fetch_public(value, timeout=1, max_bytes=5)
