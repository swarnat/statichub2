"""Konfiguration von Endpunkten und Zustellprofilen mit Rechteprüfung und Audit.

Konfigurationsänderungen wirken erst mit der nächsten Revision. Deploy-Tokens
(CI-Identität) haben hier keinen Zugriff.
"""

import json
import re
from typing import Any

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import transaction

from apps.domains.models import Domain
from apps.domains.permissions import DomainPermission, has_domain_permission

from . import crypto
from .errors import FunctionError, InputValidationError
from .models import DeliveryProfile, FunctionAudit, FunctionEndpoint, SMTPProvider
from .registry import Field, FunctionType, get_type, valid_name, validate_fields

_REF_FIELD = "token_secret"  # Feldname der Konfiguration
SECRET_NAME = re.compile(r"^[A-Za-z]\w{0,39}$", re.ASCII)  # ASCII: \w soll kein Unicode zulassen
_PATH = re.compile(r"^/api/[A-Za-z0-9._~-]+(/[A-Za-z0-9._~-]+)*$")
_METHODS = {"GET", "POST"}
_INVALID = "Ungültig."


class ConfigurationError(FunctionError):
    status = 400
    code = "invalid_configuration"

    def __init__(self, message: str, errors: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.errors = errors or {}


def require_functions(user: User, domain: Domain) -> None:
    if not has_domain_permission(user, domain, DomainPermission.FUNCTIONS):
        raise PermissionDenied


def validate_endpoint(
    method: str, path: str, function: str, config: dict[str, Any]
) -> tuple[FunctionType, dict[str, Any]]:
    """Prüft einen Endpunkt gegen Registry und Schemas (Typ und bereinigte Konfiguration)."""
    function_type = get_type(function)
    if function_type is None:
        raise ConfigurationError(f"Unbekannter Funktionstyp '{function}'.")
    if method not in _METHODS or method not in function_type.methods:
        raise ConfigurationError(
            f"{function} erlaubt nur: {', '.join(function_type.methods)}.", {"method": _INVALID}
        )
    if not _PATH.match(path) or ".." in path or len(path) > 200:  # noqa: PLR2004
        raise ConfigurationError(
            "Der Pfad beginnt mit /api/ und enthält nur Buchstaben, Ziffern und . _ ~ -.",
            {"path": _INVALID},
        )
    try:
        cleaned = validate_fields(function_type.config_fields, config)
    except InputValidationError as exc:
        raise ConfigurationError("Die Konfiguration ist ungültig.", exc.errors) from exc
    _check_config_references(function_type, cleaned)
    return function_type, cleaned


def _check_config_references(function_type: FunctionType, config: dict[str, Any]) -> None:
    for name in function_type.secret_refs(config):
        if not SECRET_NAME.match(name):
            raise ConfigurationError("Ungültiger Secret-Name.", {_REF_FIELD: _INVALID})
    reply = config.get("reply_to_field")
    if reply and reply not in config.get("fields", []):
        raise ConfigurationError(
            "Das Antwort-Feld muss in der Feldliste stehen.", {"reply_to_field": "Unbekannt."}
        )
    required = set(config.get("required_fields", []))
    if required - set(config.get("fields", [])) and function_type.id == "send_mail.v1":
        raise ConfigurationError(
            "Pflichtfelder müssen in der Feldliste stehen.", {"required_fields": "Unbekannt."}
        )


def save_endpoint(  # noqa: PLR0913
    user: User,
    domain: Domain,
    *,
    method: str,
    path: str,
    function: str,
    config: dict[str, Any],
    access: str = FunctionEndpoint.Access.SAME_ORIGIN,
    rate_limit_per_minute: int = 10,
    max_body_bytes: int = 65536,
    enabled: bool = True,
) -> FunctionEndpoint:
    require_functions(user, domain)
    _, cleaned = validate_endpoint(method, path, function, config)
    if access not in FunctionEndpoint.Access.values:
        raise ConfigurationError("Unbekannte Zugriffsregel.", {"access": _INVALID})
    if not 1 <= rate_limit_per_minute <= 600:  # noqa: PLR2004
        raise ConfigurationError("Rate-Limit: 1 bis 600 pro Minute.", {"rate_limit": _INVALID})
    if not 100 <= max_body_bytes <= 1_048_576:  # noqa: PLR2004
        raise ConfigurationError("Maximale Größe: 100 Byte bis 1 MiB.", {"max_body": _INVALID})
    with transaction.atomic():
        Domain.objects.select_for_update().get(pk=domain.pk)
        endpoint, created = FunctionEndpoint.objects.update_or_create(
            domain=domain,
            method=method,
            path=path,
            defaults={
                "function": function,
                "config": cleaned,
                "access": access,
                "rate_limit_per_minute": rate_limit_per_minute,
                "max_body_bytes": max_body_bytes,
                "enabled": enabled,
            },
        )
        FunctionAudit.objects.create(
            domain=domain,
            user=user,
            action="endpoint_created" if created else "endpoint_updated",
            target=f"{method} {path}",
        )
    return endpoint


@transaction.atomic
def delete_endpoint(user: User, endpoint: FunctionEndpoint) -> None:
    require_functions(user, endpoint.domain)
    Domain.objects.select_for_update().get(pk=endpoint.domain_id)
    FunctionAudit.objects.create(
        domain=endpoint.domain,
        user=user,
        action="endpoint_deleted",
        target=f"{endpoint.method} {endpoint.path}",
    )
    endpoint.delete()


def save_profile(  # noqa: PLR0913 (Formularfelder als Schlüsselwortargumente)
    user: User,
    domain: Domain,
    *,
    name: str,
    sender: str,
    recipients: list[str],
    provider: SMTPProvider | None = None,
    preserve_provider: bool = False,
    enabled: bool = True,
) -> DeliveryProfile:
    require_functions(user, domain)
    if provider and (provider.domain_id != domain.pk or not provider.enabled):
        raise ConfigurationError("SMTP-Provider nicht verfügbar.")
    if not valid_name(name):
        raise ConfigurationError(
            "Der Profilname besteht aus Kleinbuchstaben, Ziffern und _.", {"name": _INVALID}
        )
    fields = (
        Field("sender", "email", required=True),
        Field("recipients", "list_str", required=True),
    )
    try:
        cleaned = validate_fields(fields, {"sender": sender, "recipients": recipients})
        for address in cleaned["recipients"]:
            validate_fields((Field("e", "email", required=True),), {"e": address})
    except InputValidationError as exc:
        raise ConfigurationError("Absender oder Empfänger sind ungültig.", exc.errors) from exc
    with transaction.atomic():
        Domain.objects.select_for_update().get(pk=domain.pk)
        profile, created = DeliveryProfile.objects.update_or_create(
            domain=domain,
            name=name,
            defaults={
                **({} if preserve_provider else {"provider": provider}),
                "sender": cleaned["sender"],
                "recipients": cleaned["recipients"],
                "enabled": enabled,
            },
        )
        FunctionAudit.objects.create(
            domain=domain,
            user=user,
            action="profile_created" if created else "profile_updated",
            target=name,
        )
    return profile


@transaction.atomic
def save_provider(user: User, domain: Domain, name: str, connection: dict[str, Any]) -> None:
    require_functions(user, domain)
    provider, created = SMTPProvider.objects.update_or_create(
        domain=domain,
        name=name,
        defaults={"ciphertext": crypto.encrypt(json.dumps(connection)), "enabled": True},
    )
    FunctionAudit.objects.create(
        domain=domain,
        user=user,
        action="smtp_created" if created else "smtp_updated",
        target=provider.name,
    )


@transaction.atomic
def delete_profile(user: User, profile: DeliveryProfile) -> None:
    require_functions(user, profile.domain)
    Domain.objects.select_for_update().get(pk=profile.domain_id)
    FunctionAudit.objects.create(
        domain=profile.domain, user=user, action="profile_deleted", target=profile.name
    )
    profile.delete()
