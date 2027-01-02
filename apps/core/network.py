"""Besucheradressen für Begrenzungen. Ohne Datenbank, auch für den Formulardienst der Knoten."""

import ipaddress

from django.http import HttpRequest

# Anbieter vergeben je Anschluss mindestens ein solches Netz.
_IPV6_PREFIX = 64


def visitor(value: str) -> tuple[str, bool]:
    """Adresse oder IPv6-Netz eines Besuchers und ob sie öffentlich ist."""
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError:
        return "", False
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is None:
            network = ipaddress.ip_network((address.packed, _IPV6_PREFIX), strict=False)
            return str(network), address.is_global
        address = address.ipv4_mapped
    return str(address), address.is_global


def request_visitor(request: HttpRequest) -> tuple[str, bool]:
    # Caddy ersetzt den Header. Der letzte Eintrag stammt immer vom eigenen Proxy.
    forwarded = request.headers.get("X-Forwarded-For", "").rsplit(",", 1)[-1]
    return visitor(forwarded.strip() or request.META.get("REMOTE_ADDR", ""))
