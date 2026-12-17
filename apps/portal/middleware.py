"""Sicherheitsheader für das Portal."""

from collections.abc import Callable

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
