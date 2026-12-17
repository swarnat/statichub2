"""Einordnung eingehender Hostnamen."""

from dataclasses import dataclass
from enum import StrEnum

from django.conf import settings

from .hostnames import normalize_hostname
from .models import Domain


class HostKind(StrEnum):
    PRODUCTION = "production"
    DRAFT = "draft"
    ADMIN = "admin"
    API = "api"
    REVIEW = "review"


@dataclass(frozen=True)
class HostMatch:
    kind: HostKind
    domain: Domain | None = None


def classify_host(raw_host: str) -> HostMatch | None:
    """Ordnet einen Host zu. Unbekannte Hosts liefern `None`."""
    try:
        host = normalize_hostname(raw_host.split(":", maxsplit=1)[0])
    except Exception:
        return None
    platform = {
        settings.ADMIN_HOST.lower(): HostKind.ADMIN,
        settings.API_HOST.lower(): HostKind.API,
        settings.REVIEW_HOST.lower(): HostKind.REVIEW,
    }
    if host in platform:
        return HostMatch(platform[host])
    base = "." + settings.PREVIEW_BASE_DOMAIN.lower()
    if host.endswith(base):
        label = host.removesuffix(base)
        domain = Domain.objects.filter(draft_label=label).first()
        return HostMatch(HostKind.DRAFT, domain) if domain else None
    domain = Domain.objects.filter(hostname=host).first()
    return HostMatch(HostKind.PRODUCTION, domain) if domain else None
