"""Gemeinsame Hostauflösung für Django und den Container-Healthcheck."""

from collections.abc import Mapping

from django.core.exceptions import ImproperlyConfigured

from apps.domains.hostnames import normalize_hostname


def platform_hosts(values: Mapping[str, str]) -> tuple[str, str, str]:
    base = normalize_hostname(values.get("STATICHUB_BASE_DOMAIN") or "example.net")
    admin = normalize_hostname(values.get("STATICHUB_ADMIN_HOST") or f"admin.{base}")
    api = normalize_hostname(values.get("STATICHUB_API_HOST") or f"api.{base}")
    preview = normalize_hostname(values.get("STATICHUB_PREVIEW_DOMAIN") or f"preview.{base}")
    if admin == api or any(
        host == preview or host.endswith("." + preview) for host in (admin, api)
    ):
        raise ImproperlyConfigured("Portal, API und Vorschau benötigen getrennte Hostnamen.")
    return admin, api, preview


def upstream_host(upstream: str) -> str:
    """Hostteil von `STATICHUB_UPSTREAM` (`django:8000` -> `django`, `[::1]:8000` -> `[::1]`).

    Caddy ruft den TLS-Freigabe-Endpunkt direkt über diese Adresse auf und sendet
    sie als Host-Header. Ohne Eintrag in `ALLOWED_HOSTS` lehnt Django ab und
    Caddy bestellt kein Zertifikat.
    """
    host = upstream.strip()
    if host.startswith("["):
        return host.split("]", 1)[0] + "]"
    return host.split(":", 1)[0]
