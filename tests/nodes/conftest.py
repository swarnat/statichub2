"""Gemeinsame Fixtures: Master mit einer veröffentlichten Website und Zertifikaten."""

import datetime as dt
import io
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from apps.domains.models import DeployToken, Domain
from apps.releases.models import Revision
from apps.releases.services import UploadMeta, accept_upload
from tests.releases.helpers import make_zip

SITE = {"index.html": b"<h1>eins</h1>", "css/a.css": b"a{}", "gleich.txt": b"gleich"}


@pytest.fixture(autouse=True)
def master_root(tmp_path: Path, settings: Any) -> Path:
    settings.RELEASE_ROOT = tmp_path / "master"
    settings.CADDY_DATA_ROOT = tmp_path / "caddy-data"
    settings.MIN_FREE_BYTES = 0
    settings.NODES_ENABLED = True
    return tmp_path / "master"


@pytest.fixture
def domain(db: None) -> Domain:
    return Domain.objects.create(hostname="a.example.de")


def publish(domain: Domain, files: dict[str, bytes]) -> Revision:
    token, _ = DeployToken.issue(domain, "ci")
    revision = accept_upload(token, io.BytesIO(make_zip(files)), UploadMeta()).revision
    domain.refresh_from_db()
    return revision


def make_certificate(root: Path, host: str, *, issuer: str = "acme", age: int = 1) -> bytes:
    """Legt ein selbstsigniertes Paar so ab, wie Caddy es speichert."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=age))
        .not_valid_after(now + dt.timedelta(days=30))
        .sign(key, hashes.SHA256())
    )
    folder = root / "caddy/certificates" / issuer / host
    folder.mkdir(parents=True, exist_ok=True)
    chain = cert.public_bytes(serialization.Encoding.PEM)
    (folder / f"{host}.crt").write_bytes(chain)
    (folder / f"{host}.key").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return chain
