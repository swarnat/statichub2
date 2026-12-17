"""Auslieferung der Draft-Vorschau auf der festen Draft-Domain."""

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_safe

from apps.domains.hosts import HostKind, classify_host
from apps.domains.models import Domain
from apps.releases import storage
from apps.releases.serve import serve_revision_file

from .services import lookup_link

COOKIE = "statichub_preview"
_NOTICES = {
    "no_draft": (200, "Kein Draft vorhanden", "Aktuell gibt es keinen Draft für diese Adresse."),
    "locked": (
        401,
        "Freigabelink erforderlich",
        "Diese Vorschau ist nur mit einem gültigen Freigabelink erreichbar.",
    ),
    "revoked": (410, "Link widerrufen", "Dieser Freigabelink wurde widerrufen."),
    "expired": (410, "Link abgelaufen", "Dieser Freigabelink ist abgelaufen."),
    "superseded": (
        410,
        "Link nicht mehr gültig",
        "Es gibt inzwischen einen neueren Stand. Bitte einen neuen Link anfordern.",
    ),
    "unknown": (404, "Link unbekannt", "Dieser Freigabelink ist unbekannt."),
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


def _domain_for_host(request: HttpRequest) -> Domain:
    match = classify_host(request.get_host())
    if match is None or match.kind != HostKind.DRAFT or match.domain is None:
        raise Http404
    return match.domain


@require_safe
def enter(request: HttpRequest, token: str) -> HttpResponse:
    """Löst einen Freigabelink ein und setzt ein Cookie, das nur für diese Draft-Domain gilt."""
    domain = _domain_for_host(request)
    link = lookup_link(domain, token)
    if link is None:
        return _notice(request, "unknown")
    status = link.status()
    if status != "ok":
        return _notice(request, status)
    response = redirect("/")
    max_age = max(1, int((link.expires_at - timezone.now()).total_seconds()))
    response.set_cookie(
        COOKIE,
        token,
        max_age=max_age,
        httponly=True,
        secure=request.is_secure(),
        samesite="Lax",
        path="/",
    )
    return _harden(response)


def _gate(request: HttpRequest, domain: Domain) -> HttpResponse | None:
    """Prüft Draft und Freigabelink. Liefert eine Hinweisseite, wenn der Zugriff nicht passt."""
    if domain.draft_revision is None:
        return _notice(request, "no_draft")
    token = request.COOKIES.get(COOKIE, "")
    link = lookup_link(domain, token) if token else None
    if link is None:
        return _notice(request, "locked")
    status = link.status()
    if status != "ok":
        return _notice(request, status)
    return None


@require_safe
def serve(request: HttpRequest, path: str = "") -> HttpResponseBase:
    domain = _domain_for_host(request)
    blocked = _gate(request, domain)
    if blocked is not None:
        return blocked
    draft = domain.draft_revision
    if draft is None:  # pragma: no cover - durch _gate ausgeschlossen
        raise Http404
    root = storage.revision_path(domain.uuid, draft.uuid)
    response: HttpResponseBase
    try:
        response = serve_revision_file(root, path)
    except Http404:
        response = HttpResponse(
            "Nicht gefunden", status=404, content_type="text/plain; charset=utf-8"
        )
    return _harden(response)


# Schutz: Freigabelink-Cookie (SameSite=Lax) und Herkunftsprüfung im Dispatcher.
@csrf_exempt  # NOSONAR
@require_http_methods(["GET", "POST"])
def api(request: HttpRequest, rest: str) -> HttpResponse:
    """Funktionsaufrufe in der Vorschau: Konfiguration des Drafts, nie Produktionsaktionen."""
    from apps.functions import dispatch  # noqa: PLC0415
    from apps.functions.models import Environment  # noqa: PLC0415

    domain = _domain_for_host(request)
    blocked = _gate(request, domain)
    if blocked is not None:
        return blocked
    draft = domain.draft_revision
    if draft is None:  # pragma: no cover - durch _gate ausgeschlossen
        raise Http404
    call = dispatch.Call(
        request=request,
        domain=domain,
        snapshot=draft.config_snapshot,
        revision_uuid=draft.uuid,
        environment=Environment.PREVIEW,
        path="/" + rest,
        allowed_hosts={request.get_host().split(":")[0].lower()},
        identity="preview",
    )
    return _harden(dispatch.handle(call))


def preview_scheme() -> str:
    return settings.PREVIEW_SCHEME
