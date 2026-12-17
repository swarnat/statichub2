"""Grenzwerte und exakte Meldungen der Archiv-Extraktion.

Ergebnis des Mutation-Testings (`uv run mutmut run`): Diese Tests töten die Mutanten, die die
vorhandenen Tests überlebt haben: verschobene Grenzen, vertauschte Bit-Operationen, fehlende
Dateimodi und veränderte Fehlertexte.
"""

import hashlib
import os
import struct
import zipfile
from pathlib import Path
from typing import Any

import pytest

from apps.releases import archive as archive_module
from apps.releases.archive import detect_type, extract_archive, safe_relative_path
from apps.releases.errors import InvalidArchiveError

from .helpers import make_tar, make_zip


def _run(tmp_path: Path, data: bytes, pre: dict[str, bytes] | None = None) -> tuple[Path, Any]:
    archive = tmp_path / "a.bin"
    archive.write_bytes(data)
    target = tmp_path / "out"
    target.mkdir()
    for name, content in (pre or {}).items():
        (target / name).write_bytes(content)
    return target, lambda: extract_archive(archive, target)


def _message(call: Any) -> str:
    with pytest.raises(InvalidArchiveError) as exc:
        call()
    return str(exc.value)


def test_detect_type_names_and_message(tmp_path: Path) -> None:
    (tmp_path / "z").write_bytes(make_zip({"a": b"x"}))
    (tmp_path / "t").write_bytes(make_tar({"a": b"x"}))
    (tmp_path / "u").write_bytes(b"nope")
    assert detect_type(tmp_path / "z") == "zip"
    assert detect_type(tmp_path / "t") == "tar.gz"
    assert _message(lambda: detect_type(tmp_path / "u")) == (
        "Unbekanntes Archivformat. Erlaubt sind zip und tar.gz."
    )


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("", "Ungültiger Dateipfad im Archiv: ''"),
        ("a\\b", "Ungültiger Dateipfad im Archiv: 'a\\\\b'"),
        ("/etc/passwd", "Absoluter Pfad im Archiv: '/etc/passwd'"),
        ("C:/x", "Absoluter Pfad im Archiv: 'C:/x'"),
        ("a/../b", "Ungültiger Dateipfad im Archiv: 'a/../b'"),
        ("./", "Ungültiger Dateipfad im Archiv: './'"),
    ],
)
def test_safe_relative_path_messages(name: str, text: str) -> None:
    assert _message(lambda: safe_relative_path(name)) == text


def test_path_length_and_depth_limits_are_inclusive() -> None:
    longest = "a" * 1024
    assert safe_relative_path(longest).as_posix() == longest
    assert "zu lang" in _message(lambda: safe_relative_path("a" * 1025))
    deepest = "/".join(["d"] * 32)
    assert safe_relative_path(deepest).as_posix() == deepest
    assert "zu tief" in _message(lambda: safe_relative_path("/".join(["d"] * 33)))


def test_long_name_is_cut_to_80_characters_in_the_message() -> None:
    message = _message(lambda: safe_relative_path("b" * 2000))
    assert message == f"Dateipfad zu lang oder zu tief: {'b' * 80!r}"


def test_dot_and_empty_segments_do_not_count_as_depth() -> None:
    name = "a" + "/" * 40 + "./" * 40 + "b"
    assert safe_relative_path(name).as_posix() == "a/b"


def test_nested_files_without_directory_entries_and_modes(tmp_path: Path) -> None:
    old = os.umask(0)
    try:
        target, run = _run(tmp_path, make_zip({"a/b/c/index.html": b"x"}))
        run()
    finally:
        os.umask(old)
    assert (target / "a/b/c/index.html").read_bytes() == b"x"
    assert (target / "a/b/c/index.html").stat().st_mode & 0o777 == 0o644
    assert (target / "a/b").stat().st_mode & 0o777 == 0o755


def test_nested_directory_entries_are_created(tmp_path: Path) -> None:
    old = os.umask(0)
    try:
        target, run = _run(tmp_path, make_zip({"x/y/z/": b"", "index.html": b"x"}))
        run()
    finally:
        os.umask(old)
    assert (target / "x/y/z").stat().st_mode & 0o777 == 0o755


def test_content_hash_has_a_defined_format(tmp_path: Path) -> None:
    _, run = _run(tmp_path, make_zip({"b.txt": b"zwei", "a.txt": b"eins"}))
    expected = hashlib.sha256()
    for key, data in (("a.txt", b"eins"), ("b.txt", b"zwei")):
        expected.update(f"{key}\x00{len(data)}\x00{hashlib.sha256(data).hexdigest()}\n".encode())
    assert run().content_hash == expected.hexdigest()


def test_existing_target_file_is_a_conflict_and_is_not_overwritten(tmp_path: Path) -> None:
    _, run = _run(tmp_path, make_zip({"index.html": b"neu"}), pre={"index.html": b"alt"})
    assert _message(run) == "Pfadkonflikt im Archiv: index.html"
    assert (tmp_path / "out" / "index.html").read_bytes() == b"alt"


def test_symlink_at_destination_is_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"geheim")
    target, run = _run(tmp_path, make_zip({"link.txt": b"neu"}))
    (target / "link.txt").symlink_to(outside)
    assert "Pfadkonflikt" in _message(run)
    assert outside.read_bytes() == b"geheim"


def test_limits_are_inclusive_and_sizes_accumulate_over_chunks(
    tmp_path: Path, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(archive_module, "_CHUNK", 4)
    settings.UNPACKED_MAX_FILE_BYTES = 10
    settings.UNPACKED_MAX_BYTES = 20
    settings.UNPACKED_MAX_FILES = 2
    fine = tmp_path / "fine"
    fine.mkdir()
    _, ok = _run(fine, make_zip({"a": b"0" * 10, "b": b"1" * 10}))
    assert ok().total_bytes == 20
    big = tmp_path / "big"
    big.mkdir()
    _, too_big = _run(big, make_zip({"a": b"0" * 11}))
    assert _message(too_big) == "Datei zu groß: a"
    total = tmp_path / "total"
    total.mkdir()
    _, too_much = _run(total, make_zip({"a": b"0" * 10, "b": b"1" * 11}))
    assert _message(too_much) in {
        "Datei zu groß: b",
        "Entpackte Gesamtgröße überschreitet das Limit.",
    }
    many = tmp_path / "many"
    many.mkdir()
    _, too_many = _run(many, make_zip({"a": b"x", "b": b"x", "c": b"x"}))
    assert _message(too_many) == "Zu viele Dateien im Archiv."


def test_total_limit_message_is_exact(tmp_path: Path, settings: Any) -> None:
    settings.UNPACKED_MAX_BYTES = 5
    _, run = _run(tmp_path, make_zip({"a": b"123", "b": b"456"}))
    assert _message(run) == "Entpackte Gesamtgröße überschreitet das Limit."


def test_empty_and_corrupt_archives_have_exact_messages(tmp_path: Path) -> None:
    _, empty = _run(tmp_path, make_zip({"d/": b""}))
    assert _message(empty) == "Das Archiv enthält keine Dateien."
    broken = tmp_path / "broken"
    broken.mkdir()
    _, corrupt = _run(broken, make_zip({"a": b"x" * 500})[:-30])
    assert _message(corrupt) == "Das Archiv ist beschädigt oder unvollständig."


def _encrypted_zip() -> bytes:
    data = bytearray(make_zip({"a.txt": b"hallo"}))
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        position = data.index(signature)
        flags = struct.unpack_from("<H", data, position + offset)[0]
        struct.pack_into("<H", data, position + offset, flags | 0x1)
    return bytes(data)


def test_encrypted_zip_is_rejected_with_exact_message(tmp_path: Path) -> None:
    _, run = _run(tmp_path, _encrypted_zip())
    assert _message(run) == "Verschlüsselte Archive sind nicht erlaubt."


def test_other_zip_flag_bits_do_not_count_as_encryption(tmp_path: Path) -> None:
    data = bytearray(make_zip({"a.txt": b"hallo"}))
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        position = data.index(signature)
        flags = struct.unpack_from("<H", data, position + offset)[0]
        struct.pack_into("<H", data, position + offset, (flags | 0x2) & ~0x1)
    with zipfile.ZipFile(__import__("io").BytesIO(bytes(data))) as zf:
        assert zf.infolist()[0].flag_bits & 0x2
    target, run = _run(tmp_path, bytes(data))
    assert run().file_count == 1
    assert (target / "a.txt").read_bytes() == b"hallo"
