"""Bremse gegen das Durchprobieren von Passwörtern, für Portal und Django-Admin."""

import ipaddress
import logging
from datetime import timedelta
from typing import Any

from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import LoginAttempt

logger = logging.getLogger(__name__)

WINDOW = timedelta(minutes=15)
# Je Konto und Adresse. So sperrt niemand ein fremdes Konto von einer anderen Adresse aus.
MAX_PER_ACCOUNT = 10
# Je Adresse über alle Konten. Büros teilen sich eine Adresse, deshalb großzügiger.
MAX_PER_CLIENT = 50


def _digest(kind: str, value: str) -> str:
    return salted_hmac(f"statichub.login.{kind}", value, algorithm="sha256").hexdigest()


def client_network(request: HttpRequest | None) -> tuple[str, bool]:
    """Adresse des Besuchers und ob sie öffentlich ist. IPv6 zählt je /64-Netz."""
    if request is None:
        return "", False
    # Caddy ersetzt den Header. Der letzte Eintrag stammt immer vom eigenen Proxy.
    forwarded = request.headers.get("X-Forwarded-For", "").rsplit(",", 1)[-1].strip()
    try:
        address = ipaddress.ip_address(forwarded or request.META.get("REMOTE_ADDR", ""))
    except ValueError:
        return "", False
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is None:
            network = ipaddress.ip_network((address, 64), strict=False)
            return str(network), address.is_global
        address = address.ipv4_mapped
    return str(address), address.is_global


class _Attempt:
    """Zählt vor der Passwortprüfung, damit parallele Versuche die Grenze nicht umgehen."""

    def __init__(self, request: HttpRequest | None, username: str) -> None:
        network, public = client_network(request)
        self.account = _digest("account", f"{username.casefold()}\n{network}")
        self.client = _digest("client", network) if public else ""
        LoginAttempt.objects.filter(created_at__lt=timezone.now() - WINDOW).delete()
        self.row = LoginAttempt.objects.create(account=self.account, client=self.client)

    def blocked(self) -> bool:
        recent = LoginAttempt.objects.filter(created_at__gte=timezone.now() - WINDOW)
        over = recent.filter(account=self.account).count() > MAX_PER_ACCOUNT or (
            self.client != "" and recent.filter(client=self.client).count() > MAX_PER_CLIENT
        )
        if over:
            # Abgewiesene Versuche verlängern die Sperre nicht.
            self.row.delete()
        return over

    def succeeded(self) -> None:
        LoginAttempt.objects.filter(account=self.account).delete()


class _Throttled(AuthenticationForm):
    def clean(self) -> dict[str, Any]:
        username = self.cleaned_data.get("username")
        if username is None or not self.cleaned_data.get("password"):
            return super().clean()
        attempt = _Attempt(self.request, username)
        if attempt.blocked():
            logger.warning("Anmeldung nach zu vielen Fehlversuchen vorübergehend abgewiesen.")
            raise ValidationError(
                "Zu viele Fehlversuche. Bitte in 15 Minuten erneut versuchen.", code="throttled"
            )
        data = super().clean()
        attempt.succeeded()
        return data


class LoginForm(_Throttled):
    """Anmeldung im Portal."""


class AdminLoginForm(_Throttled, AdminAuthenticationForm):
    """Anmeldung im Django-Admin."""
