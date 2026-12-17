"""Normalisierung und Prüfung von Hostnamen."""

import re

from django.conf import settings
from django.core.exceptions import ValidationError

_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
_MAX_HOSTNAME_LENGTH = 253


def normalize_hostname(value: str) -> str:
    """Liefert den normalisierten Hostnamen (klein, ohne Punkt am Ende, IDNA)."""
    host = value.strip().lower().rstrip(".")
    if not host or any(ch in host for ch in "/:@?#*_ \t"):
        raise ValidationError("Ungültiger Hostname.")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValidationError("Ungültiger Hostname.") from exc
    labels = host.split(".")
    if len(labels) < 2 or len(host) > _MAX_HOSTNAME_LENGTH:  # noqa: PLR2004
        raise ValidationError("Der Hostname braucht mindestens zwei Labels.")
    if not all(_LABEL.match(label) for label in labels):
        raise ValidationError("Ungültiger Hostname.")
    return host


def reserved_hosts() -> set[str]:
    """Eigene Hosts der Plattform, die nicht als Produktionsdomain taugen."""
    return {
        settings.ADMIN_HOST.lower(),
        settings.API_HOST.lower(),
        settings.REVIEW_HOST.lower(),
    }


def is_reserved(host: str) -> bool:
    """Prüft, ob ein normalisierter Hostname reserviert ist."""
    base = settings.PREVIEW_BASE_DOMAIN.lower()
    return host in reserved_hosts() or host == base or host.endswith("." + base)


def validate_production_hostname(value: str) -> str:
    """Normalisiert und lehnt reservierte Hosts ab."""
    host = normalize_hostname(value)
    if is_reserved(host):
        raise ValidationError("Dieser Hostname ist für die Plattform reserviert.")
    return host
