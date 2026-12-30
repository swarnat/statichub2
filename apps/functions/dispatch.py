"""Gemeinsame Prüfung und Ausführung eines Funktionsaufrufs.

Reihenfolge: Endpunkt, Funktionstyp, Größe, Zugriff, Rate-Limit, Eingabeschema,
Ausführung, Audit. Jede Ablehnung bekommt einen klaren HTTP-Status.
"""

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils import timezone

from apps.domains.models import Domain
from config.errorlog import log_failure

from .context import ExecutionContext
from .errors import FunctionError, InputValidationError
from .models import FunctionEndpoint, FunctionExecution
from .registry import FunctionType, get_type, validate_fields
from .snapshot import find_endpoint

logger = logging.getLogger(__name__)
_FORM = "application/x-www-form-urlencoded"
_JSON = "application/json"


def _json(status: int, body: dict[str, Any], extra: dict[str, str] | None = None) -> JsonResponse:
    response = JsonResponse(body, status=status)
    response["Cache-Control"] = "no-store"
    for key, value in (extra or {}).items():
        response[key] = value
    return response


def _error(
    status: int, code: str, message: str, extra: dict[str, str] | None = None
) -> JsonResponse:
    return _json(status, {"error": code, "message": message}, extra)


def client_hash(request: HttpRequest) -> str:
    forwarded = request.headers.get("X-Forwarded-For", "")
    address = forwarded.split(",")[0].strip() or request.META.get("REMOTE_ADDR", "")
    salted = f"{settings.SECRET_KEY}:{address}".encode()
    return hashlib.sha256(salted).hexdigest()


def _origin_ok(request: HttpRequest, allowed_hosts: set[str]) -> bool:
    for header in ("Origin", "Referer"):
        value = request.headers.get(header)
        if value:
            return (urlsplit(value).hostname or "").lower() in allowed_hosts
    return False


def _parse_body(request: HttpRequest, body: bytes) -> dict[str, Any]:
    content_type = request.headers.get("Content-Type", "").split(";")[0].strip().lower()
    if not body:
        return {}
    if content_type == _JSON:
        try:
            data = json.loads(body)
        except ValueError as exc:
            raise InputValidationError({"_body": "Kein gültiges JSON."}) from exc
        if not isinstance(data, dict):
            raise InputValidationError({"_body": "Das JSON muss ein Objekt sein."})
        return data
    if content_type == _FORM:
        pairs = parse_qsl(body.decode("utf-8", errors="replace"), keep_blank_values=True)
        return dict(pairs)
    raise InputValidationError({"_body": "Nicht unterstützter Inhaltstyp."})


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


def _rate_limited(request: HttpRequest, domain: Domain, path: str, limit: int) -> bool:
    since = timezone.now() - timedelta(minutes=1)
    return (
        FunctionExecution.objects.filter(
            domain=domain, path=path, client_hash=client_hash(request), created_at__gte=since
        ).count()
        >= limit
    )


def _reject(call: Call, function: str, response: JsonResponse, status: int) -> HttpResponse:
    call.record(function, status, "rejected")
    return response


def _screen(call: Call, endpoint: dict[str, Any]) -> tuple[HttpResponse | None, bytes]:
    """Größe, Zugriff und Rate-Limit. Liefert eine Ablehnung oder den gelesenen Körper."""
    request = call.request
    function = endpoint["function"]
    max_body = int(endpoint["max_body_bytes"])
    length = request.headers.get("Content-Length", "")
    too_large = _error(413, "payload_too_large", "Die Anfrage ist zu groß.")
    if length.isdigit() and int(length) > max_body:
        return _reject(call, function, too_large, 413), b""
    body = request.read(max_body + 1) if request.method == "POST" else b""
    if len(body) > max_body:
        return _reject(call, function, too_large, 413), b""
    if endpoint["access"] == FunctionEndpoint.Access.SAME_ORIGIN and not _origin_ok(
        request, call.allowed_hosts
    ):
        denied = _error(
            403, "forbidden_origin", "Der Aufruf ist nur von der eigenen Website erlaubt."
        )
        return _reject(call, function, denied, 403), b""
    if _rate_limited(request, call.domain, call.path, int(endpoint["rate_limit_per_minute"])):
        limited = _error(
            429,
            "rate_limited",
            "Zu viele Anfragen. Bitte später erneut versuchen.",
            {"Retry-After": "60"},
        )
        return _reject(call, function, limited, 429), b""
    return None, body


def _unknown_endpoint(call: Call) -> HttpResponse:
    method = call.request.method or ""
    methods = sorted(
        e["method"] for e in call.snapshot.get("endpoints", []) if e["path"] == call.path
    )
    if methods:
        response = _error(
            405, "method_not_allowed", "Methode nicht erlaubt.", {"Allow": ", ".join(methods)}
        )
        call.record("", 405, "rejected", f"{method} nicht erlaubt")
        return response
    call.record("", 404, "rejected")
    return _error(404, "not_found", "Unbekannter Endpunkt.")


def handle(call: Call) -> HttpResponse:
    request, path = call.request, call.path
    endpoint = find_endpoint(call.snapshot, request.method or "", path)
    if endpoint is None:
        return _unknown_endpoint(call)
    function = endpoint["function"]
    function_type: FunctionType | None = get_type(function)
    if function_type is None:
        call.record(function, 503, "error", "Funktionstyp nicht verfügbar")
        return _error(503, "function_unavailable", "Der Funktionstyp ist nicht verfügbar.")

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
        raw = _parse_body(request, body)
        fields = function_type.input_builder(config)
        data = {k: str(v) for k, v in validate_fields(fields, raw).items()}
    except InputValidationError as exc:
        call.record(function, 422, "rejected", "Eingabe ungültig")
        return _json(422, {"error": exc.code, "message": str(exc), "fields": exc.errors})

    ctx = ExecutionContext(
        domain=call.domain,
        revision_uuid=call.revision_uuid,
        environment=call.environment,
        execution_id=call.execution_id,
        identity=call.identity,
        path=path,
        idempotency_key=(request.headers.get("Idempotency-Key") or None),
        allowed_secrets=frozenset(function_type.secret_refs(config)),
        profiles=call.snapshot.get("profiles", {}),
    )
    try:
        outcome = function_type.handler(ctx, config, data)
    except FunctionError as exc:
        log_failure(
            logger, exc, "Funktion %s %s: %s", function, path, exc.code, level=logging.WARNING
        )
        call.record(function, exc.status, "error", str(exc))
        return _error(exc.status, exc.code, str(exc))
    except Exception:
        logger.exception("Unerwarteter Fehler in %s %s", function, path)
        call.record(function, 500, "error", "Interner Fehler")
        return _error(500, "internal_error", "Interner Fehler.")

    call.record(function, outcome.status, "ok")
    if outcome.redirect_to and _wants_html(request):
        response = HttpResponse(status=303)
        response["Location"] = outcome.redirect_to
        response["Cache-Control"] = "no-store"
        return response
    return _json(outcome.status, outcome.body)


def _wants_html(request: HttpRequest) -> bool:
    content_type = request.headers.get("Content-Type", "").split(";")[0].strip().lower()
    return content_type == _FORM and "text/html" in request.headers.get("Accept", "")
