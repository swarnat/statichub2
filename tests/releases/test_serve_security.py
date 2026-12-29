"""Sicherheit der Dateiauflösung: kein Open Redirect, kein Header-Splitting, kein Ausbruch."""

from pathlib import Path

import pytest

from apps.releases.serve import resolve_revision_path


@pytest.fixture
def webroot(tmp_path: Path) -> Path:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "index.html").write_text("x")
    (tmp_path / "a b").mkdir()
    (tmp_path / "a b" / "index.html").write_text("x")
    (tmp_path / "index.html").write_text("x")
    return tmp_path


@pytest.mark.parametrize("path", ["docs", "/docs", "//docs", "///docs", "docs//"])
def test_directory_redirect_is_always_a_single_slash_path(webroot: Path, path: str) -> None:
    result = resolve_revision_path(webroot, path)
    if isinstance(result, str):
        assert result == "/docs/"
        assert not result.startswith("//")


def test_double_slash_prefix_cannot_become_a_foreign_host_redirect(webroot: Path) -> None:
    """`//docs` darf nicht zu `//docs/` werden (das wäre ein Redirect auf den Host `docs`)."""
    result = resolve_revision_path(webroot, "//docs")
    assert result != "//docs/"


def test_redirect_target_is_percent_encoded(webroot: Path) -> None:
    assert resolve_revision_path(webroot, "a b") == "/a%20b/"


@pytest.mark.parametrize(
    "path", ["docs\r\nSet-Cookie: x=1", "docs\nX: y", "a\rb", "a\x00b", "a\x7fb", "a\tb"]
)
def test_control_characters_are_rejected(webroot: Path, path: str) -> None:
    assert resolve_revision_path(webroot, path) is None


def test_backslash_cannot_smuggle_a_host(webroot: Path) -> None:
    (webroot / "evil.com").mkdir()
    result = resolve_revision_path(webroot, "/\\evil.com")
    assert result is None or (
        isinstance(result, str) and result.startswith("/") and "\\" not in result
    )


def test_traversal_is_still_blocked(webroot: Path) -> None:
    assert resolve_revision_path(webroot, "../../etc/passwd") is None


def test_serve_refuses_non_relative_redirect_targets(
    webroot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Zweite Verteidigungslinie: Selbst ein fehlerhaftes Ziel wird nie ausgeliefert."""
    from django.http import Http404  # noqa: PLC0415

    from apps.releases import serve  # noqa: PLC0415

    for bad in ("//evil.example/", "https://evil.example/", "/\\evil.example/"):
        monkeypatch.setattr(serve, "resolve_revision_path", lambda *_a, target=bad: target)
        with pytest.raises(Http404):
            serve.serve_revision_file(webroot, "x")
    monkeypatch.setattr(serve, "resolve_revision_path", lambda *_a: "/docs/")
    assert serve.serve_revision_file(webroot, "x").status_code == 301


def test_review_server_never_redirects_to_foreign_hosts(
    webroot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import http.client  # noqa: PLC0415

    from apps.reviews import render  # noqa: PLC0415

    monkeypatch.setattr(render, "resolve_revision_path", lambda *_a: "//evil.example/")
    server = render.ReviewServer({"abc": webroot})
    server.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        conn.request("GET", "/x", headers={"Host": "abc.localhost"})
        response = conn.getresponse()
        assert response.status == 404
        assert response.getheader("Location") is None
        conn.close()
    finally:
        server.stop()


WEB_TYPES = [
    ("bild.webp", "image/webp"),
    ("BILD.WEBP", "image/webp"),
    ("schrift.woff2", "font/woff2"),
    ("schrift.woff", "font/woff"),
    ("schrift.ttf", "font/ttf"),
    ("schrift.otf", "font/otf"),
    ("style.css", "text/css"),
    ("daten.unbekannt", "application/octet-stream"),
]


@pytest.mark.parametrize(("name", "expected"), WEB_TYPES)
def test_content_type_does_not_depend_on_system_files(
    webroot: Path, monkeypatch: pytest.MonkeyPatch, name: str, expected: str
) -> None:
    """Im Docker-Image fehlt `/etc/mime.types`. Bilder würden sonst heruntergeladen."""
    import http.client  # noqa: PLC0415
    import mimetypes  # noqa: PLC0415

    from apps.releases.serve import serve_revision_file  # noqa: PLC0415
    from apps.reviews.render import ReviewServer  # noqa: PLC0415

    monkeypatch.setattr(mimetypes, "guess_type", mimetypes.MimeTypes().guess_type)
    (webroot / name).write_bytes(b"x")
    response = serve_revision_file(webroot, name)
    assert response["Content-Type"] == expected
    assert response["X-Content-Type-Options"] == "nosniff"
    response.close()

    server = ReviewServer({"abc": webroot})
    server.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        conn.request("GET", f"/{name}", headers={"Host": "abc.localhost"})
        assert conn.getresponse().getheader("Content-Type") == expected
        conn.close()
    finally:
        server.stop()
