"""Gastzugänge verwalten und das Vorschaupasswort erneuern."""

import secrets
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db.models import F
from django.utils import timezone

from apps.domains.models import Domain, hash_token
from apps.domains.permissions import DomainPermission, has_domain_permission

from .models import ShareLink

MAX_TTL = timedelta(days=30)
_PREFIX = "pg_"
_LOOKUP = 10


def create_link(
    user: User, domain: Domain, label: str, ttl: timedelta | None
) -> tuple[ShareLink, str]:
    """Erzeugt einen Gastzugang für alle Drafts der Domain. Ohne `ttl` gilt er unbefristet.

    Der Klartext wird nur hier geliefert.
    """
    if not has_domain_permission(user, domain, DomainPermission.REVIEW):
        raise PermissionDenied
    plaintext = _PREFIX + secrets.token_urlsafe(32)
    link = ShareLink.objects.create(
        domain=domain,
        label=label[:100],
        lookup_prefix=plaintext[:_LOOKUP],
        token_hash=hash_token(plaintext),
        expires_at=None if ttl is None else timezone.now() + min(ttl, MAX_TTL),
        created_by=user,
    )
    return link, plaintext


def lookup_link(domain: Domain, plaintext: str) -> ShareLink | None:
    """Findet den Gastzugang zum Klartext, aber nur innerhalb der angefragten Domain."""
    if not plaintext.startswith(_PREFIX):
        return None
    return ShareLink.objects.filter(domain=domain, token_hash=hash_token(plaintext)).first()


def revoke_link(user: User, domain: Domain, link: ShareLink) -> None:
    if not has_domain_permission(user, domain, DomainPermission.REVIEW):
        raise PermissionDenied
    if link.domain_id != domain.pk:
        raise PermissionDenied
    if link.revoked_at is None:
        link.revoked_at = timezone.now()
        link.save(update_fields=["revoked_at"])


def renew_password(user: User, domain: Domain) -> None:
    """Macht das bisherige Vorschaupasswort der Domain ungültig. Gastzugänge bleiben bestehen."""
    if not has_domain_permission(user, domain, DomainPermission.REVIEW):
        raise PermissionDenied
    Domain.objects.filter(pk=domain.pk).update(
        preview_password_version=F("preview_password_version") + 1
    )
    domain.refresh_from_db(fields=["preview_password_version"])
