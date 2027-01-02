"""Abnahme Etappe 5: Access-Log nur für aktivierte Domains, Preview und Review zählen nicht."""

import io
import json
import shutil
import subprocess
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

import pytest

from apps.domains.models import DeployToken, Domain
from apps.ops.caddy import RenderOptions, render_caddyfile
from apps.releases import storage
from apps.releases.services import UploadMeta, accept_upload
from apps.reviews.render import PlaywrightRenderer
from tests.ops.test_acceptance_two_sites import _free_port, _wait
from tests.releases.helpers import make_zip

pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="Docker nicht verfügbar")
LOG_DIR = "/var/log/statichub-test"


def _headers(host: str, port: int, headers: dict[str, str] | None) -> dict[str, str]:
    # Mit der Kennung von Python zählte der Zugriff nicht mit.
    return {"Host": f"{host}:{port}", "User-Agent": "Mozilla/5.0", **(headers or {})}


def _get(port: int, host: str, path: str = "/", headers: dict[str, str] | None = None) -> int:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", headers=_headers(host, port, headers)
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
            return int(response.status)
    except urllib.error.HTTPError as exc:
        return exc.code


def _docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, check=False, timeout=60
    )


def _log_hosts(name: str) -> list[str]:
    result = _docker("exec", name, "sh", "-c", f"cat {LOG_DIR}/access.log 2>/dev/null || true")
    return [
        json.loads(line)["request"]["host"].split(":")[0]
        for line in result.stdout.splitlines()
        if line.strip()
    ]


def _deploy(domain: Domain) -> None:
    token, _ = DeployToken.issue(domain, "ci")
    data = make_zip({"index.html": b"<h1>x</h1>"})
    accept_upload(token, io.BytesIO(data), UploadMeta())


def test_only_enabled_domains_are_logged_and_preview_and_review_stay_out(  # noqa: PLR0915 (linearer Abnahmetest)
    db: None, tmp_path: Path, settings: Any
) -> None:
    settings.RELEASE_ROOT = tmp_path / "releases"
    settings.CADDY_RELEASE_ROOT = str(settings.RELEASE_ROOT)
    settings.MIN_FREE_BYTES = 0
    settings.CADDY_ACCESS_LOG = f"{LOG_DIR}/access.log"
    counted = Domain.objects.create(hostname="gezaehlt.example.de", loglynx_enabled=True)
    silent = Domain.objects.create(hostname="still.example.de")
    _deploy(counted)
    _deploy(silent)

    port = _free_port()
    config = tmp_path / "caddy"
    config.mkdir()
    (config / "Caddyfile").write_text(render_caddyfile(RenderOptions(https=False, http_port=port)))
    logs = tmp_path / "logs"
    logs.mkdir()
    names: list[str] = []

    def start() -> str:
        name = f"statichub-log-{uuid.uuid4().hex[:8]}"
        started = _docker(
            "run", "-d", "--rm", "--name", name, "--network", "host",
            "-v", f"{config}:/etc/caddy:ro",
            "-v", f"{settings.RELEASE_ROOT}:{settings.RELEASE_ROOT}:ro",
            "-v", f"{logs}:{LOG_DIR}",
            "caddy:2", "caddy", "run", "--adapter", "caddyfile", "--config", "/etc/caddy/Caddyfile",
        )  # fmt: skip
        if started.returncode != 0:
            pytest.skip(f"Caddy-Container nicht startbar: {started.stderr[-200:]}")
        names.append(name)
        return name

    name = start()
    try:
        _wait(port, "still.example.de")
        # Das Warten selbst zählt nicht: Das Log enthält nur Aufrufe der aktivierten Domain
        assert _get(port, "gezaehlt.example.de") == 200
        assert _get(port, "gezaehlt.example.de", "/nix") == 404  # Fehler zählen mit
        # Zugangsdaten und Cookies landen nicht im Statistik-Log
        secrets_sent = {"Authorization": "Bearer geheim-token-1", "Cookie": "sid=geheim-cookie-2"}
        assert _get(port, "gezaehlt.example.de", headers=secrets_sent) == 200
        raw = _docker("exec", name, "cat", f"{LOG_DIR}/access.log").stdout
        assert "geheim-token-1" not in raw
        assert "geheim-cookie-2" not in raw
        assert "gezaehlt.example.de" in raw
        for _ in range(3):
            assert _get(port, "still.example.de") == 200
        # Plattform-Hosts und Draft-Hosts bleiben draußen
        _get(port, "admin.example.net")
        _get(port, "api.example.net", "/api/v1/deployments/")
        _get(port, counted.draft_hostname)
        assert sorted(_log_hosts(name)) == ["gezaehlt.example.de"] * 3

        # Screenshots des Reviews laufen über den internen Review-Server, nie über Caddy
        counted.refresh_from_db()
        revision = counted.live_revision
        assert revision is not None
        root = storage.revision_path(counted.uuid, revision.uuid)
        before = _log_hosts(name)
        with PlaywrightRenderer({"abc": root}) as renderer:
            result = renderer.render("abc", "/", "desktop")
        assert result.png is not None
        assert _log_hosts(name) == before

        # Normales Deployment ändert die Caddy-Konfiguration nicht, braucht also keinen Reload
        text = render_caddyfile(RenderOptions(https=False, http_port=port))
        _deploy(counted)
        assert render_caddyfile(RenderOptions(https=False, http_port=port)) == text

        # Einschalten wirkt mit der neu erzeugten Konfiguration, Abschalten beendet die Erfassung.
        # (Die Testkonfiguration schaltet die Admin-API ab, daher Neustart statt Reload.)
        silent.loglynx_enabled = True
        silent.save()
        (config / "Caddyfile").write_text(
            render_caddyfile(RenderOptions(https=False, http_port=port))
        )
        _docker("stop", name)
        name = start()
        _wait(port, "gezaehlt.example.de")
        assert _get(port, "still.example.de") == 200
        assert _log_hosts(name).count("still.example.de") == 1
        silent.loglynx_enabled = False
        silent.save()
        (config / "Caddyfile").write_text(
            render_caddyfile(RenderOptions(https=False, http_port=port))
        )
        _docker("stop", name)
        name = start()
        _wait(port, "gezaehlt.example.de")
        assert _get(port, "still.example.de") == 200
        assert _log_hosts(name).count("still.example.de") == 1  # kein neuer Eintrag
    finally:
        for container in names:
            _docker("stop", container)
