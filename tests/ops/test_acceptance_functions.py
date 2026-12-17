"""Abnahme Etappe 4: dynamische Endpunkte hinter einem echten Caddy und einem echten Django."""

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
from django.contrib.auth import get_user_model

from apps.domains.models import DeployToken, Domain, DomainMembership
from apps.functions import crypto, services
from apps.functions.models import MailJob
from apps.ops.caddy import RenderOptions, render_caddyfile
from apps.releases.services import UploadMeta, accept_upload
from tests.functions.conftest import MAIL_CONFIG
from tests.ops.test_acceptance_two_sites import _free_port, _wait
from tests.releases.helpers import make_zip

pytestmark = [
    pytest.mark.skipif(shutil.which("docker") is None, reason="Docker nicht verfügbar"),
    pytest.mark.django_db(transaction=True),
]
TOKEN = "caddy-internal-token"


def _send(
    port: int, host: str, path: str, body: dict[str, Any], headers: dict[str, str]
) -> tuple[int, str]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode(),
        headers={"Host": f"{host}:{port}", "Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
            return response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def _caddy(tmp_path: Path, port: int, release_root: Path) -> str:
    config = tmp_path / "caddy"
    config.mkdir()
    (config / "Caddyfile").write_text(render_caddyfile(RenderOptions(https=False, http_port=port)))
    release_root.mkdir(parents=True, exist_ok=True)
    name = f"statichub-fn-{uuid.uuid4().hex[:8]}"
    result = subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", name, "--network", "host",
            "-e", f"STATICHUB_INTERNAL_TOKEN={TOKEN}",
            "-v", f"{config}:/etc/caddy:ro",
            "-v", f"{release_root}:{release_root}:ro",
            "caddy:2", "caddy", "run", "--adapter", "caddyfile", "--config", "/etc/caddy/Caddyfile",
        ],
        capture_output=True, text=True, check=False, timeout=120,
    )  # fmt: skip
    if result.returncode != 0:
        pytest.skip(f"Caddy-Container nicht startbar: {result.stderr[-200:]}")
    return name


def test_function_endpoints_through_caddy_use_the_live_revision_and_ignore_forged_headers(
    tmp_path: Path, settings: Any, live_server: Any
) -> None:
    settings.RELEASE_ROOT = tmp_path / "releases"
    settings.CADDY_RELEASE_ROOT = str(settings.RELEASE_ROOT)
    settings.MIN_FREE_BYTES = 0
    settings.INTERNAL_TOKEN = TOKEN
    settings.SECRETS_KEY = crypto.generate_key()
    settings.DJANGO_UPSTREAM = f"127.0.0.1:{live_server.thread.port}"

    user = get_user_model().objects.create_user("fn", password="x")
    shop = Domain.objects.create(hostname="shop.example.de")
    other = Domain.objects.create(hostname="other.example.de")
    for domain in (shop, other):
        DomainMembership.objects.create(
            user=user, domain=domain, can_configure_functions=True, can_review=True
        )
        services.save_profile(user, domain, name="kontakt", sender="n@x.de", recipients=["i@x.de"])
    services.save_endpoint(
        user, shop, method="POST", path="/api/contact", function="send_mail.v1", config=MAIL_CONFIG
    )
    services.save_endpoint(
        user, other, method="POST", path="/api/geheim", function="send_mail.v1", config=MAIL_CONFIG
    )

    def deploy(domain: Domain) -> Any:
        token, _ = DeployToken.issue(domain, "ci")
        return accept_upload(
            token, io.BytesIO(make_zip({"index.html": b"<h1>x</h1>"})), UploadMeta()
        ).revision

    first = deploy(shop)
    deploy(other)
    port = _free_port()
    name = _caddy(tmp_path, port, settings.RELEASE_ROOT)
    good = {"name": "Ada", "email": "ada@example.org", "message": "Hallo"}
    origin = {"Origin": "http://shop.example.de"}
    try:
        _wait(port, "shop.example.de")
        status, body = _send(port, "shop.example.de", "/api/contact", good, origin)
        assert status == 202, body
        assert MailJob.objects.get().domain == shop

        # Falsche Herkunft und unbekannter Pfad
        assert (
            _send(port, "shop.example.de", "/api/contact", good, {"Origin": "http://evil.example"})[
                0
            ]
            == 403
        )
        assert _send(port, "shop.example.de", "/api/nix", good, origin)[0] == 404

        # Gefälschte Header des Besuchers ändern weder Domain noch Token
        forged = {**origin, "X-StaticHub-Domain": str(other.uuid), "X-StaticHub-Internal": "falsch"}
        assert (
            _send(port, "shop.example.de", "/api/geheim", good, forged)[0] == 404
        )  # nicht in shops Stand
        assert _send(port, "shop.example.de", "/api/contact", good, forged)[0] == 202

        # Neuer Stand ohne Endpunkt (Konfiguration geändert), dann Rollback holt ihn zurück
        services.delete_endpoint(user, shop.endpoints.get())
        deploy(shop)
        assert _send(port, "shop.example.de", "/api/contact", good, origin)[0] == 404
        from apps.releases.services import rollback_revision  # noqa: PLC0415

        rollback_revision(user, shop, first)
        assert _send(port, "shop.example.de", "/api/contact", good, origin)[0] == 202
    finally:
        subprocess.run(["docker", "stop", name], capture_output=True, check=False, timeout=60)
