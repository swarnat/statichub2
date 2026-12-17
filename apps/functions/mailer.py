"""Zustellung per SMTP mit eindeutiger Trennung von sicherem Fehler und unklarem Ausgang.

- Vor der Übergabe der Nachricht gescheiterte Schritte (Verbindung, Absender, Empfänger)
  sind eindeutig fehlgeschlagen und dürfen wiederholt werden, wenn sie vorübergehend sind.
- Bricht die Verbindung während oder nach der Datenübergabe ab, ist unklar, ob die Mail
  angekommen ist. Das wird nie blind wiederholt.
"""

import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any

from django.conf import settings

from .tls import strict_context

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


def deliver(message: dict[str, Any], execution_id: str) -> DeliveryResult:
    mail = build(message, execution_id)
    try:
        client = smtplib.SMTP(
            settings.FUNCTIONS_SMTP_HOST,
            settings.FUNCTIONS_SMTP_PORT,
            timeout=settings.FUNCTIONS_SMTP_TIMEOUT,
        )
    except OSError as exc:
        return DeliveryResult(RETRY, f"Keine Verbindung zum Mailserver ({type(exc).__name__}).")
    try:
        with client:
            client.ehlo_or_helo_if_needed()
            if settings.FUNCTIONS_SMTP_STARTTLS:
                client.starttls(context=strict_context())
                client.ehlo()  # nach dem Upgrade neu vorstellen (RFC 3207)
            client.mail(message["from"])
            for recipient in message["to"]:
                code, _ = client.rcpt(recipient)
                if code >= _PERMANENT:
                    return DeliveryResult(FAILED, f"Empfänger abgelehnt (Code {code}).")
                if code >= 400:  # noqa: PLR2004
                    return DeliveryResult(RETRY, f"Vorübergehend abgelehnt (Code {code}).")
            return _send_data(client, mail)
    except smtplib.SMTPResponseException as exc:
        state = FAILED if exc.smtp_code >= _PERMANENT else RETRY
        return DeliveryResult(state, f"Mailserver meldet Code {exc.smtp_code}.")
    except (smtplib.SMTPException, OSError) as exc:
        return DeliveryResult(RETRY, f"Mailserver nicht nutzbar ({type(exc).__name__}).")


def _send_data(client: smtplib.SMTP, mail: EmailMessage) -> DeliveryResult:
    """Ab hier ist unklar, ob die Nachricht angenommen wurde, wenn die Verbindung abbricht."""
    try:
        code, _ = client.data(mail.as_bytes())
    except smtplib.SMTPDataError as exc:
        state = FAILED if exc.smtp_code >= _PERMANENT else RETRY
        return DeliveryResult(state, f"Nachricht abgelehnt (Code {exc.smtp_code}).")
    except (smtplib.SMTPException, OSError) as exc:
        return DeliveryResult(
            UNKNOWN, f"Verbindung während der Übergabe abgebrochen ({type(exc).__name__})."
        )
    if code == 250:  # noqa: PLR2004
        return DeliveryResult(SENT)
    return DeliveryResult(UNKNOWN, f"Unerwartete Antwort {code}.")
