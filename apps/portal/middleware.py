"""Sicherheitsheader für das Portal."""

from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse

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
            and request.path_info.endswith("/editor/")
        ):
            try:
                length = int(request.META.get("CONTENT_LENGTH") or "0")
            except ValueError:
                return HttpResponse("Ungültige Anfragegröße.", status=400)
            # Ein MiB zusätzlich für Formulardaten und Multipart-Header.
            if length > settings.EDITOR_MEDIA_TOTAL_BYTES + 1024 * 1024:
                return HttpResponse("Die Dateien überschreiten das Uploadlimit.", status=413)
        return self.get_response(request)
