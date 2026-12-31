"""Verschlüsselung der Secrets. Der Schlüssel kommt nur aus der Laufzeitumgebung."""

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings

from .errors import BrokenSecretError, ConfigError


def _fernet() -> Fernet:
    key = settings.SECRETS_KEY
    if not key:
        raise ConfigError("STATICHUB_SECRETS_KEY ist nicht gesetzt.")
    try:
        return Fernet(key.encode())
    except ValueError as exc:
        raise ConfigError("STATICHUB_SECRETS_KEY ist kein gültiger Fernet-Schlüssel.") from exc


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(ciphertext: str) -> str:
    try:
        return _fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise BrokenSecretError(
            "Das Secret ist nicht entschlüsselbar (falscher Schlüssel?)."
        ) from exc


def queue_private_key() -> X25519PrivateKey:
    """Schlüssel für gepufferte Eingaben. Abgeleitet, damit er im Backup bereits enthalten ist."""
    _fernet()  # meldet einen fehlenden oder ungültigen Hauptschlüssel
    kdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"statichub-node-queue-v1")
    return X25519PrivateKey.from_private_bytes(kdf.derive(settings.SECRETS_KEY.encode()))


def generate_key() -> str:
    return Fernet.generate_key().decode()
