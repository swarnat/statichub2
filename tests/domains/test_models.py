"""Tests für Domainmodell und Deploy-Tokens."""

import re

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError

from apps.domains.models import DeployToken, Domain, hash_token


@pytest.fixture
def domain(db: None) -> Domain:
    return Domain.objects.create(hostname="Verein.Example.de")


def test_domain_is_normalized_and_has_draft_host(domain: Domain) -> None:
    assert domain.hostname == "verein.example.de"
    assert re.fullmatch(r"d-[a-z2-9]{6}", domain.draft_label)
    assert domain.draft_hostname == f"{domain.draft_label}.preview.example.net"
    assert domain.mode == Domain.Mode.DIRECT
    assert domain.loglynx_enabled is False
    assert str(domain) == "verein.example.de"


def test_domain_hostname_unique(domain: Domain) -> None:
    with pytest.raises(IntegrityError):
        Domain.objects.create(hostname="verein.example.de")


def test_domain_reserved_host_rejected(db: None) -> None:
    with pytest.raises(ValidationError):
        Domain.objects.create(hostname="admin.example.net")


def test_domain_clean_normalizes(db: None) -> None:
    d = Domain(hostname="A.Example.de")
    d.clean()
    assert d.hostname == "a.example.de"


def test_draft_labels_differ(db: None) -> None:
    a = Domain.objects.create(hostname="a.example.de")
    b = Domain.objects.create(hostname="b.example.de")
    assert a.draft_label != b.draft_label


def test_token_is_hashed_not_stored(domain: Domain) -> None:
    token, plaintext = DeployToken.issue(domain, "ci")
    assert plaintext.startswith("sh_")
    assert token.token_hash == hash_token(plaintext)
    assert plaintext not in {token.token_hash, token.lookup_prefix, token.name}
    assert token.lookup_prefix == plaintext[:11]
    assert plaintext.startswith(token.lookup_prefix)
    assert token.is_active
    assert "ci" in str(token)


def test_token_authenticate(domain: Domain) -> None:
    token, plaintext = DeployToken.issue(domain, "ci")
    found = DeployToken.authenticate(plaintext)
    assert found is not None
    assert found.pk == token.pk
    assert found.domain == domain
    token.refresh_from_db()
    assert token.last_used_at is not None


def test_token_authenticate_unknown(domain: Domain) -> None:
    assert DeployToken.authenticate("sh_unbekannt") is None


def test_token_revoke_is_idempotent(domain: Domain) -> None:
    token, plaintext = DeployToken.issue(domain, "ci")
    token.revoke()
    first = token.revoked_at
    token.revoke()
    assert token.revoked_at == first
    assert not token.is_active
    assert DeployToken.authenticate(plaintext) is None


def test_token_rotate(domain: Domain) -> None:
    old, old_plain = DeployToken.issue(domain, "ci")
    user = get_user_model().objects.create_user("u", password="x")
    new, new_plain = old.rotate(created_by=user)
    assert new_plain != old_plain
    assert new.name == "ci"
    assert new.created_by == user
    assert DeployToken.authenticate(old_plain) is None
    assert DeployToken.authenticate(new_plain) is not None
