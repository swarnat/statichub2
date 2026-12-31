"""Agent auf einem Auslieferungsknoten: `python -m apps.nodes.agent`.

Läuft ohne Datenbank und Plattform-Secrets. Jeder Fehler lässt den laufenden
Stand unverändert, der nächste Durchgang versucht es erneut.
"""

import logging
import os
import re
import shutil
import signal

# Ausgeführt wird nur das mitgelieferte Caddy-Binary mit festen Argumenten.
import subprocess  # nosec B404
import tempfile
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from django.conf import settings

from apps.releases import blobs, storage
from apps.releases.archive import safe_relative_path, tree_hash
from apps.releases.errors import ReleaseError
from config.errorlog import configure, log_failure

from .accesslog import LogReader, Shipper
from .caddyfile import Layout, render
from .client import Master, MasterError
from .courier import REQUEST_TIMEOUT, Courier
from .files import write
from .protocol import ProtocolError, Site, decode, digest
from .queue import Queue

logger = logging.getLogger(__name__)
_ROOT = Path("/node")
_QUEUE = Path("/queue")
_LOGS = Path("/logs")
_CADDY_TIMEOUT = 60
_LOG_EVERY = 12
_HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?")
_UPSTREAM = re.compile(r"[a-z0-9][a-z0-9.-]*:\d{1,5}", re.ASCII)
_TOKEN = re.compile(r"[A-Za-z0-9_-]+")
_BAUSTELLE = Path(__file__).resolve().parents[1] / "ops/static/ops/baustelle.html"


class NodeError(Exception):
    """Der Knoten kann einen Schritt nicht ausführen."""


def _run(cmd: list[str]) -> None:
    try:
        result = subprocess.run(  # nosec B603  # noqa: S603
            cmd, capture_output=True, text=True, timeout=_CADDY_TIMEOUT, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NodeError("Caddy konnte nicht aufgerufen werden.") from exc
    if result.returncode != 0:
        raise NodeError(f"Caddy: {(result.stderr or result.stdout).strip()[-400:]}")


@dataclass
class Agent:
    master: Master
    layout: Layout
    certificate_root: Path
    config_path: Path
    caddy: Callable[[list[str]], None] = _run
    # Nur wenn der Formulardienst in Compose eingerichtet ist.
    courier: Courier | None = None
    shipper: Shipper | None = None
    _applied: str = ""
    # Vorheriges Artefakt je Website. Laufende Downloads von Besuchern enden so ungestört.
    _previous: dict[str, str] = field(default_factory=dict)
    # Nach einem Neustart ist offen, ob Caddy die geschriebene Datei schon übernommen hat.
    _pending_reload: bool = True

    def run_once(self) -> bool:
        """Ein Durchgang. Liefert `False`, wenn etwas offen geblieben ist."""
        data = self.master.state(self._applied)
        if data is None:
            return True
        state = digest(data)
        problems = self._apply(decode(data))
        self.master.report(state, "; ".join(problems))
        self._applied = "" if problems else state
        if not problems:
            logger.info("Stand %s übernommen", state[:12])
        return not problems

    def deliver(self) -> None:
        if self.courier:
            self.courier.run()

    def ship(self) -> None:
        if self.shipper:
            self.shipper.run()

    def _apply(self, sites: list[Site]) -> list[str]:
        problems: list[str] = []

        def attempt[T](label: str, action: Callable[[T], None], value: T) -> None:
            try:
                action(value)
            except (NodeError, MasterError, ProtocolError, ReleaseError, OSError) as exc:
                log_failure(logger, exc, "%s fehlgeschlagen", label)
                problems.append(f"{label}: {exc}")

        for site in sites:
            attempt(f"Dateien von {site.hostname}", self._files, site)
            attempt(f"Zertifikat von {site.hostname}", self._certificate, site)
        attempt("Caddy-Konfiguration", self._configure, sites)
        if not problems:
            attempt("Aufräumen", self._clean, sites)
        return problems

    # --- Dateien ----------------------------------------------------------------

    def _files(self, site: Site) -> None:
        if not site.revision:
            return
        domain, revision = uuid.UUID(site.uuid), uuid.UUID(site.revision)
        if not storage.artifact_path(domain, site.artifact).is_dir():
            self._install(site, domain)
        storage.link_revision(domain, revision, site.artifact)
        live = storage.live_path(domain)
        if storage.read_live_pointer(domain) == revision:
            self._announce(site, domain, revision)
            return
        if live.is_dir():
            self._previous[site.uuid] = live.resolve().name
        storage.set_live_pointer(domain, revision)
        self._announce(site, domain, revision)

    def _announce(self, site: Site, domain: uuid.UUID, revision: uuid.UUID) -> None:
        """Caddy liest die Revision je Aufruf aus dieser Datei, ein Reload ist nicht nötig."""
        target = storage.domain_dir(domain) / "revision"
        if not target.is_file() or target.read_text() != str(revision):
            write(target, str(revision).encode(), 0o644)
        if self.courier:
            self.courier.queue.publish(site)

    def _install(self, site: Site, domain: uuid.UUID) -> None:
        files = self.master.manifest(site.uuid, site.artifact)
        for name in files:
            if safe_relative_path(name).as_posix() != name:
                raise ProtocolError("Die Dateiliste enthält einen ungültigen Pfad.")
        # Bindet Pfade, Größen und Prüfsummen an den Hash aus dem Sollzustand.
        if tree_hash(files) != site.artifact:
            raise ProtocolError("Die Dateiliste passt nicht zum Artefakt.")
        storage.check_free_space(sum(size for size, _ in files.values()))
        with storage.staging_dir() as staging:
            content = staging / "content"
            content.mkdir()
            for name, (size, checksum) in files.items():
                target = content / name
                target.parent.mkdir(parents=True, exist_ok=True)
                if not self._reuse(domain, checksum, target):
                    self.master.download(site, name, (size, checksum), target)
            storage.install_artifact(domain, content, files)

    @staticmethod
    def _reuse(domain: uuid.UUID, checksum: str, target: Path) -> bool:
        """Unveränderte Dateien nicht erneut laden. Beschädigte lokale Kopien ersetzen."""
        blob = storage.root() / "blobs" / domain.hex / checksum[:2] / checksum
        if not blob.is_file():
            return False
        if blobs.checksum(blob) != checksum:
            logger.error("Beschädigte Datei %s wird neu geladen", checksum)
            blob.unlink()
            return False
        try:
            os.link(blob, target)
        except OSError as exc:  # zum Beispiel die Höchstzahl an Hardlinks
            log_failure(logger, exc, "Hardlink nicht möglich, Datei wird kopiert")
            shutil.copyfile(blob, target)
        return True

    # --- Zertifikate und Caddy --------------------------------------------------

    def _certificate(self, site: Site) -> None:
        if not site.certificate:
            return
        target = self.certificate_root / site.hostname / f"{site.certificate}.pem"
        if not target.is_file():
            write(target, self.master.certificate(site.uuid, site.certificate), 0o600)

    def _current_certificate(self, site: Site) -> Path | None:
        folder = self.certificate_root / site.hostname
        wanted = folder / f"{site.certificate}.pem"
        if site.certificate and wanted.is_file():
            return wanted
        # Ohne neues Zertifikat gilt das bisherige weiter.
        return max(folder.glob("*.pem"), key=lambda p: p.stat().st_mtime, default=None)

    def _configure(self, sites: list[Site]) -> None:
        certificates = {
            s.hostname: pem for s in sites if (pem := self._current_certificate(s)) is not None
        }
        ready = {
            s.uuid for s in sites if s.revision and storage.live_path(uuid.UUID(s.uuid)).is_dir()
        }
        text = render(sites, self.layout, certificates, ready).encode()
        known = self.config_path.read_bytes() if self.config_path.is_file() else None
        if text == known and not self._pending_reload:
            return
        check = self.config_path.with_name("Caddyfile.check")
        # Beim Prüfen öffnet Caddy die Logdatei zum Schreiben. Das Volume ist hier nur lesbar.
        trial = replace(self.layout, logs=tempfile.gettempdir() if self.layout.logs else "")
        # Sonar erkennt den Typ von replace() nicht, mypy prüft ihn.
        checked = render(sites, trial, certificates, ready)  # NOSONAR
        write(check, checked.encode(), 0o644)
        try:
            self.caddy(["caddy", "validate", "--adapter", "caddyfile", "--config", str(check)])
        finally:
            check.unlink()
        write(self.config_path, text, 0o644)
        # Vor dem ersten Abgleich läuft Caddy noch nicht und liest die Datei beim Start.
        if known is None:
            return
        self._pending_reload = True
        source = ["--adapter", "caddyfile", "--config", str(self.config_path)]
        self.caddy(["caddy", "reload", *source, "--address", self.layout.admin])
        self._pending_reload = False

    # --- Aufräumen --------------------------------------------------------------

    def _clean(self, sites: list[Site]) -> None:
        """Entfernt, was weder live noch der direkt vorherige Stand ist."""
        root = storage.root()
        names = {s.uuid for s in sites}
        keep = {f"{uuid.UUID(s.uuid).hex}-{s.artifact}" for s in sites if s.artifact}
        keep |= {name for site, name in self._previous.items() if site in names}
        for folder in _children(root / "artifacts"):
            if folder.name not in keep:
                shutil.rmtree(folder)
        for folder in _children(root / "domains"):
            if folder.name not in names:
                shutil.rmtree(folder)
                continue
            for link in _children(folder / "revisions"):
                if not link.exists():
                    link.unlink()
        for blob in (root / "blobs").glob("*/*/*"):
            if blob.stat().st_nlink == 1:
                blob.unlink()
        self._clean_certificates(sites)
        if self.courier:
            self.courier.queue.retain({s.uuid for s in sites if s.revision})

    def _clean_certificates(self, sites: list[Site]) -> None:
        current = {s.hostname: self._current_certificate(s) for s in sites}
        for folder in _children(self.certificate_root):
            if folder.name not in current:
                shutil.rmtree(folder)
                continue
            for pem in _children(folder):
                if pem != current[folder.name]:
                    pem.unlink()


def _children(folder: Path) -> list[Path]:
    return list(folder.iterdir()) if folder.is_dir() else []


def loop(agent: Agent, interval: float, stop: threading.Event) -> None:
    failures = 0
    while not stop.is_set():
        try:
            agent.deliver()
            agent.run_once()
            failures = 0
        except (MasterError, ProtocolError) as exc:
            # Ein längerer Ausfall soll das Log nicht mit derselben Meldung füllen.
            if failures % _LOG_EVERY == 0:
                log_failure(logger, exc, "Abgleich fehlgeschlagen, der bisherige Stand bleibt")
            failures += 1
        agent.ship()
        stop.wait(interval)


def _build(env: dict[str, str], root: Path) -> tuple[Agent, float]:
    host, token = env.get("STATICHUB_MASTER", ""), env.get("STATICHUB_NODE_TOKEN", "")
    if not _HOST.fullmatch(host):
        raise NodeError("STATICHUB_MASTER muss die VPN-Adresse des Masters enthalten.")
    if not _TOKEN.fullmatch(token):
        raise NodeError("STATICHUB_NODE_TOKEN fehlt oder ist ungültig.")
    try:
        port = int(env.get("STATICHUB_MASTER_PORT") or 8090)
        interval = max(1.0, float(env.get("STATICHUB_NODE_INTERVAL") or 5))
        free = int(env.get("STATICHUB_MIN_FREE_BYTES") or 512 * 1024 * 1024)
    except ValueError as exc:
        raise NodeError("Port, Intervall und Mindestspeicher müssen Zahlen sein.") from exc
    settings.configure(RELEASE_ROOT=root / "releases", MIN_FREE_BYTES=free)
    layout = Layout(
        release_root=root / "releases",
        static_root=root / "static",
        master=host,
        port=port,
        acme_port=80,
        admin=env.get("STATICHUB_CADDY_ADMIN") or "caddy:2019",
    )
    forms = env.get("STATICHUB_FORMS_UPSTREAM", "")
    if forms and not _UPSTREAM.fullmatch(forms):
        raise NodeError("STATICHUB_FORMS_UPSTREAM muss aus Name und Port bestehen.")
    # Eine ältere Compose-Datei hat noch kein Volume für das Log.
    logs = str(_LOGS) if _LOGS.is_dir() else ""
    layout = replace(layout, forms=forms, logs=logs)
    master = Master(host, port, token)
    courier = None
    if forms:
        courier = Courier(Master(host, port, token, timeout=REQUEST_TIMEOUT), Queue(_QUEUE))
    shipper = None
    if logs:
        sender = Master(host, port, token, timeout=REQUEST_TIMEOUT)
        shipper = Shipper(sender, LogReader(_LOGS, root / "access-position.json"))
    config = Path(env.get("STATICHUB_CADDY_CONFIG") or "/caddy-config/Caddyfile")
    agent = Agent(master, layout, root / "certificates", config, courier=courier, shipper=shipper)
    return agent, interval


def main() -> None:
    configure()
    try:
        agent, interval = _build(dict(os.environ), _ROOT)
    except NodeError as exc:
        raise SystemExit(str(exc)) from exc
    # Reste eines abgebrochenen Downloads.
    shutil.rmtree(storage.root() / ".staging", ignore_errors=True)
    storage.ensure_layout()
    if agent.courier:
        agent.courier.queue.prepare()
    write(agent.layout.static_root / "baustelle.html", _BAUSTELLE.read_bytes(), 0o644)
    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())
    logger.info("Knoten startet, Master %s", agent.layout.master)
    loop(agent, interval, stop)


if __name__ == "__main__":
    main()
