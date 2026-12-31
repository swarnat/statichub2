"""Zugriffe der Auslieferungsknoten. LogLynx liest sie als zweite Datei neben Caddys Log."""

import fcntl
import json
import logging
import os
import time
from pathlib import Path

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.domains.models import Domain
from apps.functions import http
from apps.functions.views import node_only
from apps.nodes.accesslog import MAX_BATCH_BYTES, compact, encode
from config.errorlog import log_failure

logger = logging.getLogger(__name__)
MAX_FILE_BYTES = 50 * 1024 * 1024
_MAX_AHEAD = 3600
# LogLynx erkennt das Format nur an der ersten Zeile. Ohne Zeitstempel zählt sie nicht mit.
_HEAD = (
    json.dumps(
        {
            "level": "info",
            "ts": 0,
            "logger": "http.log.access.statichub",
            "msg": "Zugriffe der Auslieferungsknoten",
            "request": {},
        }
    ).encode()
    + b"\n"
)


@csrf_exempt  # NOSONAR - kein Cookie-Login, Schutz ist das Knoten-Token
@require_POST
@node_only
def receive(request: HttpRequest) -> HttpResponse:
    """Nimmt Zugriffe an. Domains ohne eingeschaltete Statistik werden verworfen."""
    body = http.read_body(request, 2 * MAX_BATCH_BYTES)
    if body is None:
        return http.too_large()
    if not settings.FEATURES.statistics:
        return HttpResponse(status=204)
    hosts = set(Domain.objects.filter(loglynx_enabled=True).values_list("hostname", flat=True))
    latest = time.time() + _MAX_AHEAD
    entries = (compact(line) for line in body.splitlines())
    data = encode(e for e in entries if e and e["request"]["host"] in hosts and e["ts"] <= latest)
    try:
        if data:
            append(Path(settings.NODE_ACCESS_LOG), data)
    except OSError as exc:
        log_failure(logger, exc, "Zugriffe der Knoten nicht gespeichert")
        return http.error(503, "unavailable", "Die Zugriffe konnten nicht gespeichert werden.")
    return HttpResponse(status=204)


def append(path: Path, data: bytes) -> None:
    """Hängt einen Block an und beginnt bei Bedarf eine neue Datei."""
    with path.with_suffix(".lock").open("wb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.is_file() and path.stat().st_size > MAX_FILE_BYTES:
            path.replace(path.with_suffix(".log.1"))
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(descriptor, "wb", buffering=0) as handle:
            # LogLynx überspringt nach jedem Lesen die nächste Zeile. Die Leerzeile fängt das ab.
            start = b"\n" if path.stat().st_size else _HEAD
            handle.write(start + data)
