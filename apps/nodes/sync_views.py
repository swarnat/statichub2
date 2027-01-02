"""Schnittstelle für die Knoten. Eigener Dienst, nur über das VPN erreichbar."""

import json
import logging
import uuid
from collections.abc import Callable
from functools import wraps
from typing import Concatenate

from django.conf import settings
from django.http import FileResponse, HttpRequest, HttpResponse, JsonResponse
from django.http.response import HttpResponseBase
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from apps.domains.models import Domain
from apps.functions.snapshot import deferrable_forms
from apps.releases import blobs, storage
from apps.releases.archive import safe_relative_path
from apps.releases.errors import InvalidArchiveError
from apps.releases.models import Revision
from config.errorlog import log_failure

from . import certificates
from .models import Node
from .protocol import NODE_HEADER, Site, digest, encode, is_hash

logger = logging.getLogger(__name__)
_REPORT_LIMIT = 16_384


class InconsistentStateError(Exception):
    """Live-Zeiger und Datenbank widersprechen sich, der Knoten soll nichts ändern."""


def node_view[**P](
    view: Callable[Concatenate[HttpRequest, Node, P], HttpResponseBase],
) -> Callable[..., HttpResponseBase]:
    @wraps(view)
    def wrapper(request: HttpRequest, *args: P.args, **kwargs: P.kwargs) -> HttpResponseBase:
        node = Node.authenticate(request.headers.get(NODE_HEADER, ""))
        if node is None:
            return HttpResponse(status=401)
        response = view(request, node, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response

    return wrapper


def _live(domain: Domain) -> Revision | None:
    """Maßgeblich ist der Live-Zeiger, wie bei der Auslieferung auf dem Master."""
    pointer = storage.read_live_pointer(domain.uuid)
    if pointer is None:
        if domain.live_revision_id is None:
            return None
        raise InconsistentStateError(f"Der Live-Zeiger von {domain.hostname} fehlt.")
    revision = Revision.objects.filter(domain=domain, uuid=pointer).first()
    if revision is None:
        raise InconsistentStateError(f"Der Live-Zeiger von {domain.hostname} ist unbekannt.")
    return revision


def _site(domain: Domain) -> Site:
    revision = _live(domain)
    pem = certificates.bundle(domain.hostname)
    return Site(
        uuid=str(domain.uuid),
        hostname=domain.hostname,
        revision=str(revision.uuid) if revision else "",
        artifact=revision.artifact_hash if revision else "",
        certificate=digest(pem) if pem else "",
        forms=tuple(deferrable_forms(revision.config_snapshot)) if revision else (),
        statistics=settings.FEATURES.statistics and domain.loglynx_enabled,
        username=domain.access_username if domain.access_enabled else "",
        password_hash=domain.access_password_hash if domain.access_enabled else "",
    )


@require_GET
@node_view
def state(request: HttpRequest, node: Node) -> HttpResponse:
    try:
        body = encode([_site(d) for d in Domain.objects.order_by("hostname")])
    except InconsistentStateError as exc:
        log_failure(logger, exc, "Sollzustand für Knoten nicht verfügbar")
        return HttpResponse(status=503)
    current = digest(body)
    node.seen(current)
    if request.headers.get("If-None-Match") == f'"{current}"':
        response = HttpResponse(status=304)
    else:
        response = HttpResponse(body, content_type="application/json")
    response["ETag"] = f'"{current}"'
    return response


def _live_domain(domain_uuid: uuid.UUID) -> tuple[Domain, Revision] | None:
    domain = Domain.objects.filter(uuid=domain_uuid).first()
    revision = _live(domain) if domain else None
    return (domain, revision) if domain and revision else None


@require_GET
@node_view
def manifest(
    request: HttpRequest,  # noqa: ARG001
    node: Node,  # noqa: ARG001
    domain_uuid: uuid.UUID,
    artifact: str,
) -> HttpResponse:
    """Dateiliste des Live-Stands. Entwürfe und alte Revisionen gibt es hier nicht."""
    try:
        live = _live_domain(domain_uuid)
        if live is None or live[1].artifact_hash != artifact:
            return HttpResponse(status=404)
        return JsonResponse(blobs.manifest(storage.artifact_path(domain_uuid, artifact)))
    except (InconsistentStateError, blobs.ArtifactIntegrityError, OSError) as exc:
        log_failure(logger, exc, "Artefakt von %s nicht lesbar", domain_uuid)
        return HttpResponse(status=503)


@require_GET
@node_view
def file(
    request: HttpRequest,
    node: Node,  # noqa: ARG001
    domain_uuid: uuid.UUID,
    artifact: str,
) -> HttpResponseBase:
    """Eine Datei des Live-Stands. Andere Stände der Domain sind auch mit Hash nicht abrufbar."""
    try:
        live = _live_domain(domain_uuid)
        name = safe_relative_path(request.GET.get("path", ""))
        if live is None or live[1].artifact_hash != artifact:
            return HttpResponse(status=404)
        path = storage.artifact_path(domain_uuid, artifact) / name
        if path.is_symlink() or not path.is_file():
            return HttpResponse(status=404)
        return FileResponse(path.open("rb"), content_type="application/octet-stream")
    except InvalidArchiveError:
        return HttpResponse(status=404)
    except (InconsistentStateError, OSError) as exc:
        log_failure(logger, exc, "Datei von %s nicht lesbar", domain_uuid)
        return HttpResponse(status=503)


@require_GET
@node_view
def certificate(
    request: HttpRequest,  # noqa: ARG001
    node: Node,  # noqa: ARG001
    domain_uuid: uuid.UUID,
) -> HttpResponse:
    domain = Domain.objects.filter(uuid=domain_uuid).first()
    pem = certificates.bundle(domain.hostname) if domain else None
    if pem is None:
        return HttpResponse(status=404)
    return HttpResponse(pem, content_type="application/x-pem-file")


@csrf_exempt  # NOSONAR - kein Cookie-Login, Schutz ist das Knoten-Token
@require_POST
@node_view
def report(request: HttpRequest, node: Node) -> HttpResponse:
    body = request.read(_REPORT_LIMIT + 1)
    try:
        data = json.loads(body) if len(body) <= _REPORT_LIMIT else None
    except ValueError:
        data = None
    if (
        not isinstance(data, dict)
        or not is_hash(data.get("state"))
        or not isinstance(data.get("problem"), str)
    ):
        return HttpResponse(status=400)
    node.report(data["state"], data["problem"])
    return HttpResponse(status=204)
