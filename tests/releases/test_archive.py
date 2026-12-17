"""Tests der sicheren Archiv-Extraktion."""

import io
import stat
import tarfile
from pathlib import Path
from typing import Any

import pytest

from apps.releases.archive import detect_type, extract_archive, safe_relative_path
from apps.releases.errors import InvalidArchiveError

from .helpers import SITE, make_tar, make_zip


def _write(tmp_path: Path, data: bytes) -> tuple[Path, Path]:
    archive = tmp_path / "a.bin"
    archive.write_bytes(data)
    target = tmp_path / "out"
    target.mkdir()
    return archive, target


@pytest.mark.parametrize("maker", [make_zip, make_tar])
def test_extracts_site(tmp_path: Path, maker: object) -> None:
    archive, target = _write(tmp_path, maker(SITE))  # type: ignore[operator]
    result = extract_archive(archive, target)
    assert result.file_count == 3
    assert (target / "kontakt" / "index.html").read_bytes() == b"<h1>Kontakt</h1>"
    assert result.total_bytes == sum(len(v) for v in SITE.values())


def _extract(tmp_path: Path, name: str, data: bytes) -> str:
    base = tmp_path / name
    base.mkdir()
    archive, target = _write(base, data)
    return extract_archive(archive, target).content_hash


def test_hash_is_format_independent_and_content_sensitive(tmp_path: Path) -> None:
    zip_hash = _extract(tmp_path, "z", make_zip(SITE))
    assert zip_hash == _extract(tmp_path, "t", make_tar(SITE))
    assert zip_hash != _extract(tmp_path, "c", make_zip({**SITE, "a.css": b"y{}"}))


@pytest.mark.parametrize(
    "name",
    [
        "../evil.html",
        "a/../../evil.html",
        "/etc/passwd",
        "C:/x.html",
        "a\\b.html",
        "",
        "..",
        "a/\x00b",
    ],
)
def test_unsafe_paths_rejected(name: str) -> None:
    with pytest.raises(InvalidArchiveError):
        safe_relative_path(name)


def test_path_normalization() -> None:
    assert safe_relative_path("./a//b/./c.html").as_posix() == "a/b/c.html"


def test_path_too_long_or_deep() -> None:
    with pytest.raises(InvalidArchiveError):
        safe_relative_path("a/" * 40 + "x")
    with pytest.raises(InvalidArchiveError):
        safe_relative_path("x" * 2000)


@pytest.mark.parametrize("maker", [make_zip, make_tar])
def test_traversal_in_archive_rejected(tmp_path: Path, maker: object) -> None:
    archive, target = _write(tmp_path, maker({"../evil.html": b"x"}))  # type: ignore[operator]
    with pytest.raises(InvalidArchiveError):
        extract_archive(archive, target)
    assert not (tmp_path / "evil.html").exists()


def test_zip_symlink_rejected(tmp_path: Path) -> None:
    data = make_zip({"index.html": b"x"}, extra=[("link", stat.S_IFLNK | 0o777, b"/etc/passwd")])
    archive, target = _write(tmp_path, data)
    with pytest.raises(InvalidArchiveError, match="Eintragstyp"):
        extract_archive(archive, target)


@pytest.mark.parametrize(
    "kind", [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE]
)
def test_tar_special_members_rejected(tmp_path: Path, kind: bytes) -> None:
    info = tarfile.TarInfo("link")
    info.type = kind
    info.linkname = "/etc/passwd"
    archive, target = _write(tmp_path, make_tar({"index.html": b"x"}, members=[info]))
    with pytest.raises(InvalidArchiveError, match="Eintragstyp"):
        extract_archive(archive, target)


def test_tar_directory_members_allowed(tmp_path: Path) -> None:
    info = tarfile.TarInfo("assets")
    info.type = tarfile.DIRTYPE
    archive, target = _write(tmp_path, make_tar({"assets/a.css": b"x"}, members=[info]))
    assert extract_archive(archive, target).file_count == 1


def test_zip_directory_entries_allowed(tmp_path: Path) -> None:
    data = make_zip({"index.html": b"x", "empty/": b""})
    archive, target = _write(tmp_path, data)
    assert extract_archive(archive, target).file_count == 1
    assert (target / "empty").is_dir()


def test_duplicate_entries_rejected(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tf:
        for _ in range(2):
            info = tarfile.TarInfo("index.html")
            info.size = 1
            tf.addfile(info, io.BytesIO(b"x"))
    archive, target = _write(tmp_path, buffer.getvalue())
    with pytest.raises(InvalidArchiveError, match="Doppelter"):
        extract_archive(archive, target)


def test_file_directory_conflict_rejected(tmp_path: Path) -> None:
    archive, target = _write(tmp_path, make_tar({"a": b"x", "a/b.html": b"y"}))
    with pytest.raises((InvalidArchiveError, NotADirectoryError, FileExistsError)):
        extract_archive(archive, target)


def test_empty_archive_rejected(tmp_path: Path) -> None:
    archive, target = _write(tmp_path, make_zip({}))
    with pytest.raises(InvalidArchiveError, match="keine Dateien"):
        extract_archive(archive, target)


def test_unknown_type_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "x"
    archive.write_bytes(b"not an archive")
    with pytest.raises(InvalidArchiveError, match="Archivformat"):
        detect_type(archive)


@pytest.mark.parametrize("maker", [make_zip, make_tar])
def test_truncated_rejected(tmp_path: Path, maker: object) -> None:
    data = maker({"index.html": bytes(range(256)) * 400})  # type: ignore[operator]
    archive, target = _write(tmp_path, data[: len(data) // 2])
    with pytest.raises(InvalidArchiveError):
        extract_archive(archive, target)


def test_limits(tmp_path: Path, settings: Any) -> None:
    settings.UNPACKED_MAX_FILES = 2
    archive, target = _write(tmp_path, make_zip(SITE))
    with pytest.raises(InvalidArchiveError, match="Zu viele"):
        extract_archive(archive, target)


def test_total_size_limit(tmp_path: Path, settings: Any) -> None:
    settings.UNPACKED_MAX_BYTES = 10
    archive, target = _write(tmp_path, make_zip({"x.html": b"a" * 100}))
    with pytest.raises(InvalidArchiveError, match="Gesamtgröße"):
        extract_archive(archive, target)


def test_single_file_size_limit(tmp_path: Path, settings: Any) -> None:
    settings.UNPACKED_MAX_FILE_BYTES = 10
    archive, target = _write(tmp_path, make_zip({"x.html": b"a" * 100}))
    with pytest.raises(InvalidArchiveError, match="zu groß"):
        extract_archive(archive, target)
