"""Gemeinsame Prüfung und Ausführung eines Funktionsaufrufs.

Reihenfolge: Endpunkt, Funktionstyp, Größe, Zugriff, Rate-Limit, Eingabeschema,
Ausführung, Audit. Jede Ablehnung bekommt einen klaren HTTP-Status.
"""

import hashlib
import logging
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.utils import timezone

from apps.core.network import request_visitor
from apps.domains.models import Domain
from config.errorlog import log_failure

from . import http
from .context import ExecutionContext
from .errors import FunctionError, InputValidationError
from .models import FunctionEndpoint, FunctionExecution
from .registry import FunctionType, get_type, validate_fields
from .snapshot import find_endpoint

logger = logging.getLogger(__name__)


def client_hash(request: HttpRequest) -> str:
    address, _ = request_visitor(request)
    salted = f"{settings.SECRET_KEY}:{address}".encode()
    return hashlib.sha256(salted).hexdigest()


@dataclass(frozen=True)
class Call:
    """Alles, was zu einem Aufruf gehört und für Audit und Ausführung gebraucht wird."""

    request: HttpRequest
    domain: Domain
    snapshot: dict[str, Any]
    revision_uuid: uuid.UUID | None
    environment: str
    path: str
    allowed_hosts: set[str]
    identity: str = "anonymous"
    execution_id: uuid.UUID = field(default_factory=uuid.uuid4)

    def record(self, function: str, status: int, outcome: str, detail: str = "") -> None:
        FunctionExecution.objects.create(
            execution_id=self.execution_id,
            domain=self.domain,
            revision_uuid=self.revision_uuid,
            environment=self.environment,
            method=self.request.method or "",
            path=self.path,
            function=function,
            status_code=status,
            outcome=outcome,
            detail=detail[:300],
            client_hash=client_hash(self.request),
        )


def _recent_calls(call: Call) -> int:
    since = timezone.now() - timedelta(minutes=1)
    return FunctionExecution.objects.filter(
        domain=call.domain,
        path=call.path,
        client_hash=client_hash(call.request),
        created_at__gte=since,
    ).count()


def _reject(call: Call, endpoint: dict[str, Any], response: HttpResponse) -> HttpResponse:
    """Über dem Limit bleibt es bei einem Eintrag, sonst füllen Besucher die Datenbank."""
    if _recent_calls(call) <= int(endpoint["rate_limit_per_minute"]):
        call.record(endpoint["function"], response.status_code, "rejected")
    return response


def _screen(call: Call, endpoint: dict[str, Any]) -> tuple[HttpResponse | None, bytes]:
    """Größe, Zugriff und Rate-Limit. Liefert eine Ablehnung oder den gelesenen Körper."""
    request = call.request
    limit = int(endpoint["max_body_bytes"])
    body = http.read_body(request, limit) if request.method == "POST" else b""
    if body is None:
        return _reject(call, endpoint, http.too_large()), b""
    if endpoint["access"] == FunctionEndpoint.Access.SAME_ORIGIN and not http.origin_ok(
        request, call.allowed_hosts
    ):
        return _reject(call, endpoint, http.forbidden_origin()), b""
    if _recent_calls(call) >= int(endpoint["rate_limit_per_minute"]):
        return _reject(call, endpoint, http.rate_limited()), b""
    return None, body


def _unknown_endpoint(call: Call) -> HttpResponse:
    """Ohne Protokolleintrag: Der Pfad ist frei wählbar und kein Limit greift."""
    methods = sorted(
        e["method"] for e in call.snapshot.get("endpoints", []) if e["path"] == call.path
    )
    if methods:
        return http.error(
            405, "method_not_allowed", "Methode nicht erlaubt.", {"Allow": ", ".join(methods)}
        )
    return http.error(404, "not_found", "Unbekannter Endpunkt.")


def handle(call: Call) -> HttpResponse:
    request, path = call.request, call.path
    endpoint = find_endpoint(call.snapshot, request.method or "", path)
    if endpoint is None:
        return _unknown_endpoint(call)
    function = endpoint["function"]
    function_type: FunctionType | None = get_type(function)
    if function_type is None:
        call.record(function, 503, "error", "Funktionstyp nicht verfügbar")
        return http.error(503, "function_unavailable", "Der Funktionstyp ist nicht verfügbar.")

    rejection, body = _screen(call, endpoint)
    if rejection is not None:
        return rejection
    return _execute(call, endpoint, function_type, body)


def _execute(
    call: Call, endpoint: dict[str, Any], function_type: FunctionType, body: bytes
) -> HttpResponse:
    request, path, function = call.request, call.path, endpoint["function"]
    config = endpoint["config"]
    try:
        data = clean_input(function_type, config, http.parse_body(request, body))
        key = http.idempotency_key(request)
    except InputValidationError as exc:
        call.record(function, 422, "rejected", "Eingabe ungültig")
        return http.invalid_input(exc)

    try:
        outcome = function_type.handler(context(call, function_type, config, key), config, data)
    except FunctionError as exc:
        log_failure(
            logger, exc, "Funktion %s %s: %s", function, path, exc.code, level=logging.WARNING
        )
        call.record(function, exc.status, "error", str(exc))
        return http.error(exc.status, exc.code, str(exc))
    except Exception:
        logger.exception("Unerwarteter Fehler in %s %s", function, path)
        call.record(function, 500, "error", "Interner Fehler")
        return http.error(500, "internal_error", "Interner Fehler.")

    call.record(function, outcome.status, "ok")
    return http.success(request, outcome.status, outcome.body, outcome.redirect_to)


def clean_input(
    function_type: FunctionType, config: dict[str, Any], raw: dict[str, Any]
) -> dict[str, str]:
    fields = function_type.input_builder(config)
    return {k: str(v) for k, v in validate_fields(fields, raw).items()}


def context(
    call: Call, function_type: FunctionType, config: dict[str, Any], key: str | None
) -> ExecutionContext:
    return ExecutionContext(
        domain=call.domain,
        revision_uuid=call.revision_uuid,
        environment=call.environment,
        execution_id=call.execution_id,
        identity=call.identity,
        path=call.path,
        idempotency_key=key,
        allowed_secrets=frozenset(function_type.secret_refs(config)),
        profiles=call.snapshot.get("profiles", {}),
    )
