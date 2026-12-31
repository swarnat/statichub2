"""Hugo-Themes als Git-Submodul: Zieladresse, Token-Trennung, Archivprüfung und echter Build."""

import io
import json
import tarfile
from unittest.mock import Mock

import pytest

from apps.editor import git, hugo, submodules
from apps.editor.git import GitError, GitReader
from apps.editor.git_write import Publisher
from apps.editor.models import Publication, SourceRepository
from apps.functions.crypto import encrypt, generate_key

COMMIT = "a" * 40
THEME = "b" * 40
TREE = "c" * 40
API = "https://git.example.org/api/v4"
PAGE = "content/about.md"
SITE = {
    "hugo.toml": b'baseURL="https://site.example.org/"\ntheme="simple"',
    PAGE: b"---\ntitle: About\n---\nText.",
}
LAYOUT = b"<html><title>{{ .Title }}</title><body>{{ .Content }}</body></html>"
FILES = {"layouts/_default/single.html": LAYOUT, "static/theme.css": b"body{}"}
EXTRA = {"exampleSite/hugo.toml": b"x", ".github/ci.yml": b"x", "images/tn.png": b"x"}
GITHUB_URL = "https://github.com/example/simple.git"
ARCHIVE = "https://codeload.github.com/example/simple/legacy.tar.gz/" + THEME


def entry(path: str, data: bytes = b"", mode: str = "100644", kind: str = "blob") -> dict[str, str]:
    return {"path": path, "type": kind, "mode": mode, "id": submodules.blob_oid(data)}


def link(path: str = "themes/simple") -> dict[str, str]:
    return {"path": path, "type": "commit", "mode": "160000", "id": THEME}


def archive(files: dict[str, bytes]) -> bytes:
    target = io.BytesIO()
    with tarfile.open(fileobj=target, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(f"simple-{THEME}/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        extra = tarfile.TarInfo(f"simple-{THEME}/static/link.css")
        extra.type = tarfile.SYMTYPE
        extra.linkname = "/etc/passwd"
        tar.addfile(extra)
    return target.getvalue()


def modules(url: str, path: str = "themes/simple") -> bytes:
    return f'[submodule "theme"]\n\tpath = {path}\n\turl = {url}\n'.encode()


class Server:
    """Antworten je Host und Pfad. Jede Anfrage samt Headern wird festgehalten."""

    def __init__(self) -> None:
        self.routes: dict[str, object] = {}
        self.calls: list[tuple[str, dict[str, str]]] = []

    def connection(self, netloc, **_kwargs):
        connection = Mock()

        def request(_method, path, *, headers, **_kw):
            url = f"https://{netloc}{path}"
            self.calls.append((url, headers))
            body = next((v for k, v in self.routes.items() if url.startswith(k)), None)
            response = Mock(status=404 if body is None else 200)
            response.getheader.return_value = None
            if isinstance(body, str):
                response.status = 302
                response.getheader.return_value = body
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            response.read.side_effect = lambda limit: data[:limit]
            connection.getresponse.return_value = response

        connection.request.side_effect = request
        return connection

    def hosts(self) -> dict[str, bool]:
        """Host → ob irgendeine Anfrage Zugangsdaten enthielt."""
        result: dict[str, bool] = {}
        for url, headers in self.calls:
            host = url.split("/")[2]
            secret = "dummy-key" in str(headers) + url
            result[host] = result.get(host, False) or secret
        return result


@pytest.fixture
def server(monkeypatch):
    server = Server()
    monkeypatch.setattr("http.client.HTTPSConnection", server.connection)
    return server


@pytest.fixture
def repo(settings):
    settings.EDITOR_ENDPOINTS = [API]
    settings.SECRETS_KEY = generate_key()
    return SourceRepository(
        endpoint=API,
        provider="gitlab",
        project="group/site",
        branch="main",
        ciphertext=encrypt("dummy-key"),
    )


def gitlab(server: Server, url: str, entries: list[dict[str, str]] | None = None) -> None:
    base = f"{API}/projects/group%2Fsite/repository"
    server.routes |= {
        f"{base}/branches/": {"commit": {"id": COMMIT}},
        f"{base}/tree": [
            *(entry(p, d) for p, d in SITE.items()),
            *(entries if entries is not None else [link()]),
        ],
        f"{base}/files/%2Egitmodules/raw?ref={COMMIT}": modules(url),
    }
    for data in SITE.values():
        server.routes[f"{base}/blobs/{submodules.blob_oid(data)}/raw"] = data


def github(
    server: Server, files: dict[str, bytes], packed: dict[str, bytes], *extra: dict[str, str]
) -> None:
    base = "https://api.github.com/repos/example/simple"
    tree = [entry(p, d) for p, d in files.items()]
    tree += [entry("static", mode="040000", kind="tree"), *extra]
    server.routes |= {
        f"{base}/git/trees/{THEME}?recursive=1": {"tree": tree, "truncated": False},
        f"{base}/tarball/{THEME}": ARCHIVE,
        ARCHIVE: archive(packed),
    }
    for data in files.values():
        server.routes[f"{base}/git/blobs/{submodules.blob_oid(data)}"] = data


def test_public_theme_builds_without_token(repo, server, hugo_socket):
    """GitLab-Website mit GitHub-Theme: Das GitLab-Token bleibt beim eigenen Server."""
    gitlab(server, GITHUB_URL)
    github(server, FILES | EXTRA, FILES | EXTRA)
    inventory, workspace, assets = GitReader(repo).checkout(writable=None)
    assert inventory.submodules == {"themes/simple": THEME}
    themed = {p: d for p, d in assets.items() if p.startswith("themes/")}
    assert themed == {f"themes/simple/{p}": d for p, d in FILES.items()}
    assert workspace.list_files() == [PAGE, "hugo.toml"]
    assert server.hosts() == {
        "git.example.org": True,
        "api.github.com": False,
        "codeload.github.com": False,
    }
    assert not any("/git/blobs/" in url for url, _ in server.calls)
    output, pages = hugo.build(assets | {p: SITE[p] for p in workspace.list_files()})
    assert pages == {"/about/": PAGE}
    assert b"Text." in output["about/index.html"]
    assert output["theme.css"] == b"body{}"


def test_text_only_checkout_skips_theme(repo, server):
    gitlab(server, GITHUB_URL)
    GitReader(repo).checkout(writable=None, include_assets=False)
    assert server.hosts() == {"git.example.org": True}


def test_same_server_uses_token(repo, server):
    """Relative Adresse, Projektverzeichnis und Archiv der eigenen GitLab-Instanz."""
    repo.webroot = "site"
    gitlab(server, "")
    base = f"{API}/projects/group%2Fsite/repository"
    theme = f"{API}/projects/group%2Fthemes%2Fsimple/repository"
    server.routes[f"{base}/tree"] = [
        *(entry(f"site/{p}", d) for p, d in SITE.items()),
        link("site/themes/simple"),
    ]
    server.routes[f"{base}/files/%2Egitmodules/raw?ref={COMMIT}"] = modules(
        "../themes/simple.git", "site/themes/simple"
    )
    server.routes[f"{theme}/tree"] = [entry(p, d) for p, d in FILES.items()]
    server.routes[f"{theme}/archive.tar.gz?sha={THEME}"] = archive(FILES)
    _, _, assets = GitReader(repo).checkout(writable=None)
    assert assets["themes/simple/static/theme.css"] == b"body{}"
    assert server.hosts() == {"git.example.org": True}


def test_github_parent(repo, server):
    """Private Themes: Token an die API, nie an den Archivserver."""
    repo.provider, repo.endpoint, repo.project = "github", "", "example/site"
    base = "https://api.github.com/repos/example/site"
    tree = [{**item, "sha": item["id"]} for item in [entry(p, d) for p, d in SITE.items()]]
    server.routes = {
        f"{base}/branches/main": {"commit": {"sha": COMMIT, "commit": {"tree": {"sha": TREE}}}},
        f"{base}/git/trees/{TREE}": {"tree": [*tree, link()], "truncated": False},
        f"{base}/contents/.gitmodules?ref={COMMIT}": modules("git@github.com:example/simple.git"),
    }
    for data in SITE.values():
        server.routes[f"{base}/git/blobs/{submodules.blob_oid(data)}"] = data
    github(server, FILES, FILES)
    _, _, assets = GitReader(repo).checkout(writable=None)
    assert "themes/simple/static/theme.css" in assets
    assert server.hosts() == {"api.github.com": True, "codeload.github.com": False}


@pytest.mark.parametrize("packed", [{}, {"static/theme.css": b"tampered"}])
def test_missing_or_changed_archive_files_use_blobs(repo, server, packed):
    gitlab(server, GITHUB_URL)
    github(server, FILES, packed)
    _, _, assets = GitReader(repo).checkout(writable=None)
    assert assets["themes/simple/static/theme.css"] == b"body{}"
    assert sum("/git/blobs/" in url for url, _ in server.calls) == len(FILES)


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example.org/a.tar.gz",
        "http://codeload.github.com/a.tar.gz",
        "https://codeload.github.com@evil.example.org/a.tar.gz",
        "/local",
    ],
)
def test_archive_redirect_target(repo, server, target):
    gitlab(server, GITHUB_URL)
    github(server, FILES, FILES)
    server.routes[f"https://api.github.com/repos/example/simple/tarball/{THEME}"] = target
    with pytest.raises(GitError, match="Archiv nicht abrufbar"):
        GitReader(repo).checkout(writable=None)
    assert set(server.hosts()) == {"git.example.org", "api.github.com"}


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.org/a/theme.git",
        "https://git.example.org.evil.example.org/a/theme.git",
        "https://github.com/a/b/c.git",
        "https://github.com/../user",
        "file:///etc/passwd",
        "../../../../theme.git",
        "/srv/theme",
        "https://[bad/a/b",
        "",
    ],
)
def test_rejected_address(repo, server, url):
    gitlab(server, url)
    with pytest.raises(GitError, match="Theme-Submodul themes/simple") as exc:
        GitReader(repo).checkout(writable=None)
    assert set(server.hosts()) == {"git.example.org"}
    assert "evil" not in str(exc.value)


def test_private_theme_without_access(repo, server):
    gitlab(server, GITHUB_URL)
    with pytest.raises(GitError, match=r"Theme-Submodul themes/simple: .*HTTP 404"):
        GitReader(repo).checkout(writable=None)


def test_broken_archive_and_limits(repo, server, monkeypatch):
    gitlab(server, GITHUB_URL)
    github(server, FILES, FILES)
    server.routes[ARCHIVE] = b"no archive"
    with pytest.raises(GitError, match="Ungültige Antwort"):
        GitReader(repo).checkout(writable=None)
    server.routes[ARCHIVE] = archive(FILES)
    monkeypatch.setattr(submodules, "MAX_SCAN", 1)
    with pytest.raises(GitError, match="Theme-Submodul"):
        GitReader(repo).checkout(writable=None)
    monkeypatch.undo()
    monkeypatch.setattr("http.client.HTTPSConnection", server.connection)
    monkeypatch.setattr(git, "MAX_TOTAL", sum(map(len, SITE.values())) + 10)
    with pytest.raises(GitError, match="Größenlimit"):
        GitReader(repo).checkout(writable=None)


@pytest.mark.parametrize(
    "extra",
    [
        entry("static/link", mode="120000"),
        {**link("assets/vendor/lib"), "id": COMMIT},
        entry("static//double.css"),
    ],
)
def test_unsafe_theme_entries(repo, server, extra):
    gitlab(server, GITHUB_URL)
    github(server, FILES, FILES, extra)
    with pytest.raises(GitError, match="Theme-Submodul"):
        GitReader(repo).checkout(writable=None)


def test_harmless_theme_links_are_ignored(repo, server):
    gitlab(server, GITHUB_URL)
    links = [entry("CLAUDE.md", mode="120000"), entry("exampleSite/themes/x", mode="120000")]
    links.append(entry("static/../../../hugo.toml"))
    github(server, FILES, FILES, *links)
    _, _, assets = GitReader(repo).checkout(writable=None)
    assert not any(part in path for path in assets for part in ("CLAUDE", "exampleSite", ".."))


def test_submodule_locations(repo, server):
    """Ausgabeordner stören nicht, bearbeitbare Bereiche und andere Projekttypen bleiben zu."""
    gitlab(server, GITHUB_URL, [link("public"), link("docs/wiki")])
    assert not GitReader(repo).inventory().submodules
    for path in ("content/shared", "assets/vendor", "themes"):
        gitlab(server, GITHUB_URL, [link(path)])
        with pytest.raises(GitError, match="unterhalb von themes"):
            GitReader(repo).inventory()
    gitlab(server, GITHUB_URL, [link(), entry("index.html")])
    repo.project_type = "static"
    with pytest.raises(GitError, match="Submodule sind im Website-Ordner gesperrt"):
        GitReader(repo).inventory()
    repo.project_type = ""
    gitlab(server, GITHUB_URL, [entry("themes/simple", mode="120000")])
    with pytest.raises(GitError, match="gesperrt"):
        GitReader(repo).inventory()


def test_publish_cannot_write_into_submodule(repo, server):
    gitlab(server, GITHUB_URL)
    writer = Publisher(repo, Publication(base=COMMIT), Mock())
    with pytest.raises(GitError, match="an anderer Stelle geändert"):
        writer.prepare({"themes/simple/layouts/x.html": b"x"})


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://user:secret@github.com/a/b.git/", ("github.com", "a/b")),
        ("git@GitHub.com:a/b.git", ("github.com", "a/b")),
        ("ssh://git@git.example.org:2222/a/b.git", ("git.example.org", "a/b")),
        ("https://git.example.org/gitlab/a/b", ("git.example.org", "a/b")),
        ("../b.git", ("git.example.org", "group/b")),
        ("../../x/b.git", ("git.example.org", "x/b")),
    ],
)
def test_locate(url, expected):
    assert submodules.locate(url, "git.example.org", "group/site", "/gitlab") == expected


def test_gitmodules_comments_and_quotes():
    data = b"""# path = ignored
[submodule "theme"] ; Kommentar
\tpath = themes/simple # theme
\turl = https://github.com/example/simple.git ; Quelle
\t# url = https://evil.example.org/x/y
[submodule "other"]
\tpath = "themes/a#b" # Raute im Namen
\turl = "../b.git"
[submodule "incomplete"]
\tpath = themes/none
"""
    assert submodules.parse(data) == {
        "themes/simple": "https://github.com/example/simple.git",
        "themes/a#b": "../b.git",
    }


def test_enterprise_archive(repo, server, settings):
    """Eigene GitHub-Instanz: Archiv nur vom eigenen Server oder dessen codeload-Subdomain."""
    api = "https://ghe.example.org/api/v3"
    settings.EDITOR_ENDPOINTS = [api]
    repo.provider, repo.endpoint, repo.project = "github", api, "example/site"
    reader = GitReader(repo)._submodule_reader("https://ghe.example.org/example/simple")
    tarball = f"{api}/repos/example/simple/tarball/{THEME}"
    server.routes = {
        tarball: "https://codeload.ghe.example.org/x?token=temp",
        "https://codeload.ghe.example.org/x?token=temp": b"data",
    }
    assert reader._archive(THEME) == b"data"
    server.routes[tarball] = ARCHIVE
    with pytest.raises(GitError):
        reader._archive(THEME)
