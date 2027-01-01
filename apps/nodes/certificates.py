"""Liest die von Caddy auf dem Master ausgestellten Zertifikate."""

import logging
from datetime import datetime
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from django.conf import settings

from config.errorlog import log_failure

logger = logging.getLogger(__name__)


def _load(folder: Path, hostname: str) -> tuple[datetime, bytes]:
    chain = (folder / f"{hostname}.crt").read_bytes()
    key = (folder / f"{hostname}.key").read_bytes()
    leaf = x509.load_pem_x509_certificates(chain)[0]
    # Caddy schreibt beide Dateien nacheinander. Ein gemischtes Paar gibt es nur während
    # einer Erneuerung, der Knoten behält dann sein bisheriges Zertifikat.
    if leaf.public_key() != load_pem_private_key(key, password=None).public_key():
        raise ValueError("Zertifikat und Schlüssel gehören nicht zusammen.")
    return leaf.not_valid_before_utc, chain.rstrip() + b"\n" + key


def bundle(hostname: str) -> bytes | None:
    """Zuletzt ausgestelltes Zertifikat samt Schlüssel als PEM, sonst `None`."""
    found = []
    for folder in sorted(Path(settings.CADDY_DATA_ROOT).glob("caddy/certificates/*")):
        # Selbst ausgestellte Zertifikate gelten nur, bis die Domain auf StaticHub zeigt.
        if folder.name == "local" or not (folder / hostname / f"{hostname}.key").is_file():
            continue
        try:
            found.append(_load(folder / hostname, hostname))
        except (OSError, ValueError) as exc:
            log_failure(logger, exc, "Zertifikat für %s nicht lesbar", hostname)
    return max(found)[1] if found else None
