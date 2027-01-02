"""Download der Länderdatenbank: nur brauchbare Dateien ersetzen die vorhandene."""

import gzip
import io
import logging
import os
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from apps.stats import geoip

DATABASE = b"daten" + b"\xab\xcd\xefMaxMind.com" + b"meta"


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"urls": [], "answers": []}

    def urlopen(request: urllib.request.Request, timeout: float) -> io.BytesIO:
        assert timeout
        assert "python" not in str(request.get_header("User-agent")).lower()
        state["urls"].append(request.full_url)
        answer = state["answers"].pop(0)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return state


def _error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("x", code, "x", Message(), None)


def test_falls_back_to_last_month(server: dict[str, Any]) -> None:
    server["answers"] = [_error(404), gzip.compress(DATABASE)]
    assert geoip.fetch(datetime(2027, 1, 31, tzinfo=UTC)) == DATABASE
    assert [url.rsplit("-", 2)[1:] for url in server["urls"]] == [
        ["2027", "01.mmdb.gz"],
        ["2026", "12.mmdb.gz"],
    ]
    server["answers"] = [_error(500)]
    with pytest.raises(geoip.DownloadError, match="500"):
        geoip.fetch(datetime(2027, 1, 1, tzinfo=UTC))


def test_replaces_only_old_files(server: dict[str, Any], tmp_path: Path) -> None:
    target = tmp_path / "country.mmdb"
    server["answers"] = [gzip.compress(DATABASE), gzip.compress(DATABASE)]
    assert geoip.update(target) is True
    assert target.read_bytes() == DATABASE
    assert geoip.update(target) is False
    old = time.time() - 31 * 24 * 60 * 60
    os.utime(target, (old, old))
    assert geoip.update(target) is True
    assert [path.name for path in tmp_path.iterdir()] == ["country.mmdb"]


@pytest.mark.parametrize(
    "answer",
    [
        _error(503),
        OSError("kein Netz"),
        b"<html>",
        gzip.compress(DATABASE)[:-12],
        gzip.compress(DATABASE)[:10] + b"\xff" * 20,  # gültiger Kopf, beschädigte Daten
        gzip.compress(b"keine Datenbank"),
    ],
)
def test_failure_keeps_the_file_and_is_logged(
    server: dict[str, Any], tmp_path: Path, answer: Any, caplog: pytest.LogCaptureFixture
) -> None:
    target = tmp_path / "country.mmdb"
    target.write_bytes(b"alt")
    os.utime(target, (0, 0))
    server["answers"] = [answer]
    with caplog.at_level(logging.INFO):
        geoip.main(target)
    assert target.read_bytes() == b"alt"
    assert "Länderdatenbank nicht geladen" in caplog.text


def test_size_limit(
    server: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(geoip, "_MAX_BYTES", 200)
    for answer in (b"x" * 201, gzip.compress(b"x" * 5000)):
        server["answers"] = [answer]
        with pytest.raises(geoip.DownloadError):
            geoip.update(tmp_path / "country.mmdb")
    server["answers"] = [gzip.compress(DATABASE)]
    geoip.main(tmp_path / "country.mmdb")
    assert (tmp_path / "country.mmdb").exists()
