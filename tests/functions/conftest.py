"""Gemeinsame Hilfen für die Funktionstests."""

import io
from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from apps.domains.models import DeployToken, Domain, DomainMembership
from apps.functions import crypto, services
from apps.releases.models import Revision
from apps.releases.services import UploadMeta, accept_upload
from tests.releases.helpers import make_zip

User = get_user_model()
INTERNAL = "internal-test-token"
MAIL_CONFIG = {
    "profile": "kontakt",
    "subject": "Kontaktformular",
    "fields": ["name", "email", "message"],
    "required_fields": ["email", "message"],
    "reply_to_field": "email",
}


@pytest.fixture(autouse=True)
def function_settings(tmp_path: Path, settings: Any) -> None:
    settings.RELEASE_ROOT = tmp_path / "releases"
    settings.REVIEW_ROOT = tmp_path / "reviews"
    settings.MIN_FREE_BYTES = 0
    settings.SECRETS_KEY = crypto.generate_key()
    settings.INTERNAL_TOKEN = INTERNAL
    settings.FUNCTIONS_HTTP_ALLOWED_HOSTS = []
    settings.FUNCTIONS_HTTP_ALLOW_PRIVATE = False


@pytest.fixture
def domain(db: None) -> Domain:
    return Domain.objects.create(hostname="shop.example.de", mode=Domain.Mode.DIRECT)


@pytest.fixture
def admin_user(domain: Domain) -> Any:
    user = User.objects.create_user("fn", password="x")
    DomainMembership.objects.create(
        user=user, domain=domain, can_configure_functions=True, can_review=True
    )
    return user


@pytest.fixture
def plain_user(domain: Domain) -> Any:
    user = User.objects.create_user("plain", password="x")
    DomainMembership.objects.create(user=user, domain=domain, can_review=True)
    return user


def deploy(domain: Domain, extra: dict[str, bytes] | None = None) -> Revision:
    token, _ = DeployToken.issue(domain, "ci")
    files = {"index.html": b"<h1>x</h1>", **(extra or {})}
    return accept_upload(token, io.BytesIO(make_zip(files)), UploadMeta()).revision


def mail_endpoint(user: Any, domain: Domain, path: str = "/api/contact", **kw: Any) -> None:
    services.save_profile(
        user,
        domain,
        name="kontakt",
        sender="noreply@shop.example.de",
        recipients=["info@shop.example.de"],
    )
    services.save_endpoint(
        user,
        domain,
        method="POST",
        path=path,
        function="send_mail.v1",
        config=kw.pop("config", MAIL_CONFIG),
        **kw,
    )


def call(
    path: str = "/api/contact",
    *,
    domain: Domain,
    method: str = "POST",
    data: Any = None,
    content_type: str = "application/json",
    origin: str | None = "https://shop.example.de",
    token: str | None = INTERNAL,
    headers: dict[str, str] | None = None,
    client: Client | None = None,
) -> Any:
    """Ruft die interne Produktionsroute so auf, wie Caddy es tut."""
    import json  # noqa: PLC0415

    client = client or Client()
    extra: dict[str, str] = {"X-StaticHub-Domain": str(domain.uuid), **(headers or {})}
    if token is not None:
        extra["X-StaticHub-Internal"] = token
    if origin:
        extra["Origin"] = origin
    body = json.dumps(data) if content_type == "application/json" and data is not None else data
    if method == "GET":
        return client.get(f"/internal/functions{path}", headers=extra)
    return client.generic(
        method,
        f"/internal/functions{path}",
        body if body is not None else "",
        content_type=content_type,
        headers=extra,
    )


GOOD = {"name": "Ada", "email": "ada@example.org", "message": "Hallo"}
