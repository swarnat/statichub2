"""Auslieferung von Draft und Live-Stand auf den beiden festen Vorschau-Adressen."""

import base64
from typing import NamedTuple

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_safe

from apps.domains.hosts import HostKind, classify_host
from apps.domains.models import Domain
from apps.releases import storage
from apps.releases.models import Revision
from apps.releases.serve import serve_revision_file
from apps.releases.services import live_revision_for

from .access import credentials
from .services import lookup_link

_NOTICES = {
    "no_draft": (200, "Kein Draft vorhanden", "Aktuell gibt es keinen Draft für diese Adresse."),
    "no_live": (200, "Kein Live-Stand vorhanden", "Diese Website ist noch nicht veröffentlicht."),
    "locked": (401, "Anmeldung erforderlich", "Bitte die Zugangsdaten der Vorschau verwenden."),
}


def _notice(request: HttpRequest, key: str) -> HttpResponse:
    status, title, text = _NOTICES[key]
    response = render(
        request, "previews/notice.html", {"title": title, "text": text}, status=status
    )
    return _harden(response)


def _harden[R: HttpResponseBase](response: R) -> R:
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Referrer-Policy"] = "no-referrer"
    return response


class _Target(NamedTuple):
    """Was die aufgerufene Vorschau-Adresse zeigt."""

    domain: Domain
    live: bool
    revision: Revision | None


def _target_for_host(request: HttpRequest) -> _Target:
    match = classify_host(request.get_host())
    if (
        match is None
        or match.domain is None
        or match.kind not in {HostKind.DRAFT, HostKind.LIVE_PREVIEW}
    ):
        raise Http404
    domain = match.domain
    if match.kind == HostKind.LIVE_PREVIEW:
        # Wie bei Caddy zählt der Live-Zeiger, auch wenn eine Veröffentlichung abgebrochen ist.
        return _Target(domain, live=True, revision=live_revision_for(domain))
    return _Target(domain, live=False, revision=domain.draft_revision)


def _guest_access(domain: Domain, header: str) -> bool:
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        username, _, password = (
            base64.b64decode(value.strip(), validate=True).decode("ascii").partition(":")
        )
    except ValueError:
        return False
    if username != "guest":
        return False
    guest = lookup_link(domain, password)
    return guest is not None and guest.status() == "ok"


def _gate(request: HttpRequest, target: _Target) -> HttpResponse | None:
    domain = target.domain
    if target.revision is None:
        return _notice(request, "no_live" if target.live else "no_draft")
    header = request.META.pop("HTTP_AUTHORIZATION", "")
    if credentials(domain).accepts(header) or _guest_access(domain, header):
        return None
    response = _notice(request, "locked")
    # Gleichbleibender Realm: Browser verwenden die Anmeldung auch beim nächsten Draft weiter.
    response["WWW-Authenticate"] = f'Basic realm="StaticHub {domain.draft_label}"'
    return response


@require_safe
def serve(request: HttpRequest, path: str = "") -> HttpResponseBase:
    target = _target_for_host(request)
    domain, revision = target.domain, target.revision
    blocked = _gate(request, target)
    if blocked is not None:
        return blocked
    if revision is None:  # pragma: no cover - durch _gate ausgeschlossen
        raise Http404
    root = storage.revision_path(domain.uuid, revision.uuid)
    response: HttpResponseBase
    try:
        response = serve_revision_file(root, path)
    except Http404:
        response = HttpResponse(
            "Nicht gefunden", status=404, content_type="text/plain; charset=utf-8"
        )
    return _harden(response)


# Schutz: Basic Auth und Herkunftsprüfung im Dispatcher.
@csrf_exempt  # NOSONAR
@require_http_methods(["GET", "POST"])
def api(request: HttpRequest, rest: str) -> HttpResponse:
    """Funktionsaufrufe in der Vorschau: Konfiguration der gezeigten Revision.

    Auch für den Live-Stand gilt die Umgebung „Vorschau“, es gibt nie Produktionsaktionen.
    """
    from apps.functions import dispatch  # noqa: PLC0415
    from apps.functions.models import Environment  # noqa: PLC0415

    target = _target_for_host(request)
    domain, revision = target.domain, target.revision
    blocked = _gate(request, target)
    if blocked is not None:
        return blocked
    if revision is None:  # pragma: no cover - durch _gate ausgeschlossen
        raise Http404
    call = dispatch.Call(
        request=request,
        domain=domain,
        snapshot=revision.config_snapshot,
        revision_uuid=revision.uuid,
        environment=Environment.PREVIEW,
        path="/" + rest,
        allowed_hosts={request.get_host().split(":")[0].lower()},
        identity="preview",
    )
    return _harden(dispatch.handle(call))


def preview_scheme() -> str:
    return settings.PREVIEW_SCHEME
