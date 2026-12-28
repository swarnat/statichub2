"""Freigaben, Dateigrenzen und veraltete Bearbeitungen."""

import pytest

from apps.editor.workspace import MAX_FILE_BYTES, Workspace


def test_targeted_change_and_reread():
    sources = {"index.html": "old", "contact/index.html": "old"}
    ws = Workspace(sources, writable=frozenset({"index.html"}))
    assert ws.search_text("old") == ["contact/index.html", "index.html"]
    with pytest.raises(ValueError, match="neu lesen"):
        ws.replace_text("index.html", "old", "new")
    original = ws.read_file("index.html")
    with pytest.raises(ValueError, match="neu lesen"):
        ws.replace_file("index.html", "wrong", "new")
    ws.replace_text("index.html", "old", "new")
    assert ws.changes() == {"index.html": "new"}
    assert sources["index.html"] == "old"
    with pytest.raises(ValueError, match="neu lesen"):
        ws.replace_file("index.html", original.sha256, "lost")
    updated = ws.read_file("index.html")
    ws.replace_file("index.html", updated.sha256, "old")
    assert not ws.changes()
    ws.read_file("contact/index.html")
    with pytest.raises(PermissionError):
        ws.replace_text("contact/index.html", "old", "new")
    with pytest.raises(PermissionError):
        ws.create_file("new.html", "hello")


def test_create_and_limits():
    ws = Workspace({}, writable=None)
    ws.create_file("nested/new.html", "aaa")
    with pytest.raises(FileExistsError):
        ws.create_file("nested/new.html", "overwrite")
    ws.read_file("nested/new.html")
    for term in ("", "b", "aa", "a"):
        with pytest.raises(ValueError, match="eindeutig"):
            ws.replace_text("nested/new.html", term, "b")
    with pytest.raises(ValueError, match="Leere"):
        ws.search_text("")
    for content in ("x" * (MAX_FILE_BYTES + 1), "x\x00"):
        with pytest.raises(ValueError, match="Dateiinhalt"):
            ws.create_file("bad.js", content)
    assert ws.changes() == {"nested/new.html": "aaa"}


@pytest.mark.parametrize(
    "name",
    [
        "../outside.html",
        "/etc/test.html",
        "a//test.html",
        "./test.html",
        "a/../test.html",
        ".git/index.html",
        "a/.secret.js",
        "media/new.js",
        "a\\index.css",
        "foo.yaml",
        "x\n.css",
    ],
)
def test_paths_even_without_scope_limit(name):
    workspace = Workspace({}, writable=None)
    with pytest.raises(ValueError, match="Quellpfad"):
        workspace.create_file(name, "invalid")
