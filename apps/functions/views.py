"""Eingänge für Funktionsaufrufe: Produktion (über Caddy) und Vorschau."""

import hmac
import logging
import uuid
from collections.abc import Callable
from functools import wraps

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.domains.models import Domain
from apps.nodes.models import Node
from apps.nodes.protocol import ANSWER_HEADER, NODE_HEADER, REVISION_HEADER, ProtocolError
from apps.nodes.sealing import Envelope
from apps.releases import storage
from apps.releases.models import ReleaseEvent, Revision
from apps.releases.services import PUBLICATIONS
from config.errorlog import log_failure

from . import crypto, deferred, dispatch, http
from .errors import ConfigError
from .models import Environment

logger = logging.getLogger(__name__)
_METHODS = ["GET", "POST"]
_MAX_ENTRY = 2 * 1024 * 1024


def _reject(status: int, code: str, message: str) -> JsonResponse:
    return JsonResponse({"error": code, "message": message}, status=status)


def live_revision_for(domain: Domain) -> Revision | None:
    """Release-ID aus derselben Quelle wie die statischen Dateien: der Live-Zeiger."""
    pointer = storage.read_live_pointer(domain.uuid)
    if pointer is None:
        return None
    return Revision.objects.filter(domain=domain, uuid=pointer).first()


# Kein Cookie-Login: Schutz sind Herkunftsprüfung und Zugriffsregel im Dispatcher.
@csrf_exempt  # NOSONAR
@require_http_methods(_METHODS)
def production(request: HttpRequest, rest: str) -> HttpResponse:
    """Aufrufe von Caddy. Domain und Token setzt Caddy, nie der Besucher."""
    expected = settings.INTERNAL_TOKEN
    given = request.headers.get("X-StaticHub-Internal", "")
    if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
        return _reject(403, "forbidden", "Nicht erlaubt.")
    try:
        domain_uuid = uuid.UUID(request.headers.get("X-StaticHub-Domain", ""))
    except ValueError:
        return _reject(400, "bad_domain", "Domain fehlt.")
    return _dispatch(request, domain_uuid, rest, live_revision_for)


def node_only[**P](view: Callable[P, HttpResponse]) -> Callable[P, HttpResponse]:
    """Prüft das Knoten-Token und kennzeichnet die Antwort als endgültig."""

    @wraps(view)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> HttpResponse:
        token = args[0].headers.get(NODE_HEADER, "")  # type: ignore[attr-defined]  # HttpRequest
        if settings.NODES_ENABLED and Node.authenticate(token):
            response = view(*args, **kwargs)
        else:
            response = _reject(403, "forbidden", "Nicht erlaubt.")
        response[ANSWER_HEADER] = "1"
        return response

    return wrapper


@csrf_exempt  # NOSONAR
@require_http_methods(_METHODS)
@node_only
def from_node(request: HttpRequest, domain_uuid: uuid.UUID, rest: str) -> HttpResponse:
    """Aufrufe, die ein Auslieferungsknoten über das VPN durchreicht."""
    served = request.headers.get(REVISION_HEADER, "")
    return _dispatch(request, domain_uuid, rest, lambda domain: _served_revision(domain, served))


@require_GET
@node_only
def queue_key(request: HttpRequest) -> HttpResponse:  # noqa: ARG001
    """Öffentlicher Schlüssel für gepufferte Eingaben. Leer, wenn keine angenommen werden."""
    try:
        key = crypto.queue_private_key().public_key().public_bytes_raw()
    except ConfigError as exc:
        log_failure(logger, exc, "Knoten können Formulareingaben nicht puffern")
        key = b""
    return HttpResponse(key, content_type="application/octet-stream")


@csrf_exempt  # NOSONAR
@require_POST
@node_only
def queue_entry(request: HttpRequest) -> HttpResponse:
    """Gepufferte Eingabe. Status 204 heißt: erledigt, der Knoten darf sie löschen."""
    body = http.read_body(request, _MAX_ENTRY)
    try:
        envelope = Envelope.load(body or b"")
        deferred.accept(request, envelope, _served_revision)
    except ProtocolError as exc:
        log_failure(logger, exc, "Gepufferte Eingabe nicht lesbar")
        return _reject(400, "invalid_entry", str(exc))
    except ConfigError as exc:
        log_failure(logger, exc, "Gepufferte Eingabe noch nicht übernommen")
        return _reject(503, exc.code, str(exc))
    return HttpResponse(status=204)


def _served_revision(domain: Domain, served: str) -> Revision | None:
    """Revision, deren Seiten der Knoten gerade zeigt. Entwürfe zählen nie dazu."""
    try:
        revision = Revision.objects.filter(domain=domain, uuid=uuid.UUID(served)).first()
    except ValueError:
        return None
    if revision is None or storage.read_live_pointer(domain.uuid) == revision.uuid:
        return revision
    published = ReleaseEvent.objects.filter(
        domain=domain, revision=revision, action__in=PUBLICATIONS
    ).exists()
    return revision if published else None


def _dispatch(
    request: HttpRequest,
    domain_uuid: uuid.UUID,
    rest: str,
    find_revision: Callable[[Domain], Revision | None],
) -> HttpResponse:
    domain = Domain.objects.filter(uuid=domain_uuid).first()
    if domain is None:
        return _reject(404, "unknown_domain", "Unbekannte Domain.")
    revision = find_revision(domain)
    if revision is None:
        return _reject(404, "no_release", "Diese Domain hat keinen Live-Stand.")
    call = dispatch.Call(
        request=request,
        domain=domain,
        snapshot=revision.config_snapshot,
        revision_uuid=revision.uuid,
        environment=Environment.PRODUCTION,
        path="/" + rest,
        allowed_hosts={domain.hostname},
    )
    return dispatch.handle(call)
