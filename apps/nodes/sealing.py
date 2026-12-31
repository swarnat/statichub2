"""Verschlüsselung gepufferter Eingaben mit dem öffentlichen Schlüssel des Masters (HPKE)."""

import base64
import json
import uuid
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.hpke import AEAD, KDF, KEM, Suite

from .protocol import ProtocolError, is_uuid

_VERSION = 1
# Reicht für 50 Felder mit je 5.000 Zeichen, auch wenn JSON und Base64 jedes davon aufblähen.
MAX_ENTRY_BYTES = 8 * 1024 * 1024
_SUITE = Suite(KEM.X25519, KDF.HKDF_SHA256, AEAD.AES_128_GCM)


class UnsealError(Exception):
    """Die Eingabe wurde mit einem anderen Schlüssel verschlüsselt oder verändert."""


@dataclass(frozen=True)
class Envelope:
    """Gepufferte Eingabe. Nur Ziel und Kennung sind lesbar und an den Inhalt gebunden."""

    id: str
    domain: str
    path: str
    sealed: bytes

    @property
    def uuid(self) -> uuid.UUID:
        return uuid.UUID(self.id)

    def dump(self) -> bytes:
        sealed = base64.b64encode(self.sealed).decode()
        fields = {"id": self.id, "domain": self.domain, "path": self.path, "sealed": sealed}
        return json.dumps({"version": _VERSION, **fields}).encode()

    @classmethod
    def load(cls, data: bytes) -> "Envelope":
        try:
            raw = json.loads(data)
            if raw.pop("version") != _VERSION:
                raise ProtocolError("Unbekannte Version einer gepufferten Eingabe.")
            sealed = base64.b64decode(raw.pop("sealed"), validate=True)
            envelope = cls(**raw, sealed=sealed)
            valid = is_uuid(envelope.id) and is_uuid(envelope.domain)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise ProtocolError("Eine gepufferte Eingabe ist unlesbar.") from exc
        if not valid or not isinstance(envelope.path, str):
            raise ProtocolError("Eine gepufferte Eingabe ist unlesbar.")
        return envelope


def _info(ident: str, domain: str, path: str) -> bytes:
    return "\n".join(("statichub-queue-v1", ident, domain, path)).encode()


def seal(public_key: bytes, ident: str, domain: str, path: str, content: dict[str, Any]) -> bytes:
    """Verschlüsselte Eingabe als fertiger Umschlag."""
    key = X25519PublicKey.from_public_bytes(public_key)
    sealed = _SUITE.encrypt(json.dumps(content).encode(), key, info=_info(ident, domain, path))
    return Envelope(ident, domain, path, sealed).dump()


def unseal(envelope: Envelope, key: X25519PrivateKey) -> dict[str, Any]:
    info = _info(envelope.id, envelope.domain, envelope.path)
    try:
        content = json.loads(_SUITE.decrypt(envelope.sealed, key, info=info))
    except (InvalidTag, ValueError) as exc:
        raise UnsealError("Die Eingabe ist nicht entschlüsselbar.") from exc
    if not isinstance(content, dict):
        raise UnsealError("Die Eingabe hat ein unbekanntes Format.")
    return content
