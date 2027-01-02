"""Kleine Archive dürfen weder Arbeitsspeicher noch Inodes erschöpfen."""

import gzip
import io
import tarfile
import tracemalloc
from pathlib import Path
from typing import Any

import pytest

from apps.editor.submodules import unpack
from apps.releases.archive import Limits, extract_archive, extract_stream
from apps.releases.errors import InvalidArchiveError

from .helpers import make_tar, make_zip

_MIB = 1024 * 1024


def _oversized(kind: bytes) -> bytes:
    """Ein Eintrag, dessen Kopfdaten 64 MiB groß sind."""
    info = tarfile.TarInfo("././@LongLink")
    info.type, info.size = kind, 64 * _MIB
    return info.tobuf(tarfile.GNU_FORMAT) + bytes(64 * _MIB)


def _endless_sparse_table() -> bytes:
    """PAX-Sparse 1.0: Die Tabelle steht in den Dateidaten und wird vorab gelesen."""
    info = tarfile.TarInfo("a.bin")
    info.size = 32 * _MIB
    info.pax_headers = {"GNU.sparse.major": "1", "GNU.sparse.minor": "0"}
    return info.tobuf(tarfile.PAX_FORMAT) + b"99999999\n" + b"0\n" * (16 * _MIB)


ATTACKS = {
    "name": _oversized(tarfile.GNUTYPE_LONGNAME),
    "link": _oversized(tarfile.GNUTYPE_LONGLINK),
    "pax": _oversized(tarfile.XHDTYPE),
    "sparse": _endless_sparse_table(),
}


@pytest.mark.parametrize("attack", ATTACKS)
def test_huge_headers_are_rejected_before_reading_them(tmp_path: Path, attack: str) -> None:
    packed = tmp_path / "a.tar.gz"
    packed.write_bytes(gzip.compress(ATTACKS[attack], 1))
    for name in ("upload", "stream"):
        (tmp_path / name).mkdir()
    limits = Limits(files=10, file_bytes=_MIB, total_bytes=_MIB)
    compressed, stream = packed.read_bytes(), io.BytesIO(ATTACKS[attack])
    tracemalloc.start()
    try:
        with pytest.raises(InvalidArchiveError):
            extract_archive(packed, tmp_path / "upload")
        with pytest.raises(InvalidArchiveError):
            extract_stream(stream, tmp_path / "stream", limits)
        with pytest.raises(tarfile.TarError):
            unpack(compressed, {}, _MIB)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    # 1 MiB Kopfdaten ergeben höchstens rund 500.000 Zahlen einer Sparse-Tabelle.
    assert peak < 48 * _MIB


def test_many_global_headers_are_rejected(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    headers = {f"k{number}": "v" for number in range(200)}
    with tarfile.open(fileobj=buffer, mode="w:gz", pax_headers=headers) as tf:
        tf.addfile(tarfile.TarInfo("index.html"))
    archive = tmp_path / "a.tar.gz"
    archive.write_bytes(buffer.getvalue())
    (tmp_path / "out").mkdir()
    with pytest.raises(InvalidArchiveError):
        extract_archive(archive, tmp_path / "out")


def test_long_names_and_large_files_still_work(tmp_path: Path) -> None:
    long_name = "ä" * 100 + "/" + "b" * 200 + ".txt"
    files = {long_name: b"x", "gross.bin": bytes(5 * _MIB), "index.html": b"ok"}
    archive = tmp_path / "a.tar.gz"
    archive.write_bytes(make_tar(files))
    (tmp_path / "out").mkdir()
    result = extract_archive(archive, tmp_path / "out")
    assert {name: size for name, (size, _) in result.files.items()} == {
        name: len(data) for name, data in files.items()
    }


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("maker", [make_zip, make_tar])
def test_directories_count_towards_a_limit(
    tmp_path: Path, settings: Any, maker: Any, nested: bool
) -> None:
    settings.UNPACKED_MAX_FILES = 10
    if nested:
        names = ["/".join(f"{f}-{depth}" for depth in range(30)) + "/a" for f in range(9)]
        data = maker(dict.fromkeys(names, b"x"))
    elif maker is make_zip:
        data = make_zip({f"ordner{number}/": b"" for number in range(200)})
    else:
        folders = [tarfile.TarInfo(f"ordner{number}") for number in range(200)]
        for folder in folders:
            folder.type = tarfile.DIRTYPE
        data = make_tar({}, folders)
    archive = tmp_path / "a.bin"
    archive.write_bytes(data)
    (tmp_path / "out").mkdir()
    with pytest.raises(InvalidArchiveError, match="Zu viele Ordner"):
        extract_archive(archive, tmp_path / "out")
