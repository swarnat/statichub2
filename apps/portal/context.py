"""Angaben für die Seitenleiste, die jede Portalseite braucht."""

from django.conf import settings
from django.http import HttpRequest


def navigation(_request: HttpRequest) -> dict[str, bool]:
    return {"nodes_enabled": settings.NODES_ENABLED}
