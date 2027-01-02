"""Zustellung per SMTP mit eindeutiger Trennung von sicherem Fehler und unklarem Ausgang.

- Vor der Übergabe der Nachricht gescheiterte Schritte (Verbindung, Absender, Empfänger)
  sind eindeutig fehlgeschlagen und dürfen wiederholt werden, wenn sie vorübergehend sind.
- Bricht die Verbindung während oder nach der Datenübergabe ab, ist unklar, ob die Mail
  angekommen ist. Das wird nie blind wiederholt.
"""

import json
import logging
import smtplib
import socket
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any

from django.conf import settings

from config.errorlog import log_failure

from . import crypto
from .errors import FunctionError, UpstreamError
from .models import SMTPProvider
from .ssrf import resolve_public
from .tls import strict_context

logger = logging.getLogger(__name__)

SENT = "sent"
FAILED = "failed"  # eindeutig, endgültig
RETRY = "retry"  # eindeutig nicht gesendet, vorübergehend
UNKNOWN = "unknown"  # Ausgang unklar

_PERMANENT = 500


@dataclass(frozen=True)
class DeliveryResult:
    state: str
    error: str = ""


def build(message: dict[str, Any], execution_id: str) -> EmailMessage:
    mail = EmailMessage()
    mail["From"] = message["from"]
    mail["To"] = ", ".join(message["to"])
    mail["Subject"] = message["subject"]
    mail["Message-ID"] = f"<{execution_id}@statichub.invalid>"
    if message.get("reply_to"):
        mail["Reply-To"] = message["reply_to"]
    mail.set_content(message["body"])
    return mail


IMPLICIT_TLS = 465
_TEMPORARY = 400


class ProviderSMTP(smtplib.SMTP):
    """Prüft DNS einmal, behält den Hostnamen für SNI und Zertifikatsprüfung."""

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        address = resolve_public(host, public_only=True)
        sock = socket.create_connection((address, port), timeout)
        if port == IMPLICIT_TLS:
            return strict_context().wrap_socket(sock, server_hostname=host)
        return sock


def deliver(message: dict[str, Any], execution_id: str, domain_id: int) -> DeliveryResult:
    try:
        mail = build(message, execution_id)
        mail.as_bytes()
    except ValueError as exc:
        log_failure(logger, exc, "Mailversand")
        return DeliveryResult(FAILED, "Die Nachricht ist nicht als E-Mail darstellbar.")
    return _deliver(message, mail, domain_id)


def _deliver(message: dict[str, Any], mail: EmailMessage, domain_id: int) -> DeliveryResult:
    credentials = None
    starttls = settings.FUNCTIONS_SMTP_STARTTLS
    try:
        if "provider" in message:
            provider = SMTPProvider.objects.get(
                pk=message["provider"], domain_id=domain_id, enabled=True
            )
            credentials = json.loads(crypto.decrypt(provider.ciphertext))
            starttls = credentials["port"] != IMPLICIT_TLS
            client: smtplib.SMTP = ProviderSMTP(
                credentials["host"], credentials["port"], timeout=settings.FUNCTIONS_SMTP_TIMEOUT
            )
        else:
            client = smtplib.SMTP(
                settings.FUNCTIONS_SMTP_HOST,
                settings.FUNCTIONS_SMTP_PORT,
                timeout=settings.FUNCTIONS_SMTP_TIMEOUT,
            )
    except (OSError, UpstreamError) as exc:
        log_failure(logger, exc, "Mailversand")
        return DeliveryResult(RETRY, f"Keine Verbindung zum Mailserver ({type(exc).__name__}).")
    except (SMTPProvider.DoesNotExist, FunctionError) as exc:
        log_failure(logger, exc, "Mailversand")
        return DeliveryResult(FAILED, "SMTP-Provider nicht verfügbar.")
    result = None
    try:
        with client:
            client.ehlo_or_helo_if_needed()
            if starttls:
                client.starttls(context=strict_context())
                client.ehlo()
            if credentials:
                client.login(credentials["username"], credentials["password"])
            result = _submit(client, message, mail)
    except smtplib.SMTPResponseException as exc:
        # Eine fehlgeschlagene QUIT-Antwort ändert den DATA-Ausgang nicht.
        if result is not None:
            return result
        state = FAILED if exc.smtp_code >= _PERMANENT else RETRY
        return DeliveryResult(state, f"Mailserver meldet Code {exc.smtp_code}.")
    except (smtplib.SMTPException, OSError) as exc:
        log_failure(logger, exc, "Mailversand")
        return result or DeliveryResult(RETRY, f"Mailserver nicht nutzbar ({type(exc).__name__}).")
    return result


def _submit(client: smtplib.SMTP, message: dict[str, Any], mail: EmailMessage) -> DeliveryResult:
    code, _ = client.mail(message["from"])
    if code >= _TEMPORARY:
        return DeliveryResult(
            FAILED if code >= _PERMANENT else RETRY, f"Absender abgelehnt (Code {code})."
        )
    for recipient in message["to"]:
        code, _ = client.rcpt(recipient)
        if code >= _PERMANENT:
            return DeliveryResult(FAILED, f"Empfänger abgelehnt (Code {code}).")
        if code >= _TEMPORARY:
            return DeliveryResult(RETRY, f"Vorübergehend abgelehnt (Code {code}).")
    return _send_data(client, mail)


def _send_data(client: smtplib.SMTP, mail: EmailMessage) -> DeliveryResult:
    """Ab hier ist unklar, ob die Nachricht angenommen wurde, wenn die Verbindung abbricht."""
    try:
        code, _ = client.data(mail.as_bytes())
    except smtplib.SMTPDataError as exc:
        state = FAILED if exc.smtp_code >= _PERMANENT else RETRY
        return DeliveryResult(state, f"Nachricht abgelehnt (Code {exc.smtp_code}).")
    except (smtplib.SMTPException, OSError) as exc:
        log_failure(logger, exc, "Mailversand")
        return DeliveryResult(
            UNKNOWN, f"Verbindung während der Übergabe abgebrochen ({type(exc).__name__})."
        )
    if code == 250:  # noqa: PLR2004
        return DeliveryResult(SENT)
    return DeliveryResult(UNKNOWN, f"Unerwartete Antwort {code}.")
