"""`send_mail.v1`: Formular oder JSON wird per E-Mail zugestellt.

Absender und Empfänger stammen aus dem Zustellprofil, nie aus dem Request.
Die Zustellung läuft im Hintergrund. Das Reply-To wird validiert.
"""

import uuid
from collections.abc import Mapping
from typing import Any

from django.db import IntegrityError, transaction

from apps.domains.models import Domain
from apps.functions.context import ExecutionContext
from apps.functions.errors import ConfigError
from apps.functions.models import Environment, MailJob
from apps.functions.registry import Field, FunctionType, Outcome, register

TYPE_ID = "send_mail.v1"
_BODY_LIMIT = 5000


def _inputs(config: Mapping[str, Any]) -> tuple[Field, ...]:
    reply_field = config.get("reply_to_field")
    fields = []
    for name in config.get("fields", []):
        kind = "email" if name == reply_field else "string"
        fields.append(
            Field(
                name=name,
                kind=kind,
                required=name in config.get("required_fields", []),
                max_length=_BODY_LIMIT,
            )
        )
    return tuple(fields)


def _profiles(config: Mapping[str, Any]) -> set[str]:
    return {config["profile"]} if config.get("profile") else set()


def build_message(
    config: Mapping[str, Any], profile: Mapping[str, Any], data: Mapping[str, str]
) -> dict[str, Any]:
    """Baut die Nachricht. Absender und Empfänger kommen ausschließlich aus dem Profil."""
    lines = [f"{name}: {data[name]}" for name in config["fields"] if name in data]
    message: dict[str, Any] = {
        "from": profile["sender"],
        "to": list(profile["recipients"]),
        "subject": config["subject"],
        "body": "\n\n".join(lines),
    }
    reply_to = data.get(config.get("reply_to_field", ""))
    if reply_to:
        message["reply_to"] = reply_to
    return message


def handle(ctx: ExecutionContext, config: Mapping[str, Any], data: Mapping[str, str]) -> Outcome:
    profile = ctx.profiles.get(config["profile"])
    if profile is None or not profile.get("recipients"):
        raise ConfigError("Das Zustellprofil fehlt, ist deaktiviert oder hat keine Empfänger.")
    message = build_message(config, profile, data)
    if ctx.environment == Environment.PREVIEW:
        MailJob.objects.create(
            execution_id=ctx.execution_id,
            domain=ctx.domain,
            environment=ctx.environment,
            path=ctx.path,
            status=MailJob.Status.SIMULATED,
            message=message,
        )
        return Outcome(
            200,
            {
                "status": "simulated",
                "execution_id": str(ctx.execution_id),
                "note": "Vorschau: Es wurde keine E-Mail versendet.",
                "message": {k: v for k, v in message.items() if k != "from"},
            },
            redirect_to=config.get("redirect_to", ""),
        )
    if profile.get("provider"):
        message["provider"] = profile["provider"]
    job, created = enqueue(ctx.domain, ctx.path, ctx.execution_id, ctx.idempotency_key, message)
    return Outcome(
        202,
        {"status": "accepted", "execution_id": str(job.execution_id), "duplicate": not created},
        redirect_to=config.get("redirect_to", ""),
    )


def enqueue(
    domain: Domain,
    path: str,
    execution_id: uuid.UUID,
    idempotency_key: str | None,
    message: dict[str, Any],
) -> tuple[MailJob, bool]:
    """Legt den Job an. Gleiche Idempotenzkennung ergibt denselben Job (kein Doppelversand)."""
    if idempotency_key:
        existing = MailJob.objects.filter(
            domain=domain, path=path, idempotency_key=idempotency_key
        ).first()
        if existing is not None:
            return existing, False
    fields = {
        "execution_id": execution_id,
        "domain": domain,
        "path": path,
        "environment": Environment.PRODUCTION,
        "message": message,
        "idempotency_key": idempotency_key or None,
    }
    try:
        with transaction.atomic():
            return MailJob.objects.create(**fields), True
    except IntegrityError:
        # Parallele Anfrage mit derselben Idempotenzkennung hat gewonnen.
        return MailJob.objects.get(domain=domain, path=path, idempotency_key=idempotency_key), False


CONFIG_FIELDS = (
    Field("profile", "string", required=True, max_length=40, help="Name des Zustellprofils"),
    Field("subject", "string", required=True, max_length=200, help="Betreff"),
    Field("fields", "list_str", required=True, help="Erlaubte Formularfelder"),
    Field("required_fields", "list_str", help="Pflichtfelder"),
    Field("reply_to_field", "string", max_length=40, help="Feld mit der Antwortadresse"),
    Field("redirect_to", "path", max_length=200, help="Weiterleitung nach Erfolg (HTML-Formular)"),
)

register(
    FunctionType(
        id=TYPE_ID,
        title="E-Mail senden",
        config_fields=CONFIG_FIELDS,
        execution="background",
        preview="Simulation: Die Nachricht wird nur gespeichert, nie versendet.",
        methods=("POST",),
        output="202 mit Ausführungs-ID, Zustellung im Hintergrund",
        handler=handle,
        input_builder=_inputs,
        profile_refs=_profiles,
        deferrable=True,
    )
)
