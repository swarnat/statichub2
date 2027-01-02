"""Pflichtangaben vor der ersten Migration im Django-Container prüfen."""

from cryptography.fernet import Fernet
from django.conf import settings
from django.core.checks.security.base import check_secret_key
from django.core.exceptions import ImproperlyConfigured


def validate_credentials() -> None:
    if check_secret_key(None):
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY erfüllt die Django-Mindestanforderungen nicht."
        )
    token = settings.INTERNAL_TOKEN.strip()
    if token in {"", "change-me"}:
        raise ImproperlyConfigured("STATICHUB_INTERNAL_TOKEN fehlt oder enthält den Platzhalter.")
    try:
        Fernet(settings.SECRETS_KEY.encode())
    except ValueError:
        raise ImproperlyConfigured(
            "STATICHUB_SECRETS_KEY ist kein gültiger Fernet-Schlüssel."
        ) from None
    values = (settings.SECRET_KEY.strip(), token, settings.SECRETS_KEY)
    if len(set(values)) != len(values):
        raise ImproperlyConfigured(
            "Signaturschlüssel, internes Token und Fernet-Schlüssel müssen verschieden sein."
        )


if __name__ == "__main__":
    validate_credentials()
