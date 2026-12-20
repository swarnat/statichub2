"""Basic Auth mit getrennten Schlüsseln je Domain und Revision."""

import base64
import secrets
from dataclasses import dataclass, field

from django.conf import settings
from django.utils.crypto import salted_hmac

from apps.domains.models import Domain


@dataclass(frozen=True)
class Credentials:
    username: str
    password: str = field(repr=False)

    def accepts(self, header: str) -> bool:
        scheme, _, value = header.partition(" ")
        if scheme.lower() != "basic" or not value.isascii():
            return False
        expected = base64.b64encode(f"{self.username}:{self.password}".encode()).decode("ascii")
        return secrets.compare_digest(value.strip(), expected)


def credentials(domain: Domain) -> Credentials:
    revision = domain.draft_revision
    if not revision or revision.domain_id != domain.pk:
        raise ValueError("Keine gültige Vorschau.")
    digest = salted_hmac(
        "statichub.preview.access.v1", f"{domain.uuid}:{revision.uuid}", algorithm="sha256"
    )
    password = base64.urlsafe_b64encode(digest.digest()[:18]).decode("ascii")
    return Credentials("preview", password)


def address(domain: Domain) -> str:
    port = f":{settings.PREVIEW_PORT}" if settings.PREVIEW_PORT else ""
    return f"{settings.PREVIEW_SCHEME}://{domain.draft_hostname}{port}/"
