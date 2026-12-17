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
