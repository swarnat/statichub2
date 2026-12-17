"""Abnahme Etappe 1: zwei unterschiedlich erzeugte Websites auf demselben echten Caddy."""

import shutil
import socket
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

import pytest
from django.test import Client

from apps.domains.models import DeployToken, Domain
from apps.ops.caddy import RenderOptions, render_caddyfile

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="Docker nicht verfügbar")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _fetch(port: int, host: str, path: str) -> tuple[int, str]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", headers={"Host": f"{host}:{port}"}
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
            return response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def _tar(source: Path, target: Path) -> bytes:
    with tarfile.open(target, "w:gz") as tf:
        for path in sorted(source.rglob("*")):
            tf.add(path, arcname=str(path.relative_to(source)), recursive=False)
    return target.read_bytes()


def _deploy(client: Client, token: str, data: bytes) -> Any:
    return client.post(
        "/api/v1/deployments/",
        data=data,
        content_type="application/octet-stream",
        headers={"Authorization": f"Bearer {token}"},
    )


@pytest.fixture
def caddy_port(tmp_path: Path, settings: Any, db: None) -> int:
    settings.RELEASE_ROOT = tmp_path / "releases"
    settings.CADDY_RELEASE_ROOT = str(settings.RELEASE_ROOT)
    settings.MIN_FREE_BYTES = 0
    return _free_port()


def _start_caddy(tmp_path: Path, port: int, release_root: Path) -> str:
    config = tmp_path / "caddy"
    config.mkdir()
    (config / "Caddyfile").write_text(render_caddyfile(RenderOptions(https=False, http_port=port)))
    name = f"statichub-test-{uuid.uuid4().hex[:8]}"
    release_root.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            name,
            "--network",
            "host",
            "-v",
            f"{config}:/etc/caddy:ro",
            "-v",
            f"{release_root}:{release_root}:ro",
            "caddy:2",
            "caddy",
            "run",
            "--adapter",
            "caddyfile",
            "--config",
            "/etc/caddy/Caddyfile",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    if result.returncode != 0:
        pytest.skip(f"Caddy-Container nicht startbar: {result.stderr[-200:]}")
    return name


def _wait(port: int, host: str) -> None:
    for _ in range(50):
        try:
            _fetch(port, host, "/")
        except OSError:
            time.sleep(0.2)
        else:
            return
    pytest.fail("Caddy antwortet nicht")


def test_two_sites_deploy_independently_on_one_caddy(
    caddy_port: int, tmp_path: Path, settings: Any, client: Client
) -> None:
    port = caddy_port
    plain = _tar(ROOT / "examples" / "plain-site", tmp_path / "plain.tar.gz")
    generated = tmp_path / "generated"
    subprocess.run(
        [sys.executable, str(ROOT / "examples/generator-site/build.py"), str(generated)],
        check=True,
        capture_output=True,
    )
    shop = _tar(generated, tmp_path / "shop.tar.gz")

    verein = Domain.objects.create(hostname="verein.example.de")
    shop_domain = Domain.objects.create(hostname="shop.example.de")
    _t1, token_verein = DeployToken.issue(verein, "ci")
    _t2, token_shop = DeployToken.issue(shop_domain, "ci")

    assert _deploy(client, token_verein, plain).status_code == 201
    assert _deploy(client, token_shop, shop).status_code == 201

    name = _start_caddy(tmp_path, port, settings.RELEASE_ROOT)
    try:
        _wait(port, "verein.example.de")
        status, body = _fetch(port, "verein.example.de", "/kontakt/")
        assert status == 200
        assert "<h1>Kontakt</h1>" in body
        assert _fetch(port, "shop.example.de", "/produkte/")[0] == 200
        assert _fetch(port, "shop.example.de", "/impressum.html")[0] == 200
        # Die Seiten der jeweils anderen Domain existieren nicht
        assert _fetch(port, "verein.example.de", "/produkte/")[0] == 404
        assert _fetch(port, "shop.example.de", "/kontakt/")[0] == 404
        # Unbekannte Hosts liefern nichts aus
        assert _fetch(port, "fremd.example.org", "/")[1] == ""

        # Ungültiges Archiv verändert den aktiven Stand nicht
        bad = _deploy(client, token_verein, b"kein archiv")
        assert bad.status_code == 400
        truncated = _deploy(client, token_shop, shop[: len(shop) // 2])
        assert truncated.status_code == 400
        assert "<h1>Kontakt</h1>" in _fetch(port, "verein.example.de", "/kontakt/")[1]
        assert _fetch(port, "shop.example.de", "/produkte/")[0] == 200

        # Neues Deployment wirkt ohne Caddy-Reload
        changed = tmp_path / "changed"
        shutil.copytree(ROOT / "examples" / "plain-site", changed)
        (changed / "kontakt" / "index.html").write_text("<h1>Neuer Kontakt</h1>")
        assert (
            _deploy(client, token_verein, _tar(changed, tmp_path / "c.tar.gz")).status_code == 201
        )
        assert "Neuer Kontakt" in _fetch(port, "verein.example.de", "/kontakt/")[1]
        assert _fetch(port, "shop.example.de", "/produkte/")[0] == 200
    finally:
        subprocess.run(["docker", "stop", name], capture_output=True, check=False, timeout=60)


def test_token_of_one_domain_cannot_deploy_to_another(
    db: None, settings: Any, tmp_path: Path, client: Client
) -> None:
    settings.RELEASE_ROOT = tmp_path / "r"
    settings.MIN_FREE_BYTES = 0
    a = Domain.objects.create(hostname="a.example.de")
    b = Domain.objects.create(hostname="b.example.de")
    _t, token_a = DeployToken.issue(a, "ci")
    data = _tar(ROOT / "examples" / "plain-site", tmp_path / "p.tar.gz")
    response = client.post(
        "/api/v1/deployments/",
        data=data,
        content_type="application/octet-stream",
        headers={
            "Authorization": f"Bearer {token_a}",
            "X-StaticHub-Domain": b.hostname,
        },
    )
    assert response.status_code == 201
    assert a.revisions.count() == 1
    assert b.revisions.count() == 0
