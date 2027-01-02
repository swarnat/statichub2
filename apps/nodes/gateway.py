"""Formulardienst eines Knotens: reicht Aufrufe durch und puffert nur bei Ausfall des Masters.

Läuft ohne Datenbank und in genau einem Prozess, denn das Rate-Limit liegt im Arbeitsspeicher.
"""

import logging
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import Any
from urllib.parse import quote

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.core.network import visitor
from apps.functions import http
from apps.functions.errors import InputValidationError
from apps.functions.registry import Field, validate_fields
from config.errorlog import log_failure

from .protocol import (
    ANSWER_HEADER,
    CLIENT_HEADER,
    MAX_BODY_BYTES,
    NODE_HEADER,
    REVISION_HEADER,
    Form,
    ProtocolError,
)
from .queue import Queue, QueueError, Rules
from .sealing import seal

logger = logging.getLogger(__name__)
_CONNECT_TIMEOUT = 3
_ANSWER_TIMEOUT = 25
_MAX_ANSWER = 16 * 1024 * 1024
_WINDOW = 60.0
_MAX_CLIENTS = 10_000
_SERVER_ERROR = 500
_REQUEST_HEADERS = ("Content-Type", "Origin", "Referer", "Accept")
_ANSWER_HEADERS = ("Content-Type", "Location", "Allow", "Retry-After", "Cache-Control")


class UnansweredError(Exception):
    """Der Master hat den Aufruf nicht oder nicht nachweisbar bearbeitet."""


class RateLimit:
    """Gleitendes Fenster je Website, Pfad und Besucher, mit begrenztem Speicher."""

    def __init__(self) -> None:
        self._seen: dict[tuple[str, str, str], deque[float]] = {}
        self._lock = threading.Lock()

    def exceeded(self, key: tuple[str, str, str], limit: int) -> bool:
        now = time.monotonic()
        with self._lock:
            # Neu eingefügt steht der Besucher hinten, vorn steht der am längsten inaktive.
            times = self._seen.pop(key, None) or deque()
            if len(self._seen) >= _MAX_CLIENTS:
                del self._seen[next(iter(self._seen))]
            self._seen[key] = times
            while times and now - times[0] >= _WINDOW:
                times.popleft()
            if len(times) >= limit:
                return True
            times.append(now)
            return False


_limits = RateLimit()


def _setting(name: str) -> Any:
    """Werte aus `config.settings.forms`. Die Einstellungen des Masters kennen sie nicht."""
    return getattr(settings, name)


@dataclass(frozen=True)
class Submission:
    request: HttpRequest
    site: uuid.UUID
    path: str
    body: bytes
    ident: uuid.UUID
    key: str


# Kein Cookie-Login: Schutz sind Herkunftsprüfung und Zugriffsregel, wie auf dem Master.
@csrf_exempt  # NOSONAR
@require_POST
def submit(request: HttpRequest, site: uuid.UUID, rest: str) -> HttpResponse:
    queue, path = Queue(Path(_setting("QUEUE_ROOT"))), "/" + rest
    rules = _rules(queue, site)
    form = rules.find(path) if rules else None
    body = http.read_body(request, form.max_body_bytes if form else MAX_BODY_BYTES)
    if body is None:
        return http.too_large()
    ident = uuid.uuid4()
    try:
        # Der Schlüssel steht vor dem ersten Versuch fest. Ging nur die Antwort des Masters
        # verloren, erkennt er die spätere Zustellung daran als Wiederholung.
        key = http.idempotency_key(request) or str(ident)
    except InputValidationError as exc:
        return http.invalid_input(exc)
    submission = Submission(request, site, path, body, ident, key)
    try:
        return _forward(submission, rules, known=form is not None)
    except UnansweredError as exc:
        # Der Pfad kommt vom Besucher und gehört nicht ungeprüft ins Log.
        log_failure(logger, exc, "Aufruf für %s nicht durchgereicht", site, level=logging.WARNING)
    return _defer(queue, submission, rules, form) if rules and form else _offline()


def _rules(queue: Queue, site: uuid.UUID) -> Rules | None:
    try:
        return queue.rules(site)
    except (OSError, ValueError, KeyError, TypeError, ProtocolError) as exc:
        log_failure(logger, exc, "Prüfregeln von %s nicht lesbar", site)
        return None


def _offline() -> HttpResponse:
    message = "Der Dienst ist vorübergehend nicht erreichbar."
    return http.error(503, "unavailable", message, {"Retry-After": "60"})


def _forward(submission: Submission, rules: Rules | None, *, known: bool) -> HttpResponse:
    source = submission.request.headers
    headers = {name: source[name] for name in _REQUEST_HEADERS if name in source}
    headers |= {
        "Idempotency-Key": submission.key,
        NODE_HEADER: _setting("NODE_TOKEN"),
        CLIENT_HEADER: source.get(CLIENT_HEADER, ""),
        REVISION_HEADER: rules.revision if rules else "",
    }
    target = f"/node/functions/{submission.site}{quote(submission.path)}"
    connection = HTTPConnection(
        _setting("MASTER_HOST"), _setting("MASTER_PORT"), timeout=_CONNECT_TIMEOUT
    )
    try:
        connection.connect()
        connection.sock.settimeout(_ANSWER_TIMEOUT)
        connection.request("POST", target, submission.body, headers)
        answer = connection.getresponse()
        content = answer.read(_MAX_ANSWER)
    except (OSError, HTTPException, ValueError) as exc:
        raise UnansweredError("Der Master ist nicht erreichbar.") from exc
    finally:
        connection.close()
    # Ohne Kennung stammt die Antwort von Caddy oder von einem Django ohne Datenbank.
    if not answer.headers.get(ANSWER_HEADER) and (known or answer.status >= _SERVER_ERROR):
        raise UnansweredError(f"Der Master antwortet mit Status {answer.status}.")
    response = HttpResponse(content, status=answer.status)
    for name in _ANSWER_HEADERS:
        if name in answer.headers:
            response[name] = answer.headers[name]
    return response


def _defer(queue: Queue, submission: Submission, rules: Rules, form: Form) -> HttpResponse:
    """Dieselben Prüfungen wie auf dem Master, danach verschlüsselt ablegen."""
    request = submission.request
    if form.same_origin and not http.origin_ok(request, {rules.hostname}):
        return http.forbidden_origin()
    key = (
        str(submission.site),
        submission.path,
        visitor(request.headers.get(CLIENT_HEADER, ""))[0],
    )
    if _limits.exceeded(key, form.rate_limit_per_minute):
        return http.rate_limited()
    fields = tuple(
        Field(f.name, f.kind, required=f.required, max_length=f.max_length) for f in form.fields
    )
    try:
        data = validate_fields(fields, http.parse_body(request, submission.body))
        _store(queue, submission, rules, data)
    except InputValidationError as exc:
        return http.invalid_input(exc)
    except (OSError, QueueError) as exc:
        log_failure(logger, exc, "Eingabe für %s nicht gepuffert", submission.path)
        return _offline()
    answer = {"status": "accepted", "execution_id": str(submission.ident), "duplicate": False}
    return http.success(request, 202, answer, form.redirect_to)


def _store(queue: Queue, submission: Submission, rules: Rules, data: dict[str, Any]) -> None:
    ident, site, path = str(submission.ident), str(submission.site), submission.path
    public_key = queue.key()
    if not public_key:
        raise QueueError("Ohne Schlüssel des Masters wird nichts gepuffert.")
    content = {
        "revision": rules.revision,
        "received": time.time(),
        "key": submission.key,
        "data": data,
    }
    queue.add(submission.site, submission.ident, seal(public_key, ident, site, path, content))
    logger.info("Eingabe %s für %s%s gepuffert", ident, rules.hostname, path)
