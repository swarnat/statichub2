"""Interne Endpunkte (nur für Caddy auf demselben Host, zusätzlich mit Token)."""

import hmac

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.views.decorators.http import require_GET

from apps.domains.hosts import classify_host

from .caddy import ask_token


@require_GET
def tls_ask(request: HttpRequest) -> HttpResponse:
    """Antwort für Caddys On-Demand-TLS: 200 nur für registrierte Hosts."""
    expected = settings.INTERNAL_TOKEN
    # Caddys `ask` kennt nur eine URL und keine Header, der Aufruf bleibt auf 127.0.0.1.
    given = request.GET.get("token", "")  # NOSONAR
    # Bis zum ersten Neuladen nach einem Update sendet Caddy noch das allgemeine Token.
    valid = (ask_token(), expected)
    if not expected or not any(hmac.compare_digest(given.encode(), t.encode()) for t in valid):
        return HttpResponse(status=403)
    host = request.GET.get("domain", "")
    return HttpResponse(status=200 if classify_host(host) else 404)
