"""Serverseitige Rechteprüfung am konkreten Domain-Objekt."""

from enum import StrEnum

from django.conf import settings
from django.contrib.auth.models import AnonymousUser, User
from django.db.models import QuerySet

from .models import Domain, DomainMembership


class DomainPermission(StrEnum):
    """Rechte pro Domain. Deploy-Tokens besitzen keines davon."""

    REVIEW = "can_review"
    EDIT_SOURCE = "can_edit_source"
    PUBLISH_SOURCE = "can_publish_source"
    STATS = "can_view_stats"
    FUNCTIONS = "can_configure_functions"


def has_domain_permission(
    user: User | AnonymousUser, domain: Domain, permission: DomainPermission
) -> bool:
    """Plattform-Admins (Superuser) dürfen alles, andere nur mit Mitgliedschaft."""
    if permission.value in settings.FEATURES.hidden_permissions:
        return False
    if not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    return DomainMembership.objects.filter(
        user=user, domain=domain, **{permission.value: True}
    ).exists()


def visible_domains(user: User | AnonymousUser) -> QuerySet[Domain]:
    """Domains, an denen der Benutzer mindestens ein Recht hat."""
    if not user.is_authenticated or not user.is_active:
        return Domain.objects.none()
    if user.is_superuser:
        return Domain.objects.all()
    return Domain.objects.filter(memberships__user=user).distinct()
