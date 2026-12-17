"""Ausführungskontext einer Funktion."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from apps.domains.models import Domain

from .errors import SecretError
from .secrets import read_secret


@dataclass(frozen=True)
class ExecutionContext:
    """Alles, was eine Funktion über ihre Umgebung wissen darf."""

    domain: Domain
    revision_uuid: uuid.UUID | None
    environment: str
    execution_id: uuid.UUID
    identity: str  # "anonymous" oder Portalnutzer bei Vorschau
    path: str = ""
    idempotency_key: str | None = None
    allowed_secrets: frozenset[str] = field(default_factory=frozenset)
    profiles: Mapping[str, Any] = field(default_factory=dict)

    def secret(self, name: str) -> str:
        """Liest ein erlaubtes Secret. Nicht deklarierte Namen sind verboten."""
        if name not in self.allowed_secrets:
            raise SecretError(f"Secret '{name}' ist für diese Funktion nicht freigegeben.")
        return read_secret(self.domain, self.environment, name)
