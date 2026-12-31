"""Zugriffe der Knoten: kürzen, fortlaufend lesen, übertragen und auf dem Master ablegen."""

import json
import os
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from django.test import Client
from pytest_django.live_server_helper import LiveServer

from apps.domains.models import Domain
from apps.nodes import accesslog
from apps.nodes.accesslog import LogReader, Shipper, compact, encode
from apps.nodes.client import Master
from apps.nodes.models import Node
from apps.nodes.protocol import NODE_HEADER
from apps.nodes.sync_views import _site
from apps.stats import nodelog

LOGS = "/node/functions/logs"


def entry(uri: str = "/", host: str = "a.example.de", **extra: Any) -> dict[str, Any]:
    return {
        "level": "info",
        "ts": time.time(),
        "logger": "http.log.access.log0",
        "msg": "handled request",
        "request": {
            "client_ip": "192.0.2.7",
            "method": "GET",
            "host": host,
            "uri": uri,
            "headers": {"User-Agent": ["Browser"], "Cookie": ["geheim"], "X-Api-Key": ["geheim"]},
            "tls": {"version": 772, "ech": True, "resumed": False},
        },
        "status": 200,
        "resp_headers": {"Content-Type": ["text/html"], "Set-Cookie": ["geheim"]},
        **extra,
    }


def text(*entries: dict[str, Any]) -> bytes:
    return b"".join(json.dumps(e).encode() + b"\n" for e in entries)


def uris(data: bytes) -> list[str]:
    rows = [json.loads(line) for line in data.splitlines() if line]
    return [row["request"]["uri"] for row in rows if "uri" in row["request"]]


def test_only_needed_fields_leave_the_node() -> None:
    result = compact(json.dumps(entry("/x?a=1")).encode())
    assert result is not None
    assert "geheim" not in json.dumps(result)
    assert result["request"]["headers"] == {"User-Agent": ["Browser"]}
    assert result["request"]["tls"] == {"version": 772}
    assert result["resp_headers"] == {"Content-Type": ["text/html"]}
    assert (result["status"], result["request"]["uri"]) == (200, "/x?a=1")


@pytest.mark.parametrize(
    "line",
    [
        b"",
        b"{",
        b"[]",
        b'{"request":1}',
        json.dumps(entry(ts="x")).encode(),
        json.dumps(entry(logger=1)).encode(),
        json.dumps(entry(logger="admin.api")).encode(),
        json.dumps(entry(host=1)).encode(),  # type: ignore[arg-type]
    ],
)
def test_other_lines_are_ignored(line: bytes) -> None:
    assert compact(line) is None


@pytest.mark.parametrize("host", ["A.Example.DE", "a.example.de:443", "a.example.de."])
def test_host_is_stored_like_the_domain(host: str) -> None:
    result = compact(json.dumps(entry(host=host)).encode())
    assert result is not None
    assert result["request"]["host"] == "a.example.de"


def test_odd_values_and_long_lines() -> None:
    odd = entry(resp_headers=1)
    odd["request"]["headers"] = {"User-Agent": "kein Array", "Referer": [1]}
    result = compact(json.dumps(odd).encode())
    assert result is not None
    assert (result["request"]["headers"], result["resp_headers"]) == ({}, {})
    assert accesslog._pick(1, ("a",)) == {}
    assert encode([entry("/" + "x" * 20_000)]) == b""


@pytest.fixture
def reader(tmp_path: Path) -> LogReader:
    (tmp_path / "logs").mkdir()
    return LogReader(tmp_path / "logs", tmp_path / "state.json")


def drain(reader: LogReader) -> list[str]:
    found = []
    for data, position in reader.batches():
        found += uris(data)
        reader.save(position)
    return found


def test_reader_continues_over_rotation(reader: LogReader, tmp_path: Path) -> None:
    current = tmp_path / "logs/access.log"
    assert drain(reader) == []
    third = text(entry("/3"))
    current.write_bytes(text(entry("/1"), entry("/2")) + third[:20])
    assert drain(reader) == ["/1", "/2"]
    assert drain(reader) == []
    with current.open("ab") as handle:  # Caddy schreibt die angefangene Zeile fertig
        handle.write(third[20:])
    # Zwei Rotationen, während der Master nicht erreichbar war
    current.rename(tmp_path / "logs/access-1.log")
    os.utime(tmp_path / "logs/access-1.log", (1, 1))
    current.write_bytes(text(entry("/4")))
    current.rename(tmp_path / "logs/access-2.log")
    os.utime(tmp_path / "logs/access-2.log", (2, 2))
    current.write_bytes(text(entry("/5")))
    assert drain(reader) == ["/3", "/4", "/5"]
    assert drain(reader) == []


def test_reader_recovers_from_lost_position(
    reader: LogReader, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    current = tmp_path / "logs/access.log"
    current.write_bytes(text(entry("/1"), entry("/2")))
    assert drain(reader) == ["/1", "/2"]
    current.write_bytes(text(entry("/3")))  # gekürzt, gleiche Datei
    assert drain(reader) == ["/3"]
    (tmp_path / "state.json").write_text("{")
    assert drain(reader) == ["/3"]
    assert "Leseposition" in caplog.text


def test_rotation_during_a_pass_loses_nothing(
    reader: LogReader, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    current = tmp_path / "logs/access.log"
    current.write_bytes(text(entry("/1")))
    assert drain(reader) == ["/1"]
    with current.open("ab") as handle:
        handle.write(text(entry("/2")))
    listed = reader._files()
    # Caddy rotiert zwischen Auflisten und Öffnen
    current.rename(tmp_path / "logs/access-1.log")
    current.write_bytes(text(entry("/3")))
    with monkeypatch.context() as patch:
        patch.setattr(reader, "_files", lambda: listed)
        assert drain(reader) == []
    assert drain(reader) == ["/2", "/3"]


def test_large_logs_are_split(
    reader: LogReader, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(accesslog, "MAX_LINES", 3)
    (tmp_path / "logs/access.log").write_bytes(text(*[entry(f"/{i}") for i in range(7)]))
    assert [len(uris(data)) for data, _ in reader.batches()] == [3, 3, 1]


class Setup:
    def __init__(self, reader: LogReader, tmp_path: Path, server: LiveServer) -> None:
        _, token = Node.issue("fra-1")
        self.master = Master(server.thread.host, server.thread.port or 0, token, timeout=10)
        self.shipper = Shipper(self.master, reader)
        self.source = tmp_path / "logs/access.log"
        self.target = tmp_path / "nodes.log"

    def visit(self, *entries: dict[str, Any]) -> None:
        with self.source.open("ab") as handle:
            handle.write(text(*entries))


@pytest.fixture
def setup(
    reader: LogReader,
    tmp_path: Path,
    transactional_db: None,
    live_server: LiveServer,
    settings: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Setup]:
    settings.NODE_ACCESS_LOG = str(tmp_path / "nodes.log")
    monkeypatch.setattr(accesslog, "_PAUSE", 0)
    Domain.objects.create(hostname="a.example.de", loglynx_enabled=True)
    Domain.objects.create(hostname="aus.example.de")
    setup = Setup(reader, tmp_path, live_server)
    yield setup
    setup.master.close()


@pytest.mark.urls("tests.nodes.master_urls")
def test_only_enabled_domains_are_stored(setup: Setup) -> None:
    future = entry("/zukunft", ts=time.time() + 86400)
    setup.visit(entry("/1"), entry("/x", "aus.example.de"), entry("/y", "fremd.example"), future)
    setup.shipper.run()
    first = setup.target.read_bytes()
    assert uris(first) == ["/1"]
    assert b"geheim" not in first
    # LogLynx erkennt die Datei an der ersten Zeile.
    head = json.loads(first.splitlines()[0])
    assert (head["logger"], head["request"], head["ts"]) == ("http.log.access.statichub", {}, 0)
    assert setup.target.stat().st_mode & 0o777 == 0o600

    setup.visit(entry("/2"))
    setup.shipper.run()
    setup.shipper.run()
    added = setup.target.read_bytes()[len(first) :]
    # Ohne Leerzeile davor würde LogLynx den Zugriff überspringen.
    assert added.startswith(b"\n{")
    assert uris(added) == ["/2"]


@pytest.mark.urls("tests.nodes.master_urls")
def test_outage_keeps_position_and_is_logged_once(
    setup: Setup, settings: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    setup.visit(entry("/1"))
    monkeypatch.setattr(setup.shipper, "master", Master("127.0.0.1", 1, "x", timeout=1))
    setup.shipper.run()
    setup.shipper.run()
    assert caplog.text.count("Zugriffe nicht übertragen") == 1
    setup.shipper.master = setup.master
    good = settings.NODE_ACCESS_LOG
    settings.NODE_ACCESS_LOG = "/nicht/vorhanden/nodes.log"
    setup.shipper._reported = False
    setup.shipper.run()
    assert "nicht gespeichert" in caplog.text
    assert "Status 503" in caplog.text
    settings.NODE_ACCESS_LOG = good
    setup.shipper.run()
    assert uris(setup.target.read_bytes()) == ["/1"]


@pytest.mark.urls("tests.nodes.master_urls")
def test_time_budget_ends_a_pass(setup: Setup, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(accesslog, "MAX_LINES", 1)
    monkeypatch.setattr(accesslog, "_TIME_BUDGET", -1)
    setup.visit(entry("/1"), entry("/2"))
    setup.shipper.run()
    assert uris(setup.target.read_bytes()) == ["/1"]
    setup.shipper.run()
    assert uris(setup.target.read_bytes()) == ["/1", "/2"]


@pytest.mark.urls("tests.nodes.master_urls")
def test_receiver_checks_node_size_and_profile(setup: Setup, settings: Any) -> None:
    client = Client()
    kind = "application/x-ndjson"
    data = text(entry("/1"))
    assert client.post(LOGS, data, content_type=kind).status_code == 403
    auth = {NODE_HEADER: Node.issue("b")[1]}
    large = b"x" * (2 * accesslog.MAX_BATCH_BYTES + 1)
    assert client.post(LOGS, large, content_type=kind, headers=auth).status_code == 413
    domain = Domain.objects.get(hostname="a.example.de")
    assert _site(domain).statistics
    settings.FEATURES = replace(settings.FEATURES, statistics=False)
    assert not _site(domain).statistics
    assert client.post(LOGS, data, content_type=kind, headers=auth).status_code == 204
    assert not setup.target.exists()


def test_full_file_is_rotated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "nodes.log"
    monkeypatch.setattr(nodelog, "MAX_FILE_BYTES", 10)
    for name in ("/1", "/2", "/3"):
        nodelog.append(target, text(entry(name)))
    assert uris(target.read_bytes()) == ["/3"]
    assert target.read_bytes().startswith(nodelog._HEAD)
    assert uris((tmp_path / "nodes.log.1").read_bytes()) == ["/2"]


def test_production_url_exists(client: Client, db: None) -> None:
    assert client.post("/internal/node-functions/logs").status_code == 403
