"""Leitet Anfragen an Draft-Subdomains auf die Vorschau-URLs um."""

from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse


class HostRoutingMiddleware:
    """Draft-Hosts nutzen eine eigene URL-Konfiguration ohne Portal und Admin."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        host = request.get_host().split(":")[0].lower()
        if host.endswith("." + settings.PREVIEW_BASE_DOMAIN.lower()):
            request.urlconf = "apps.previews.urls"
        return self.get_response(request)
