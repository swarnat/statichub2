"""Agent gegen die echte Schnittstelle des Masters, Caddy wird aufgezeichnet."""

import errno
import os
import shutil
import subprocess
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings as django_settings
from pytest_django.live_server_helper import LiveServer

from apps.domains.models import Domain
from apps.nodes import agent as agent_module
from apps.nodes.agent import Agent, NodeError, _build, _run, loop
from apps.nodes.caddyfile import Layout, render
from apps.nodes.client import Master, MasterError
from apps.nodes.courier import Courier
from apps.nodes.models import Node
from apps.nodes.protocol import ProtocolError, Site, digest
from apps.nodes.queue import Queue
from apps.releases import blobs, storage

from .conftest import SITE, make_certificate, publish

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.urls("config.node_urls"),
]


class Rig:
    """Knoten im Test. Master und Agent teilen sich den Prozess, nicht aber die Verzeichnisse."""

    def __init__(self, tmp_path: Path, server: LiveServer, monkeypatch: pytest.MonkeyPatch) -> None:
        self.node, token = Node.issue("fra-1")
        self.root = tmp_path / "node"
        self.config = tmp_path / "config/Caddyfile"
        self.calls: list[str] = []
        self.fail = ""
        host, port = server.thread.host, server.thread.port
        layout = Layout(
            self.root / "releases", self.root / "static", host, port or 0, 80, "caddy:2019"
        )
        self.master = Master(host, port or 0, token, timeout=10)
        self.agent = Agent(self.master, layout, self.root / "certificates", self.config, self.caddy)
        monkeypatch.setattr(storage, "root", self._root)

    def _root(self) -> Path:
        """Nur der Agent läuft im Testthread, der Master antwortet in eigenen Threads."""
        if threading.current_thread() is threading.main_thread() and self.active:
            return self.root / "releases"
        return Path(django_settings.RELEASE_ROOT)

    active = False

    def caddy(self, cmd: list[str]) -> None:
        self.calls.append(cmd[1])
        if cmd[1] == self.fail:
            raise NodeError("abgelehnt")

    def sync(self) -> bool:
        self.active = True
        try:
            return self.agent.run_once()
        finally:
            self.active = False

    def read(self, domain: Domain, name: str = "index.html") -> bytes:
        return (self.root / "releases/domains" / str(domain.uuid) / "live" / name).read_bytes()

    def artifacts(self) -> set[str]:
        return {p.name for p in (self.root / "releases/artifacts").iterdir()}

    def problem(self) -> str:
        self.node.refresh_from_db()
        return self.node.problem


@pytest.fixture
def rig(tmp_path: Path, live_server: LiveServer, monkeypatch: pytest.MonkeyPatch) -> Iterator[Rig]:
    rig = Rig(tmp_path, live_server, monkeypatch)
    yield rig
    rig.master.close()


def test_first_sync_then_update_and_cleanup(
    rig: Rig, domain: Domain, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_certificate(django_settings.CADDY_DATA_ROOT, domain.hostname)
    first = publish(domain, SITE)
    assert rig.sync()
    assert rig.read(domain) == SITE["index.html"]
    assert rig.read(domain, "css/a.css") == b"a{}"
    # Beim ersten Mal startet Caddy erst danach mit der fertigen Datei.
    assert rig.calls == ["validate"]
    pem = next((rig.root / "certificates" / domain.hostname).iterdir())
    assert pem.stat().st_mode & 0o777 == 0o600
    assert f"tls {pem} {pem}" in rig.config.read_text()
    rig.node.refresh_from_db()
    assert rig.node.status == "current"

    second = publish(domain, {**SITE, "index.html": b"zwei"})
    downloads: list[str] = []
    original = rig.master.download

    def record(site: Site, name: str, expected: tuple[int, str], target: Path) -> None:
        downloads.append(name)
        original(site, name, expected, target)

    monkeypatch.setattr(rig.master, "download", record)
    assert rig.sync()
    assert rig.read(domain) == b"zwei"
    announced = rig.root / "releases/domains" / str(domain.uuid) / "revision"
    assert announced.read_text() == str(second.uuid)
    assert downloads == ["index.html"]  # unveränderte Dateien bleiben lokal
    prefix = domain.uuid.hex
    assert rig.artifacts() == {f"{prefix}-{r.artifact_hash}" for r in (first, second)}

    third = publish(domain, {"index.html": b"drei"})
    assert rig.sync()
    assert rig.artifacts() == {f"{prefix}-{r.artifact_hash}" for r in (second, third)}
    assert not list((rig.root / "releases/blobs").glob(f"*/*/{digest(SITE['index.html'])}"))
    # Ein normales Deployment lädt Caddy nicht neu. Der eine Reload klärt den Stand nach dem Start.
    assert rig.calls.count("reload") == 1
    assert rig.sync()


def test_renamed_and_removed_domains_lose_files_and_keys(rig: Rig, domain: Domain) -> None:
    other = Domain.objects.create(hostname="b.example.de")
    for item in (domain, other):
        make_certificate(django_settings.CADDY_DATA_ROOT, item.hostname)
    publish(domain, SITE)
    assert rig.sync()
    leftover = rig.root / "releases/domains" / str(other.uuid)
    leftover.mkdir()
    domain.hostname = "neu.example.de"
    domain.save()
    other.delete()
    assert rig.sync()
    assert rig.read(domain) == SITE["index.html"]
    assert not leftover.exists()
    assert list((rig.root / "certificates").iterdir()) == []
    text = rig.config.read_text()
    assert "http://neu.example.de" in text
    assert "a.example.de" not in text
    assert "b.example.de" not in text


def test_form_rules_follow_the_served_revision(rig: Rig, domain: Domain, tmp_path: Path) -> None:
    queue = Queue(tmp_path / "queue")
    rig.agent.courier = Courier(rig.master, queue)
    assert rig.sync()
    assert queue.rules(domain.uuid) is None
    revision = publish(domain, SITE)
    assert rig.sync()
    rules = queue.rules(domain.uuid)
    assert rules is not None
    assert (rules.hostname, rules.revision) == (domain.hostname, str(revision.uuid))
    queue.retain(set())
    assert queue.rules(domain.uuid) is None


def test_failed_download_keeps_live_state_and_other_sites(
    rig: Rig, domain: Domain, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = Domain.objects.create(hostname="b.example.de")
    publish(domain, SITE)
    assert rig.sync()
    publish(domain, {"index.html": b"neu"})
    publish(other, {"index.html": b"andere"})
    original = rig.master.download

    def broken(site: Site, name: str, expected: tuple[int, str], target: Path) -> None:
        if site.uuid == str(domain.uuid):
            raise MasterError("Der Download wurde unterbrochen.")
        original(site, name, expected, target)

    monkeypatch.setattr(rig.master, "download", broken)
    assert not rig.sync()
    assert rig.read(domain) == SITE["index.html"]
    assert rig.read(other) == b"andere"
    assert "Dateien von a.example.de" in rig.problem()
    monkeypatch.undo()
    monkeypatch.setattr(storage, "root", rig._root)
    assert rig.sync()
    assert rig.read(domain) == b"neu"
    assert rig.problem() == ""


def test_missing_first_download_is_not_shown_as_construction_page(
    rig: Rig, domain: Domain, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_certificate(django_settings.CADDY_DATA_ROOT, domain.hostname)
    publish(domain, SITE)

    def broken(*_: object) -> None:
        raise MasterError("weg")

    monkeypatch.setattr(rig.master, "download", broken)
    assert not rig.sync()
    text = rig.config.read_text()
    assert "wird gerade bereitgestellt" in text
    assert "baustelle" not in text


def test_manipulated_files_are_rejected(
    rig: Rig, domain: Domain, monkeypatch: pytest.MonkeyPatch, master_root: Path
) -> None:
    publish(domain, SITE)
    target = next((master_root / "artifacts").glob("*/gleich.txt"))
    genuine = blobs.manifest(target.parent)
    target.unlink()
    target.write_bytes(b"anders")  # gleiche Länge
    assert not rig.sync()
    assert "Dateiliste passt nicht" in rig.problem()
    # Echte Dateiliste, aber eine veränderte Datei
    monkeypatch.setattr(rig.master, "manifest", lambda *_: genuine)
    assert not rig.sync()
    assert "Prüfsumme" in rig.problem()
    for files in ({"../x": (1, "a" * 64)}, {"x": (1, "a" * 64)}):
        monkeypatch.setattr(rig.master, "manifest", lambda *_, files=files: files)
        assert not rig.sync()
    assert rig.artifacts() == set()


def test_damaged_local_copy_is_replaced(rig: Rig, domain: Domain) -> None:
    publish(domain, SITE)
    assert rig.sync()
    blob = next((rig.root / "releases/blobs").glob(f"*/*/{digest(SITE['gleich.txt'])}"))
    blob.chmod(0o644)
    blob.write_bytes(b"kaputt")
    publish(domain, {**SITE, "index.html": b"zwei"})
    assert rig.sync()
    assert rig.read(domain, "gleich.txt") == b"gleich"


def test_failed_hardlink_is_logged_and_copied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    domain, checksum = uuid.uuid4(), digest(b"x")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    blob = tmp_path / "blobs" / domain.hex / checksum[:2] / checksum
    blob.parent.mkdir(parents=True)
    blob.write_bytes(b"x")

    def refuse(*_: object) -> None:
        raise OSError(errno.EMLINK, "Too many links")

    monkeypatch.setattr(os, "link", refuse)
    assert Agent._reuse(domain, checksum, tmp_path / "kopie")
    assert (tmp_path / "kopie").read_bytes() == b"x"
    assert "Too many links" in caplog.text


def test_invalid_or_unloaded_config_is_retried(rig: Rig, domain: Domain) -> None:
    assert rig.sync()
    before = rig.config.read_text()
    Domain.objects.create(hostname="b.example.de")
    rig.fail = "validate"
    assert not rig.sync()
    assert rig.config.read_text() == before
    rig.fail = "reload"
    assert not rig.sync()
    assert "b.example.de" in rig.config.read_text()
    rig.fail, rig.calls = "", []
    assert rig.sync()
    assert rig.calls == ["validate", "reload"]


def test_certificate_stays_when_master_has_none(rig: Rig, domain: Domain) -> None:
    make_certificate(django_settings.CADDY_DATA_ROOT, domain.hostname)
    assert rig.sync()
    before = rig.config.read_text()
    assert "https://a.example.de" in before
    assert "baustelle.html" in before
    shutil.rmtree(django_settings.CADDY_DATA_ROOT)
    assert rig.sync()
    assert rig.config.read_text() == before
    make_certificate(django_settings.CADDY_DATA_ROOT, domain.hostname)
    assert rig.sync()
    assert rig.config.read_text() != before
    assert len(list((rig.root / "certificates" / domain.hostname).iterdir())) == 1


def test_master_errors(rig: Rig, tmp_path: Path) -> None:
    rig.node.revoke()
    with pytest.raises(MasterError, match="Token prüfen"):
        rig.sync()
    unreachable = Master("127.0.0.1", 1, "x", timeout=1)
    with pytest.raises(MasterError, match="nicht erreichbar"):
        unreachable.state("")


def test_loop_survives_errors(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    stop, calls = threading.Event(), []

    def run_once() -> bool:
        calls.append(1)
        if len(calls) == 1:
            raise MasterError("weg")
        if len(calls) == 2:
            raise ProtocolError("unklar")
        stop.set()
        return True

    monkeypatch.setattr(rig.agent, "run_once", run_once)
    loop(rig.agent, 0.001, stop)
    assert len(calls) == 3


def test_build_checks_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    configured: dict[str, Any] = {}

    class Settings:
        @staticmethod
        def configure(**values: Any) -> None:
            configured.update(values)

    monkeypatch.setattr(agent_module, "settings", Settings)
    ok = {"STATICHUB_MASTER": "10.8.0.1", "STATICHUB_NODE_TOKEN": "shn_x"}
    agent, interval = _build(ok, tmp_path)
    assert (agent.layout.master, agent.layout.port, interval) == ("10.8.0.1", 8090, 5)
    assert configured["RELEASE_ROOT"] == tmp_path / "releases"
    # Eine Compose-Datei ohne Formulardienst funktioniert weiter wie bisher.
    assert (agent.layout.forms, agent.courier) == ("", None)
    assert (agent.layout.logs, agent.shipper) == ("", None)
    agent.deliver()
    agent.ship()
    agent, _ = _build({**ok, "STATICHUB_FORMS_UPSTREAM": "forms:8000"}, tmp_path)
    assert agent.layout.forms == "forms:8000"
    assert agent.courier is not None
    # Eine hängende Zustellung hält den Abgleich der Websites nur kurz auf.
    assert agent.courier.master is not agent.master
    assert agent.courier.master._connection.timeout == 10
    monkeypatch.setattr(agent_module, "_LOGS", tmp_path)
    agent, _ = _build(ok, tmp_path)
    assert agent.layout.logs == str(tmp_path)
    assert agent.shipper is not None
    assert agent.shipper.master is not agent.master
    agent.ship()
    for change in (
        {"STATICHUB_MASTER": ""},
        {"STATICHUB_MASTER": "http://x"},
        {"STATICHUB_NODE_TOKEN": ""},
        {"STATICHUB_NODE_TOKEN": "a\nb"},
        {"STATICHUB_MASTER_PORT": "x"},
        {"STATICHUB_FORMS_UPSTREAM": "forms:8000 {"},
    ):
        env = {**ok, **change}
        with pytest.raises(NodeError):
            _build(env, tmp_path)


def test_run_reports_caddy_failure() -> None:
    _run(["true"])
    with pytest.raises(NodeError, match="Caddy"):
        _run(["false"])
    with pytest.raises(NodeError):
        _run(["/nicht/vorhanden"])


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker nicht verfügbar")
def test_real_caddy_accepts_every_variant(tmp_path: Path) -> None:
    make_certificate(tmp_path, "a.example.de")
    folder = tmp_path / "caddy/certificates/acme/a.example.de"
    pem = tmp_path / "a.pem"
    pem.write_bytes(
        (folder / "a.example.de.crt").read_bytes() + (folder / "a.example.de.key").read_bytes()
    )
    pem.chmod(0o644)
    hosts = [f"{x}.example.de" for x in "abcd"]
    ids = [str(uuid.uuid4()) for _ in hosts]
    sites = [
        Site(
            ids[0],
            hosts[0],
            ids[0],
            "a" * 64,
            "b" * 64,
            statistics=True,
            username="kunde",
            password_hash="$2b$10$" + "a" * 53,
        ),
        Site(ids[1], hosts[1], ids[1], "a" * 64, "b" * 64),
        Site(ids[2], hosts[2], "", "", "b" * 64),
        Site(ids[3], hosts[3]),
    ]
    layout = Layout(
        Path("/node/releases"),
        Path("/node/static"),
        "10.8.0.1",
        8090,
        80,
        "caddy:2019",
        "forms:8000",
        "/tmp",  # noqa: S108 - Pfad im Testcontainer
    )
    text = render(sites, layout, dict.fromkeys(hosts[:3], Path("/x/a.pem")), {ids[0]})
    assert text.count("https://d.example.de") == 0
    assert text.count("output file /tmp/access.log") == 1
    protected = text.split("https://a.example.de {")[1].split("\n}\n")[0]
    assert "basic_auth bcrypt a.example.de" in protected
    assert protected.count("header_up -Authorization") == 2  # Master und Formulardienst
    assert text.count("basic_auth") == 1
    (tmp_path / "Caddyfile").write_text(text)
    docker = ["docker", "run", "--rm", "-e", "STATICHUB_NODE_TOKEN=x", "-v", f"{tmp_path}:/x:ro"]
    validate = ["caddy", "validate", "--adapter", "caddyfile", "--config", "/x/Caddyfile"]
    result = subprocess.run(
        [*docker, "caddy:2", *validate], capture_output=True, text=True, check=False, timeout=60
    )
    assert result.returncode == 0, result.stderr
