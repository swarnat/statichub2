"""Annahme von Formulareingaben, die ein Knoten während eines Ausfalls gepuffert hat."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from django.db import DataError, transaction
from django.http import HttpRequest
from django.utils import timezone

from apps.domains.models import Domain
from apps.nodes.sealing import Envelope, UnsealError, unseal
from apps.releases.models import Revision
from config.errorlog import log_failure

from . import crypto, dispatch
from .errors import FunctionError
from .models import Environment, FunctionExecution, MailJob
from .registry import get_type
from .snapshot import find_endpoint

logger = logging.getLogger(__name__)
FindRevision = Callable[[Domain, str], Revision | None]


class RejectedError(Exception):
    """Eine Wiederholung hätte dasselbe Ergebnis."""


def accept(request: HttpRequest, envelope: Envelope, find_revision: FindRevision) -> None:
    """Übernimmt die Eingabe oder zeigt sie als abgelehnt im Portal. Danach löscht sie der Knoten.

    Jede andere Ausnahme lässt die Eingabe auf dem Knoten, er versucht es erneut.
    """
    key = crypto.queue_private_key()
    domain = Domain.objects.filter(uuid=envelope.domain).first()
    if domain is None:
        logger.error("Gepufferte Eingabe %s gehört zu keiner Domain", envelope.id)
        return
    # Die Antwort auf eine frühere Zustellung kann verloren gegangen sein.
    if FunctionExecution.objects.filter(execution_id=envelope.id).exists():
        return
    content: dict[str, Any] = {}
    try:
        content = unseal(envelope, key)
        with transaction.atomic():
            _run(request, envelope, domain, content, find_revision)
    except (RejectedError, UnsealError, FunctionError, DataError) as exc:
        log_failure(logger, exc, "Gepufferte Eingabe %s abgelehnt", envelope.id)
        _reject(envelope, domain, content, exc)


def _run(
    request: HttpRequest,
    envelope: Envelope,
    domain: Domain,
    content: dict[str, Any],
    find_revision: FindRevision,
) -> None:
    revision = find_revision(domain, str(content.get("revision", "")))
    if revision is None:
        raise RejectedError("Der Stand mit diesem Formular ist nicht mehr vorhanden.")
    endpoint = find_endpoint(revision.config_snapshot, "POST", envelope.path)
    function_type = get_type(endpoint["function"]) if endpoint else None
    data = content.get("data")
    if endpoint is None or function_type is None or not function_type.deferrable:
        raise RejectedError("Das Formular nimmt keine verzögerten Eingaben an.")
    if not isinstance(data, dict):
        raise RejectedError("Die Eingabe hat ein unbekanntes Format.")
    call = dispatch.Call(
        request=request,
        domain=domain,
        snapshot=revision.config_snapshot,
        revision_uuid=revision.uuid,
        environment=Environment.PRODUCTION,
        path=envelope.path,
        allowed_hosts={domain.hostname},
        execution_id=envelope.uuid,
    )
    config = endpoint["config"]
    cleaned = dispatch.clean_input(function_type, config, data)
    context = dispatch.context(call, function_type, config, str(content.get("key") or envelope.id))
    outcome = function_type.handler(context, config, cleaned)
    call.record(endpoint["function"], outcome.status, "ok", _note(content))


def _note(content: dict[str, Any]) -> str:
    received = content.get("received")
    if not isinstance(received, int | float):
        return "Während eines Ausfalls angenommen"
    local = timezone.localtime(datetime.fromtimestamp(received, UTC))
    return f"Während eines Ausfalls angenommen am {local:%d.%m.%Y um %H:%M}"


def _reject(envelope: Envelope, domain: Domain, content: dict[str, Any], exc: Exception) -> None:
    data = content.get("data")
    fields = data.items() if isinstance(data, dict) else ()
    # PostgreSQL speichert weder Nullzeichen noch einzelne Ersatzzeichen (Surrogate).
    text = "\n\n".join(f"{name}: {value}" for name, value in fields).replace("\0", "")
    body = text.encode(errors="replace").decode()
    reason = "Ungültige Zeichen." if isinstance(exc, DataError) else str(exc)
    MailJob.objects.update_or_create(
        execution_id=envelope.id,
        defaults={
            "domain": domain,
            "environment": Environment.PRODUCTION,
            "path": envelope.path[:200],
            "status": MailJob.Status.FAILED,
            "message": {"rejected": True, "body": body},
            "error": f"{_note(content)}, aber abgelehnt: {reason}"[:300],
            "finished_at": timezone.now(),
        },
    )
