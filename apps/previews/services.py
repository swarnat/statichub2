"""Erzeugen, Prüfen und Widerrufen von Freigabelinks."""

import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from apps.domains.models import Domain, hash_token
from apps.domains.permissions import DomainPermission, has_domain_permission
from apps.releases.errors import NoDraftError

from .models import ShareLink

MAX_TTL = timedelta(days=30)
_PREFIX = "pl_"
_LOOKUP = 10


def create_link(user: User, domain: Domain, label: str, ttl: timedelta) -> tuple[ShareLink, str]:
    """Erzeugt einen Link für den aktuellen Draft. Der Klartext wird nur hier geliefert."""
    if not has_domain_permission(user, domain, DomainPermission.REVIEW):
        raise PermissionDenied
    domain.refresh_from_db(fields=["draft_revision"])
    if domain.draft_revision is None:
        raise NoDraftError("Es gibt keinen aktiven Draft, für den ein Link erstellt werden könnte.")
    ttl = min(ttl, MAX_TTL)
    plaintext = _PREFIX + secrets.token_urlsafe(32)
    link = ShareLink.objects.create(
        domain=domain,
        revision=domain.draft_revision,
        label=label[:100],
        lookup_prefix=plaintext[:_LOOKUP],
        token_hash=hash_token(plaintext),
        expires_at=timezone.now() + ttl,
        created_by=user,
    )
    return link, plaintext


def lookup_link(domain: Domain, plaintext: str) -> ShareLink | None:
    """Findet den Link zum Klartext, aber nur innerhalb der angefragten Domain."""
    return (
        ShareLink.objects.select_related("domain")
        .filter(domain=domain, token_hash=hash_token(plaintext))
        .first()
    )


def revoke_link(user: User, domain: Domain, link: ShareLink) -> None:
    if not has_domain_permission(user, domain, DomainPermission.REVIEW):
        raise PermissionDenied
    if link.domain_id != domain.pk:
        raise PermissionDenied
    if link.revoked_at is None:
        link.revoked_at = timezone.now()
        link.save(update_fields=["revoked_at"])


def preview_url(domain: Domain, plaintext: str) -> str:
    """Adresse des Freigabelinks auf der festen Draft-Domain."""
    port = f":{settings.PREVIEW_PORT}" if settings.PREVIEW_PORT else ""
    return f"{settings.PREVIEW_SCHEME}://{domain.draft_hostname}{port}/__share/{plaintext}/"
