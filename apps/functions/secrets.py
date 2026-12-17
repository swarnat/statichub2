"""Verwaltung und Zugriff auf Secrets. Werte verlassen diese Datei nur beim Lesen zur Nutzung."""

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import transaction

from apps.domains.models import Domain
from apps.domains.permissions import DomainPermission, has_domain_permission

from . import crypto
from .errors import DisabledSecretError, FunctionError, MissingSecretError
from .models import Environment, FunctionAudit, Secret
from .services import SECRET_NAME

MAX_VALUE_LENGTH = 4000


class SecretValidationError(FunctionError):
    status = 400
    code = "invalid_secret"


def read_secret(domain: Domain, environment: str, name: str) -> str:
    """Liefert den Klartext oder einen klaren Fehler ohne Wertausgabe."""
    secret = Secret.objects.filter(domain=domain, environment=environment, name=name).first()
    if secret is None:
        raise MissingSecretError(f"Secret '{name}' ({environment}) ist nicht angelegt.")
    if not secret.enabled:
        raise DisabledSecretError(f"Secret '{name}' ({environment}) ist deaktiviert.")
    return crypto.decrypt(secret.ciphertext)


def _require(user: User, domain: Domain) -> None:
    if not has_domain_permission(user, domain, DomainPermission.FUNCTIONS):
        raise PermissionDenied


def set_secret(user: User, domain: Domain, environment: str, name: str, value: str) -> Secret:
    _require(user, domain)
    if environment not in Environment.values:
        raise SecretValidationError("Unbekannte Umgebung.")
    if not SECRET_NAME.match(name):
        raise SecretValidationError("Der Name darf nur Buchstaben, Ziffern und _ enthalten.")
    if not value or len(value) > MAX_VALUE_LENGTH:
        raise SecretValidationError("Der Wert darf nicht leer oder länger als 4000 Zeichen sein.")
    ciphertext = crypto.encrypt(value)
    with transaction.atomic():
        secret, created = Secret.objects.update_or_create(
            domain=domain,
            environment=environment,
            name=name,
            defaults={"ciphertext": ciphertext, "enabled": True, "updated_by": user},
        )
        FunctionAudit.objects.create(
            domain=domain,
            user=user,
            action="secret_set" if created else "secret_rotated",
            target=f"{environment}/{name}",
        )
    return secret


def set_secret_enabled(user: User, secret: Secret, enabled: bool) -> None:  # noqa: FBT001
    _require(user, secret.domain)
    secret.enabled = enabled
    secret.updated_by = user
    secret.save(update_fields=["enabled", "updated_by", "updated_at"])
    FunctionAudit.objects.create(
        domain=secret.domain,
        user=user,
        action="secret_enabled" if enabled else "secret_disabled",
        target=f"{secret.environment}/{secret.name}",
    )


def delete_secret(user: User, secret: Secret) -> None:
    _require(user, secret.domain)
    FunctionAudit.objects.create(
        domain=secret.domain,
        user=user,
        action="secret_deleted",
        target=f"{secret.environment}/{secret.name}",
    )
    secret.delete()
