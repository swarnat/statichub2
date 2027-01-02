"""Git-Zugriff ohne Netzwerk, einschließlich echter Admin- und Worker-Aufrufe."""

import base64
import hashlib
import json
import uuid
from datetime import timedelta
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from apps.domains.models import Domain
from apps.editor import git, review, worker
from apps.editor.checks import enqueue_checks
from apps.editor.git import FinalError, GitError, GitReader
from apps.editor.git_write import Publisher, comment
from apps.editor.models import InferenceProfile, Publication, RepositoryCheck, SourceRepository
from apps.functions.crypto import encrypt, generate_key
from apps.reviews.compare import parse_structure

API = "https://git.example.org/api/v4"
COMMIT = "a" * 40
TREE = "b" * 40
SUB = "c" * 40
HTML = b"<h1>Hi</h1>"


def oid(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()


def blob(
    path: str = "public/index.html", data: bytes = HTML, mode: str = "100644"
) -> dict[str, str]:
    return {"path": path, "id": oid(data), "mode": mode, "type": "blob"}


def tree(entries: list[dict[str, str]]) -> dict[str, object]:
    return {"tree": entries, "truncated": False}


BRANCH = {"commit": {"id": COMMIT}}
GH_BRANCH = {"commit": {"sha": COMMIT, "commit": {"tree": {"sha": TREE}}}}


@pytest.fixture
def repo(settings):
    settings.EDITOR_ENDPOINTS = [API]
    settings.SECRETS_KEY = generate_key()
    return SourceRepository(
        endpoint=API,
        provider="gitlab",
        project="group/site",
        webroot="public",
        branch="feature/website",
        ciphertext=encrypt("dummy-key"),
    )


@pytest.fixture
def api(monkeypatch):
    connection = Mock()
    responses: list[tuple[int, object]] = []

    def respond():
        status, body = responses.pop(0)
        response = Mock(status=status)
        payload = body if isinstance(body, bytes) else json.dumps(body).encode()
        response.read.side_effect = lambda limit: payload[:limit]
        return response

    connection.getresponse.side_effect = respond
    monkeypatch.setattr("http.client.HTTPSConnection", Mock(return_value=connection))

    def queue(*bodies, status=200):
        responses.extend((status, b) for b in bodies)
        return connection

    return queue


def test_gitlab_checkout(repo, api, monkeypatch):
    monkeypatch.setattr(git, "PAGE_SIZE", 2)
    conn = api(
        BRANCH, [blob(), blob("public/media/a.png", b"png")], [blob("public/.env")], HTML, b"png"
    )
    inventory, workspace, assets = GitReader(repo).checkout(writable=frozenset({"index.html"}))
    assert inventory.pages == {"/": "index.html"}
    assert inventory.commit == COMMIT
    assert workspace.read_file("index.html").content == HTML.decode()
    assert assets == {"media/a.png": b"png"}
    calls = conn.request.call_args_list
    assert calls[0].args[1] == "/api/v4/projects/group%2Fsite/repository/branches/feature%2Fwebsite"
    assert calls[0].kwargs["headers"]["PRIVATE-TOKEN"] == "dummy-key"
    for page in [1, 2]:
        query = parse_qs(urlsplit(calls[page].args[1]).query)
        assert query["page"] == [str(page)]
        assert query["ref"] == [COMMIT]
        assert query["path"] == ["public"]
    assert calls[3].args[1].endswith(f"/blobs/{oid(HTML)}/raw")
    assert len(calls) == 5


def test_github_subtree(repo, api):
    repo.provider = "github"
    conn = api(
        GH_BRANCH,
        tree([{"path": "public", "type": "tree", "mode": "040000", "sha": SUB}]),
        tree(
            [
                {"path": "contact/index.html", "mode": "100644", "type": "blob", "sha": oid(HTML)},
                {"type": "tree", "mode": "040000", "path": "contact"},
                blob("media/script.js"),
                blob(".github/file.js"),
            ]
        ),
        HTML,
        HTML,
    )
    inventory, workspace, assets = GitReader(repo).checkout(writable=None)
    assert inventory.pages == {"/contact/": "contact/index.html"}
    assert workspace.list_files() == ["contact/index.html"]
    assert assets == {"media/script.js": HTML}
    calls = conn.request.call_args_list
    assert calls[0].kwargs["headers"]["Authorization"] == "Bearer dummy-key"
    assert calls[1].args[1].endswith(f"/git/trees/{TREE}")
    assert calls[2].args[1].endswith(f"/git/trees/{SUB}?recursive=1")
    assert calls[3].kwargs["headers"]["Accept"] == "application/vnd.github.raw+json"


@pytest.mark.parametrize(
    "entries",
    [
        [blob("private/index.html")],
        [blob("public/../index.html")],
        [blob("public/./index.html")],
        [blob(mode="120000")],
        [blob(mode="160000")],
        [blob(), blob()],
        [blob("public/.git/token.js")],
        [{**blob(), "id": "bad"}],
        [],
        {},
        [None],
    ],
)
def test_bad_gitlab_tree(repo, api, entries):
    api(BRANCH, entries)
    reader = GitReader(repo)
    with pytest.raises(GitError):
        reader.inventory()


def test_github_incomplete(repo, api):
    repo.provider = "github"
    api(GH_BRANCH, tree([]), GH_BRANCH, {"truncated": True})
    reader = GitReader(repo)
    with pytest.raises(GitError, match="nicht gefunden"):
        reader.inventory()
    repo.webroot = ""
    reader = GitReader(repo)
    with pytest.raises(GitError, match="gekürzt"):
        reader.inventory()


def test_bad_blob(repo, api, monkeypatch):
    api(BRANCH, [blob()], b"wrong", BRANCH, [blob(data=b"\xff")], b"\xff", BRANCH, [blob()], HTML)
    reader = GitReader(repo)
    with pytest.raises(GitError, match="Objekt-ID"):
        reader.checkout(writable=None)
    reader = GitReader(repo)
    with pytest.raises(GitError, match="UTF-8"):
        reader.checkout(writable=None)
    monkeypatch.setattr(git, "MAX_TOTAL", 2)
    reader = GitReader(repo)
    with pytest.raises(GitError, match="Größenlimit"):
        reader.checkout(writable=None)


def test_no_redirect_or_token_leak(repo, api):
    conn = api(b"private", status=302)
    reader = GitReader(repo)
    with pytest.raises(GitError, match="HTTP 302") as exc:
        reader.inventory()
    assert "private" not in str(exc.value)
    assert conn.request.call_count == 1
    conn.request.side_effect = OSError("dummy-key")
    reader = GitReader(repo)
    with pytest.raises(GitError, match="TLS"):
        reader.inventory()
    assert conn.close.call_count == 2


def test_invalid_config(repo, settings):
    reader = GitReader(repo)
    reader.deadline = 0
    with pytest.raises(GitError, match="Zeitlimit"):
        reader.inventory()
    for value in ["", encrypt("bad\nvalue")]:
        repo.ciphertext = value
        with pytest.raises(GitError, match="token"):
            GitReader(repo)
    repo.endpoint = "http://git.example.org"
    settings.EDITOR_ENDPOINTS = [repo.endpoint]
    with pytest.raises(GitError, match="HTTPS"):
        GitReader(repo)
    settings.EDITOR_ENDPOINTS = []
    with pytest.raises(GitError, match="Konfiguration"):
        GitReader(repo)


@pytest.fixture
def saved(db, repo):
    repo.domain = Domain.objects.create(hostname="site.example.org")
    repo.text_profile = InferenceProfile.objects.create(name="local", model="model", endpoint=API)
    repo.save()
    return repo


def test_admin_check(saved, admin_client, api, monkeypatch):
    monkeypatch.setattr("signal.signal", Mock())
    url = reverse("admin:editor_sourcerepository_changelist")
    detail = reverse("admin:editor_sourcerepository_change", args=[saved.pk])
    assert "Ungeprüft" in admin_client.get(url).content.decode()
    conn = api(BRANCH, [blob("public/help/index.html")])
    data = {"action": "probe_access", "_selected_action": [saved.pk]}
    assert admin_client.post(url, data).status_code == 302
    conn.request.assert_not_called()
    assert "Eingereiht" in admin_client.get(url).content.decode()
    call_command("run_editor_worker", once=True)
    assert "1 Seiten" in admin_client.get(url).content.decode()
    assert "/help/" in admin_client.get(detail).content.decode()
    assert "Token darf Änderungen" in admin_client.get(url).content.decode()
    assert RepositoryCheck.objects.get().commit == COMMIT
    edit = {
        "domain": saved.domain_id,
        "text_profile": saved.text_profile_id,
        "project": saved.project,
        "endpoint": API,
        "provider": saved.provider,
        "branch": "other",
        "webroot": "public",
        "images_per_job": 3,
        "images_per_month": 0,
    }
    assert admin_client.post(detail, edit).status_code == 302
    check = RepositoryCheck.objects.get()
    assert (check.commit, check.finished) == ("", None)
    assert "Eingereiht" in admin_client.get(url).content.decode()


def test_worker_recovery(saved, api):
    enqueue_checks(SourceRepository.objects.all())
    job = worker._claim()
    assert job is not None
    assert str(job) == "Prüfung läuft"
    assert not worker.run_next_job()
    RepositoryCheck.objects.update(started=timezone.now() - timedelta(minutes=6))
    api(b"dummy-key", status=403)
    assert worker.run_next_job()
    job.refresh_from_db()
    assert "403" in str(job)
    assert "dummy-key" not in job.error
    assert not worker.run_next_job()


def test_replaced_result_discarded(saved, monkeypatch):
    def requeue(reader):
        enqueue_checks(SourceRepository.objects.all())
        raise GitError("obsolete")

    monkeypatch.setattr(GitReader, "inventory", requeue)
    enqueue_checks(SourceRepository.objects.all())
    worker.run_next_job()
    assert str(RepositoryCheck.objects.get()) == "Eingereiht"


@pytest.mark.parametrize("github", [True, False])
def test_provider_publish(repo, api, github):
    if github:
        repo.provider = "github"
    job = Publication(base=COMMIT, turn=uuid.uuid4())
    guard = Mock()
    writer = Publisher(repo, job, guard)
    writer.comment = "Geprüft"
    head = "e" * 40
    merged = "f" * 40
    if github:
        conn = api(
            GH_BRANCH,
            tree([{"path": "public", "type": "tree", "mode": "040000", "sha": SUB}]),
            tree([{"type": "blob", "mode": "100755", "sha": SUB, "path": "index.html"}]),
            {"tree": {"sha": TREE}},
            {"sha": SUB},
            {"sha": SUB},
            {"sha": SUB},
            {"sha": head},
            {},
            {"number": 23},
        )
    else:
        conn = api(BRANCH, [blob()], {"id": head, "parent_ids": [COMMIT]}, {"iid": 23})
    job.head, job.number = writer.prepare({"index.html": b"new", "media/a.pdf": b"pdf"})
    assert job.head == head
    assert job.number == 23
    writes = [c for c in conn.request.call_args_list if c.args[0] == "POST"]
    assert guard.call_count == len(writes)
    payloads = [json.loads(c.kwargs["body"]) for c in writes]
    if github:
        assert payloads[-2]["ref"] == "refs/heads/" + writer.source
        assert payloads[-3]["parents"] == [COMMIT]
        assert payloads[-4]["tree"][0]["mode"] == "100755"
        assert payloads[-4]["tree"][1]["path"] == "public/media/a.pdf"
        pr = {
            "head": {"sha": head, "ref": writer.source},
            "base": {"ref": repo.branch},
            "merged": False,
            "state": "open",
            "mergeable": True,
            "mergeable_state": "clean",
        }
        api(pr, GH_BRANCH, {"allow_merge_commit": False}, {"sha": merged, "merged": True})
        expected = {"commit_message": "Geprüft", "merge_method": "squash"}
        assert payloads[-1]["body"] == "Geprüft"
    else:
        assert writes[-1].args[1].endswith("group%2Fsite/merge_requests")
        assert payloads[0]["start_sha"] == COMMIT
        assert payloads[0]["branch"] == writer.source
        assert [a["action"] for a in payloads[0]["actions"]] == ["update", "create"]
        assert payloads[0]["actions"][1]["file_path"] == "public/media/a.pdf"
        pr = {
            "sha": head,
            "source_branch": writer.source,
            "target_branch": repo.branch,
            "state": "opened",
            "detailed_merge_status": "mergeable",
        }
        api(pr, BRANCH, {"state": "merged", "merge_commit_sha": merged})
        expected = {"merge_commit_message": f"{writer.title}\n\nGeprüft"}
        assert payloads[-1]["description"] == "Geprüft"
    assert writer.merge() == merged
    assert conn.request.call_args.args[0] == "PUT"
    assert json.loads(conn.request.call_args.kwargs["body"]) == {"sha": head, **expected}
    api(pr)
    job.head = COMMIT
    with pytest.raises(GitError, match="geändert"):
        writer.merge()
    assert conn.request.call_args.args[0] == "GET"


def test_merge_blocked(repo, api):
    job = Publication(base=COMMIT, turn=uuid.uuid4(), number=4, head=SUB)
    guard = Mock()
    writer = Publisher(repo, job, guard)
    info = {
        "sha": SUB,
        "source_branch": writer.source,
        "target_branch": repo.branch,
        "state": "opened",
        "detailed_merge_status": "checking",
    }
    api(info, {"commit": {"id": COMMIT}})
    with pytest.raises(GitError, match="noch nicht") as blocked:
        writer.merge()
    assert not isinstance(blocked.value, FinalError)
    api({**info, "state": "closed"})
    with pytest.raises(FinalError, match="geschlossen"):
        writer.merge()
    api({**info, "detailed_merge_status": "mergeable"}, {"commit": {"id": TREE}})
    with pytest.raises(GitError, match="geändert"):
        writer.merge()
    api({**info, "state": "merged", "merge_commit_sha": TREE})
    assert writer.merge() == TREE
    api(BRANCH, [blob(), {"path": "public/dir", "type": "tree", "mode": "040000"}])
    with pytest.raises(GitError, match="geändert"):
        writer.prepare({"dir": b"foo"})
    guard.assert_not_called()


def test_read_only_assets_for_review(repo, api):
    files = {"downloads/prices.csv": b"price", "data.json": b"{}", "no-extension": b"data"}
    entries = [blob(), *(blob("public/" + k, v) for k, v in files.items()), blob("public/.env")]
    api(BRANCH, entries, HTML, *files.values())
    _, workspace, assets = GitReader(repo).checkout(writable=None)
    assert assets == files
    assert workspace.list_files() == ["index.html"]
    links = parse_structure('<a href="downloads/prices.csv">Preise</a>')
    assert not review.missing("/", links, assets)
    api(BRANCH, entries, HTML)
    _, workspace, assets = GitReader(repo).checkout(writable=None, include_assets=False)
    assert workspace.list_files() == ["index.html"]
    assert not assets


@pytest.mark.parametrize("manifest", ["statichub.templates.json", ".statichub/templates.json"])
def test_template_git(repo, api, manifest):
    files = {
        manifest: b'{"version":1,"pages":{"index.html":{}}}',
        "_data/site.json": b"{}",
        "_pages/index.html": HTML,
        "_includes/header.html": HTML,
        "_pages/unused.html": HTML,
        "public/media/a.js": b"asset",
        "credentials.json": b"private",
    }
    api(BRANCH, [blob("public/" + p, v) for p, v in files.items()], *files.values())
    inventory, workspace, _ = GitReader(repo).checkout(writable=None)
    assert inventory.pages == {"/": "_pages/index.html"}
    for path in (manifest, "_data/site.json", "_includes/header.html"):
        assert workspace.read_file(path).content == files[path].decode()
        workspace.replace_file(path, workspace.read_file(path).sha256, "changed")
    for path in ("credentials.json", "public/media/a.js"):
        assert path not in workspace.list_files()
        with pytest.raises(ValueError, match="Gesperrter"):
            workspace.create_file(path, "x")
    assert inventory.media_paths == ["/media/a.js"]
    assert inventory.git_files({"media/new.png": b"img"}) == {"public/media/new.png": b"img"}
    with pytest.raises(GitError, match="existiert"):
        inventory.git_files({"media/a.js": b"overwrite"})
    with pytest.raises(GitError, match="Medienverwaltung"):
        inventory.git_files({"public/media/new.js": b"bypass"})


def test_template_publication(repo, api):
    repo.webroot = ""
    manifest = b'{"version":1,"pages":{"index.html":{}}}'
    header = "_includes/header.html"
    conn = api(
        BRANCH,
        [blob("_pages/index.html"), blob(header), blob("statichub.templates.json", manifest)],
        manifest,
        {"id": "e" * 40, "parent_ids": [COMMIT]},
        {"iid": 7},
    )
    writer = Publisher(repo, Publication(base=COMMIT, turn=uuid.uuid4()), Mock())
    writer.prepare({header: b"{{.Site.title}}", "media/new.png": b"image"})
    actions = json.loads(conn.request.call_args_list[-2].kwargs["body"])["actions"]
    assert [a["file_path"] for a in actions] == [header, "public/media/new.png"]
    assert base64.b64decode(actions[0]["content"]) == b"{{.Site.title}}"


@pytest.mark.parametrize(
    "manifest", [b"invalid", b'{"pages":{}}', b'{"pages":{"missing.html":{}}}']
)
def test_bad_template_inventory(repo, api, manifest):
    api(
        BRANCH,
        [blob("public/statichub.templates.json", manifest), blob("public/_pages/index.html")],
        manifest,
    )
    reader = GitReader(repo)
    with pytest.raises(GitError, match="Template"):
        reader.inventory()


def test_merge_method_and_comment(repo, api, db):
    repo.provider = "github"
    job = Publication(base=COMMIT, turn=uuid.uuid4())
    writer = Publisher(repo, job, Mock())
    assert writer.comment == ""
    api({"allow_merge_commit": False, "allow_squash_merge": False}, {})
    assert writer.merge_method() == "rebase"
    assert writer.merge_method() == "merge"
    review = Mock(pages=2)
    review.suggestion.summary = "@team [skip ci] #12\n/merge"
    text = comment(review)
    assert "geprüft und freigegeben" in text
    assert "2 Seiten" in text
    for active in ("@team", "[skip ci]", "#12", "\n/merge"):
        assert active not in text


def test_private_metadata_in_editor(repo, api):
    files = {
        ".statichub/templates.json": b'{"version":1,"pages":{"index.html":{}}}',
        "_pages/index.html": HTML,
        ".statichub/sources/calendar.json": b"{}",
        ".statichub/preview/calendar.json": b"[]",
    }
    entries = [blob("public/" + p, v) for p, v in files.items()]
    api(BRANCH, [*entries, blob("public/.statichub/other.json")], *files.values())
    _, workspace, assets = GitReader(repo).checkout(writable=None)
    assert set(assets) == {".statichub/sources/calendar.json", ".statichub/preview/calendar.json"}
    with pytest.raises(ValueError, match="Zweites"):
        workspace.create_file("statichub.templates.json", "{}")
    with pytest.raises(ValueError, match="Gesperrter"):
        workspace.create_file(".statichub/sources/other.json", "{}")
    api(BRANCH, [*entries, blob("public/statichub.templates.json")])
    with pytest.raises(GitError, match="schließen sich aus"):
        GitReader(repo).inventory()


def test_hugo_metadata_selects_project_without_exposing_sources(repo, api):
    entries = [
        blob("public/.statichub/hugo.json"),
        blob("public/.statichub/sources/events.json"),
        blob("public/.env"),
        blob("public/layouts/index.html"),
    ]
    api(BRANCH, entries)
    inventory = GitReader(repo).inventory()
    assert inventory.kind == "hugo"
    assert dict(inventory.project_files()) == {"layouts/index.html": oid(HTML)}
