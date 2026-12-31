"""Prüfungen und Antworten eines Aufrufs ohne Datenbank. Master und Knoten verwenden dieselben."""

import json
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from django.http import HttpRequest, HttpResponse, JsonResponse

from .errors import InputValidationError

FORM = "application/x-www-form-urlencoded"
JSON = "application/json"
IDEMPOTENCY_KEY_LENGTH = 128


def json_response(
    status: int, body: dict[str, Any], extra: dict[str, str] | None = None
) -> JsonResponse:
    response = JsonResponse(body, status=status)
    response["Cache-Control"] = "no-store"
    for key, value in (extra or {}).items():
        response[key] = value
    return response


def error(
    status: int, code: str, message: str, extra: dict[str, str] | None = None
) -> JsonResponse:
    return json_response(status, {"error": code, "message": message}, extra)


def too_large() -> JsonResponse:
    return error(413, "payload_too_large", "Die Anfrage ist zu groß.")


def forbidden_origin() -> JsonResponse:
    return error(403, "forbidden_origin", "Der Aufruf ist nur von der eigenen Website erlaubt.")


def rate_limited() -> JsonResponse:
    message = "Zu viele Anfragen. Bitte später erneut versuchen."
    return error(429, "rate_limited", message, {"Retry-After": "60"})


def invalid_input(exc: InputValidationError) -> JsonResponse:
    return json_response(422, {"error": exc.code, "message": str(exc), "fields": exc.errors})


def read_body(request: HttpRequest, limit: int) -> bytes | None:
    """Gelesener Körper oder `None`, wenn er größer als `limit` ist."""
    length = request.headers.get("Content-Length", "")
    if length.isdigit() and int(length) > limit:
        return None
    body = request.read(limit + 1)
    return body if len(body) <= limit else None


def origin_ok(request: HttpRequest, allowed_hosts: set[str]) -> bool:
    for header in ("Origin", "Referer"):
        value = request.headers.get(header)
        if value:
            return (urlsplit(value).hostname or "").lower() in allowed_hosts
    return False


def _content_type(request: HttpRequest) -> str:
    return request.headers.get("Content-Type", "").split(";")[0].strip().lower()


def parse_body(request: HttpRequest, body: bytes) -> dict[str, Any]:
    if not body:
        return {}
    if _content_type(request) == JSON:
        try:
            data = json.loads(body)
        except ValueError as exc:
            raise InputValidationError({"_body": "Kein gültiges JSON."}) from exc
        if not isinstance(data, dict):
            raise InputValidationError({"_body": "Das JSON muss ein Objekt sein."})
        return data
    if _content_type(request) == FORM:
        pairs = parse_qsl(body.decode("utf-8", errors="replace"), keep_blank_values=True)
        return dict(pairs)
    raise InputValidationError({"_body": "Nicht unterstützter Inhaltstyp."})


def idempotency_key(request: HttpRequest) -> str | None:
    key = request.headers.get("Idempotency-Key") or None
    if key and len(key) > IDEMPOTENCY_KEY_LENGTH:
        raise InputValidationError(
            {"Idempotency-Key": f"Höchstens {IDEMPOTENCY_KEY_LENGTH} Zeichen."}
        )
    return key


def success(request: HttpRequest, status: int, body: dict[str, Any], target: str) -> HttpResponse:
    """HTML-Formulare gehen zur Dankeseite, alle anderen Aufrufe erhalten JSON."""
    wants_html = _content_type(request) == FORM and "text/html" in request.headers.get("Accept", "")
    if not (target and wants_html):
        return json_response(status, body)
    response = HttpResponse(status=303)
    response["Location"] = target
    response["Cache-Control"] = "no-store"
    return response
