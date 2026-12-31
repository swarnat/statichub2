"""Eingänge für Funktionsaufrufe: Produktion (über Caddy) und Vorschau."""

import hmac
import uuid

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from apps.domains.models import Domain
from apps.nodes.models import Node
from apps.nodes.protocol import NODE_HEADER
from apps.releases import storage
from apps.releases.models import Revision

from . import dispatch
from .models import Environment

_METHODS = ["GET", "POST"]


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
    return _dispatch(request, domain_uuid, rest)


@csrf_exempt  # NOSONAR
@require_http_methods(_METHODS)
def from_node(request: HttpRequest, domain_uuid: uuid.UUID, rest: str) -> HttpResponse:
    """Aufrufe, die ein Auslieferungsknoten über das VPN durchreicht."""
    if not settings.NODES_ENABLED or not Node.authenticate(request.headers.get(NODE_HEADER, "")):
        return _reject(403, "forbidden", "Nicht erlaubt.")
    return _dispatch(request, domain_uuid, rest)


def _dispatch(request: HttpRequest, domain_uuid: uuid.UUID, rest: str) -> HttpResponse:
    domain = Domain.objects.filter(uuid=domain_uuid).first()
    if domain is None:
        return _reject(404, "unknown_domain", "Unbekannte Domain.")
    revision = live_revision_for(domain)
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
