"""Schemas, Verschlüsselung, Secrets und Konfigurationsdienste."""

from typing import Any

import pytest
from django.core.exceptions import PermissionDenied

from apps.domains.models import Domain
from apps.functions import crypto, services
from apps.functions.errors import (
    BrokenSecretError,
    ConfigError,
    DisabledSecretError,
    InputValidationError,
    MissingSecretError,
)
from apps.functions.models import FunctionAudit, Secret
from apps.functions.registry import Field, all_types, get_type, register, validate_fields
from apps.functions.secrets import (
    SecretValidationError,
    delete_secret,
    read_secret,
    set_secret,
    set_secret_enabled,
)

from .conftest import MAIL_CONFIG


def test_registry_has_versioned_types() -> None:
    ids = [t.id for t in all_types()]
    assert ids == ["http_read.v1", "send_mail.v1"]
    mail = get_type("send_mail.v1")
    assert mail is not None
    assert (mail.name, mail.version, mail.execution) == ("send_mail", 1, "background")
    assert get_type("send_mail.v2") is None
    with pytest.raises(ValueError, match="bereits registriert"):
        register(mail)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        (Field("a", "string", max_length=3), "abcd", "Höchstens 3"),
        (Field("a", "string"), 5, "Text"),
        (Field("a", "email"), "kein-mail", "E-Mail"),
        (Field("a", "email"), "a@b.de\nBcc: x@y.de", "E-Mail"),
        (Field("a", "path"), "//evil.example/x", "Pfad"),
        (Field("a", "path"), "x", "Pfad"),
        (Field("a", "url"), "ftp://x", "http"),
        (Field("a", "int", minimum=1, maximum=5), 9, "Zulässig"),
        (Field("a", "int"), True, "ganze Zahl"),
        (Field("a", "list_str"), "x", "Liste"),
        (Field("a", "list_str"), [1], "Liste"),
        (Field("a", "list_str"), ["x"] * 51, "Höchstens 50"),
        (Field("a", "dict_str"), {"a": 1}, "Objekt"),
        (Field("a", "json"), [1], "JSON-Objekt"),
        (Field("a", "weird"), "x", "Feldtyp"),
    ],
)
def test_field_validation_rejects(field: Field, value: Any, message: str) -> None:
    with pytest.raises(InputValidationError) as info:
        validate_fields((field,), {"a": value})
    assert message in info.value.errors["a"]


def test_field_validation_accepts_and_cleans() -> None:
    fields = (
        Field("t", "string"),
        Field("m", "email"),
        Field("p", "path"),
        Field("n", "int", minimum=0, maximum=3),
        Field("l", "list_str"),
        Field("o"),
    )
    data = {"t": "  x ", "m": "a@b.de", "p": "/ok", "n": 2, "l": [" a "], "o": ""}
    assert validate_fields(fields, data) == {
        "t": "x",
        "m": "a@b.de",
        "p": "/ok",
        "n": 2,
        "l": ["a"],
    }


def test_unknown_and_missing_fields() -> None:
    required = (Field("a", required=True),)
    with pytest.raises(InputValidationError) as info:
        validate_fields(required, {"zzz": "1"})
    assert info.value.errors == {"zzz": "Unbekanntes Feld.", "a": "Pflichtfeld."}
    assert validate_fields((Field("a"),), {"zzz": "1"}, allow_unknown=True) == {}


def test_crypto_roundtrip_and_errors(settings: Any) -> None:
    token = crypto.encrypt("geheim")
    assert "geheim" not in token
    assert crypto.decrypt(token) == "geheim"
    settings.SECRETS_KEY = crypto.generate_key()
    with pytest.raises(BrokenSecretError):
        crypto.decrypt(token)
    settings.SECRETS_KEY = ""
    with pytest.raises(ConfigError, match="nicht gesetzt"):
        crypto.encrypt("x")
    settings.SECRETS_KEY = "kaputt"
    with pytest.raises(ConfigError, match="gültiger"):
        crypto.encrypt("x")


def test_secret_lifecycle_without_value_exposure(domain: Domain, admin_user: Any) -> None:
    secret = set_secret(admin_user, domain, "production", "API_TOKEN", "wert-123")
    assert "wert-123" not in secret.ciphertext
    assert "wert-123" not in str(secret)
    assert read_secret(domain, "production", "API_TOKEN") == "wert-123"
    set_secret(admin_user, domain, "production", "API_TOKEN", "neu")  # Rotation
    assert read_secret(domain, "production", "API_TOKEN") == "neu"
    set_secret_enabled(admin_user, secret, False)
    with pytest.raises(DisabledSecretError, match="deaktiviert"):
        read_secret(domain, "production", "API_TOKEN")
    with pytest.raises(MissingSecretError, match="nicht angelegt"):
        read_secret(domain, "preview", "API_TOKEN")
    delete_secret(admin_user, secret)
    assert not Secret.objects.exists()
    actions = list(FunctionAudit.objects.values_list("action", flat=True))
    assert {"secret_set", "secret_rotated", "secret_disabled", "secret_deleted"} <= set(actions)
    assert not any(
        "wert-123" in t or t == "neu"
        for t in FunctionAudit.objects.values_list("target", flat=True)
    )


def test_secret_validation_and_permissions(
    domain: Domain, admin_user: Any, plain_user: Any
) -> None:
    for name, value, env in (
        ("1bad", "x", "production"),
        ("OK", "", "production"),
        ("OK", "x" * 4001, "production"),
        ("OK", "x", "staging"),
    ):
        with pytest.raises(SecretValidationError):
            set_secret(admin_user, domain, env, name, value)
    with pytest.raises(PermissionDenied):
        set_secret(plain_user, domain, "production", "OK", "x")
    secret = set_secret(admin_user, domain, "production", "OK", "x")
    with pytest.raises(PermissionDenied):
        set_secret_enabled(plain_user, secret, False)
    with pytest.raises(PermissionDenied):
        delete_secret(plain_user, secret)


def test_endpoint_validation(domain: Domain, admin_user: Any) -> None:
    def save(**kw: Any) -> Any:
        args: dict[str, Any] = {
            "method": "POST",
            "path": "/api/contact",
            "function": "send_mail.v1",
            "config": MAIL_CONFIG,
        }
        return services.save_endpoint(admin_user, domain, **{**args, **kw})

    for bad in (
        {"function": "nope.v1"},
        {"method": "DELETE"},
        {"method": "GET"},  # send_mail erlaubt nur POST
        {"path": "/contact"},
        {"path": "/api/../x"},
        {"path": "/api/a b"},
        {"path": "/api/" + "a" * 200},
        {"config": {**MAIL_CONFIG, "unbekannt": 1}},
        {"config": {k: v for k, v in MAIL_CONFIG.items() if k != "subject"}},
        {"config": {**MAIL_CONFIG, "reply_to_field": "fehlt"}},
        {"config": {**MAIL_CONFIG, "required_fields": ["fehlt"]}},
        {"access": "geheim"},
        {"rate_limit_per_minute": 0},
        {"max_body_bytes": 5},
    ):
        with pytest.raises(services.ConfigurationError):
            save(**bad)
    endpoint = save()
    assert endpoint.config["profile"] == "kontakt"
    assert FunctionAudit.objects.filter(action="endpoint_created").count() == 1
    save(rate_limit_per_minute=3)
    assert FunctionAudit.objects.filter(action="endpoint_updated").count() == 1
    services.delete_endpoint(admin_user, endpoint)
    assert FunctionAudit.objects.filter(action="endpoint_deleted").exists()


def test_http_read_secret_name_must_be_valid(domain: Domain, admin_user: Any) -> None:
    config = {"url": "https://api.example.org/x", "fields": ["a"], "token_secret": "bad name!"}
    with pytest.raises(services.ConfigurationError, match="Secret-Name"):
        services.save_endpoint(
            admin_user, domain, method="GET", path="/api/x", function="http_read.v1", config=config
        )


def test_config_changes_need_the_functions_right(
    domain: Domain, plain_user: Any, admin_user: Any
) -> None:
    with pytest.raises(PermissionDenied):
        services.save_endpoint(
            plain_user,
            domain,
            method="POST",
            path="/api/c",
            function="send_mail.v1",
            config=MAIL_CONFIG,
        )
    with pytest.raises(PermissionDenied):
        services.save_profile(plain_user, domain, name="x", sender="a@b.de", recipients=["c@d.de"])
    profile = services.save_profile(
        admin_user, domain, name="x", sender="a@b.de", recipients=["c@d.de"]
    )
    with pytest.raises(PermissionDenied):
        services.delete_profile(plain_user, profile)
    services.delete_profile(admin_user, profile)


def test_profile_validation(domain: Domain, admin_user: Any) -> None:
    cases: list[dict[str, Any]] = [
        {"name": "Bad Name", "sender": "a@b.de", "recipients": ["c@d.de"]},
        {"name": "ok", "sender": "kaputt", "recipients": ["c@d.de"]},
        {"name": "ok", "sender": "a@b.de", "recipients": []},
        {"name": "ok", "sender": "a@b.de", "recipients": ["kaputt"]},
        {"name": "ok", "sender": "a@b.de\nBcc: x@y.de", "recipients": ["c@d.de"]},
    ]
    for kw in cases:
        with pytest.raises(services.ConfigurationError):
            services.save_profile(admin_user, domain, **kw)
