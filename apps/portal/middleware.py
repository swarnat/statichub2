"""Sicherheitsheader für das Portal."""

from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse
from django.utils.deprecation import MiddlewareMixin

_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "form-action 'self'; frame-ancestors 'none'; base-uri 'self'"
)


class PortalSecurityHeadersMiddleware:
    """Strikte CSP für alle Portal-Seiten. Der Django-Admin braucht Inline-Styles."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        portal_request = getattr(request, "urlconf", None) is None
        if (
            portal_request
            and not request.path.startswith("/admin/")
            and "Content-Security-Policy" not in response
        ):
            response["Content-Security-Policy"] = _CSP
        return response


class EditorUploadLimit:
    """Begrenzt den gesamten Request vor dem Einlesen des Multipart-Formulars durch CSRF."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if (
            request.method == "POST"
            and request.path_info.startswith("/domains/")
            and "/editor/" in request.path_info
        ):
            try:
                length = int(request.META.get("CONTENT_LENGTH") or "0")
            except ValueError:
                return HttpResponse("Ungültige Anfragegröße.", status=400)
            # Ein MiB zusätzlich für Formulardaten und Multipart-Header.
            if length > settings.EDITOR_MEDIA_TOTAL_BYTES + 1024 * 1024:
                return HttpResponse("Die Dateien überschreiten das Uploadlimit.", status=413)
        return self.get_response(request)


class FeatureGate(MiddlewareMixin):
    """Prüft die aufgelöste Route vor CSRF und vor allen optionalen Views."""

    def process_view(
        self,
        request: HttpRequest,
        _view: Callable[..., Any],
        _args: tuple[Any, ...],
        _kwargs: dict[str, Any],
    ) -> None:
        match = request.resolver_match
        if not match:
            return
        name = match.url_name or ""
        features = settings.FEATURES
        if (
            name in {"preview_api", "functions_production", "functions_node"}
            and not features.functions
        ):
            raise Http404
        if match.namespace != "portal":
            return
        if name.startswith("review") and not features.review:
            raise Http404
        if name.startswith("editor") and not features.editor:
            raise Http404
        if name.startswith("node") and not settings.NODES_ENABLED:
            raise Http404
        if name == "stats" and not features.statistics:
            raise Http404
        if (name.startswith("fn_") or name in {"functions", "sources"}) and not features.functions:
            raise Http404
