"""Tests für objektbezogene Rechteprüfung."""

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser

from apps.domains.models import Domain, DomainMembership
from apps.domains.permissions import DomainPermission, has_domain_permission, visible_domains

User = get_user_model()


@pytest.fixture
def domains(db: None) -> tuple[Domain, Domain]:
    return (
        Domain.objects.create(hostname="a.example.de"),
        Domain.objects.create(hostname="b.example.de"),
    )


def test_member_has_only_granted_rights_on_own_domain(domains: tuple[Domain, Domain]) -> None:
    a, b = domains
    user = User.objects.create_user("u", password="x")
    DomainMembership.objects.create(user=user, domain=a, can_review=True)
    assert has_domain_permission(user, a, DomainPermission.REVIEW)
    assert not has_domain_permission(user, a, DomainPermission.STATS)
    assert not has_domain_permission(user, a, DomainPermission.FUNCTIONS)
    assert not has_domain_permission(user, b, DomainPermission.REVIEW)


def test_user_without_membership_has_nothing(domains: tuple[Domain, Domain]) -> None:
    user = User.objects.create_user("u", password="x")
    for perm in DomainPermission:
        assert not has_domain_permission(user, domains[0], perm)


def test_superuser_has_all_rights(domains: tuple[Domain, Domain]) -> None:
    admin = User.objects.create_superuser("root", password="x")
    for perm in DomainPermission:
        assert has_domain_permission(admin, domains[1], perm)


def test_anonymous_and_inactive_denied(domains: tuple[Domain, Domain]) -> None:
    assert not has_domain_permission(AnonymousUser(), domains[0], DomainPermission.REVIEW)
    inactive = User.objects.create_superuser("x", password="x", is_active=False)
    assert not has_domain_permission(inactive, domains[0], DomainPermission.REVIEW)
    assert visible_domains(AnonymousUser()).count() == 0
    assert visible_domains(inactive).count() == 0


def test_visible_domains(domains: tuple[Domain, Domain]) -> None:
    a, _b = domains
    user = User.objects.create_user("u", password="x")
    DomainMembership.objects.create(user=user, domain=a, can_view_stats=True)
    assert list(visible_domains(user)) == [a]
    admin = User.objects.create_superuser("root", password="x")
    assert visible_domains(admin).count() == 2
    assert str(DomainMembership.objects.get(user=user)) == f"u @ {a}"
