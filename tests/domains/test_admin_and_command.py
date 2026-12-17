"""Tests für Admin-Aktionen und Management-Command."""

from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client

from apps.domains.models import DeployToken, Domain


@pytest.fixture
def domain(db: None) -> Domain:
    return Domain.objects.create(hostname="verein.example.de")


def test_command_issues_token(domain: Domain) -> None:
    out = StringIO()
    call_command("issue_deploy_token", "Verein.Example.de", "gitlab", stdout=out)
    plaintext = out.getvalue().strip()
    assert DeployToken.authenticate(plaintext) is not None


def test_command_unknown_domain(db: None) -> None:
    with pytest.raises(CommandError):
        call_command("issue_deploy_token", "gibt-es.example.de", "x")


def test_admin_revoke_action_and_no_add(domain: Domain, client: Client) -> None:
    admin = get_user_model().objects.create_superuser("root", password="x")
    client.force_login(admin)
    token, plaintext = DeployToken.issue(domain, "ci")
    response = client.post(
        "/admin/domains/deploytoken/",
        {"action": "revoke_tokens", "_selected_action": [token.pk]},
    )
    assert response.status_code == 302
    assert DeployToken.authenticate(plaintext) is None
    assert client.get("/admin/domains/deploytoken/add/").status_code == 403
    assert client.get("/admin/domains/domain/").status_code == 200
