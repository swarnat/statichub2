"""Optionaler Import einer `routes.yaml`.

Der Import ist eine Aktion eines berechtigten Menschen im Portal. Eine `routes.yaml`
im Deploy-Archiv wird nie ausgewertet: Die CI-Identität kann keine Funktionen ändern.
Der Import ist alles oder nichts. Secrets lassen sich nicht importieren.
"""

from typing import Any

import yaml
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import transaction

from apps.domains.models import Domain
from apps.domains.permissions import DomainPermission, has_domain_permission

from .models import FunctionEndpoint
from .services import (
    ConfigurationError,
    save_endpoint,
    save_profile,
    validate_endpoint,
)

_MAX_BYTES = 64 * 1024
_TOP = {"version", "profiles", "endpoints"}
_PROFILE_KEYS = {"sender", "recipients", "enabled"}
_ENDPOINT_KEYS = {
    "path",
    "method",
    "function",
    "config",
    "access",
    "rate_limit_per_minute",
    "max_body_bytes",
    "enabled",
}


def parse(text: str) -> dict[str, Any]:
    if len(text.encode()) > _MAX_BYTES:
        raise ConfigurationError("Die routes.yaml ist zu groß (höchstens 64 KiB).")
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigurationError("Die routes.yaml ist kein gültiges YAML.") from exc
    if not isinstance(data, dict):
        raise ConfigurationError("Die routes.yaml muss ein Objekt sein.")
    unknown = set(data) - _TOP
    if unknown:
        raise ConfigurationError(f"Unbekannte Schlüssel: {', '.join(sorted(map(str, unknown)))}.")
    if data.get("version", 1) != 1:
        raise ConfigurationError("Unterstützt wird nur version: 1.")
    return data


def _check_keys(item: object, allowed: set[str], label: str) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ConfigurationError(f"{label}: Muss ein Objekt sein.")
    unknown = set(item) - allowed
    if unknown:
        raise ConfigurationError(
            f"{label}: Unbekannte Schlüssel {', '.join(sorted(map(str, unknown)))}."
        )
    return item


def import_routes(user: User, domain: Domain, text: str) -> dict[str, int]:
    """Validiert alles zuerst und übernimmt es dann in einer Transaktion."""
    if not has_domain_permission(user, domain, DomainPermission.FUNCTIONS):
        raise PermissionDenied
    data = parse(text)
    profiles = data.get("profiles") or {}
    endpoints = data.get("endpoints") or []
    if not isinstance(profiles, dict) or not isinstance(endpoints, list):
        raise ConfigurationError("profiles ist ein Objekt, endpoints eine Liste.")
    prepared_profiles = [
        (str(name), _check_keys(item, _PROFILE_KEYS, f"Profil {name}"))
        for name, item in profiles.items()
    ]
    prepared_endpoints = []
    for index, raw in enumerate(endpoints, start=1):
        item = _check_keys(raw, _ENDPOINT_KEYS, f"Endpunkt {index}")
        validate_endpoint(
            str(item.get("method", "")),
            str(item.get("path", "")),
            str(item.get("function", "")),
            item.get("config") or {},
        )
        prepared_endpoints.append(item)
    with transaction.atomic():
        for name, item in prepared_profiles:
            save_profile(
                user,
                domain,
                name=name,
                sender=str(item.get("sender", "")),
                preserve_provider=True,
                recipients=list(item.get("recipients") or []),
                enabled=bool(item.get("enabled", True)),
            )
        for item in prepared_endpoints:
            save_endpoint(
                user,
                domain,
                method=item["method"],
                path=item["path"],
                function=item["function"],
                config=item.get("config") or {},
                access=item.get("access", FunctionEndpoint.Access.SAME_ORIGIN),
                rate_limit_per_minute=int(item.get("rate_limit_per_minute", 10)),
                max_body_bytes=int(item.get("max_body_bytes", 65536)),
                enabled=bool(item.get("enabled", True)),
            )
    return {"profiles": len(prepared_profiles), "endpoints": len(prepared_endpoints)}
