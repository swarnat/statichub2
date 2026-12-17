"""Portal-Aktionen für Funktionen, Secrets und Zustellprofile (Recht „Funktionen“)."""

import json
import uuid
from typing import Any

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_POST

from apps.functions import routes, services
from apps.functions.errors import FunctionError
from apps.functions.models import DeliveryProfile, FunctionEndpoint, Secret
from apps.functions.secrets import delete_secret, set_secret, set_secret_enabled

from .views import _domain_for, _done, portal_view


def _problem(exc: FunctionError) -> str:
    details = getattr(exc, "errors", None) or {}
    suffix = " (" + "; ".join(f"{k}: {v}" for k, v in details.items()) + ")" if details else ""
    return f"{exc}{suffix}"


def _int(request: HttpRequest, name: str, default: int) -> int:
    value = request.POST.get(name, "")
    return int(value) if value.isdigit() else default


@portal_view
@require_POST
def endpoint_save(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    post = request.POST
    try:
        config: Any = json.loads(post.get("config", "") or "{}")
    except ValueError:
        config = None
    if not isinstance(config, dict):
        messages.error(request, "Die Konfiguration ist kein gültiges JSON-Objekt.")
        return _done(request, domain, "functions")
    try:
        services.save_endpoint(
            request.user,  # type: ignore[arg-type]
            domain,
            method=post.get("method", ""),
            path=post.get("path", "").strip(),
            function=post.get("function", ""),
            config=config,
            access=post.get("access", "same_origin"),
            rate_limit_per_minute=_int(request, "rate_limit", 10),
            max_body_bytes=_int(request, "max_body", 65536),
            enabled=post.get("enabled") == "on",
        )
    except FunctionError as exc:
        messages.error(request, _problem(exc))
    else:
        messages.success(
            request,
            "Endpunkt gespeichert. Er wirkt mit der nächsten Revision (nächster Upload).",
        )
    return _done(request, domain, "functions")


@portal_view
@require_POST
def endpoint_delete(request: HttpRequest, domain_uuid: uuid.UUID, pk: int) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    services.delete_endpoint(
        request.user,  # type: ignore[arg-type]
        get_object_or_404(FunctionEndpoint, pk=pk, domain=domain),
    )
    messages.success(request, "Endpunkt gelöscht. Die Änderung wirkt mit der nächsten Revision.")
    return _done(request, domain, "functions")


@portal_view
@require_POST
def profile_save(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    raw = request.POST.get("recipients", "").replace(",", "\n").splitlines()
    try:
        services.save_profile(
            request.user,  # type: ignore[arg-type]
            domain,
            name=request.POST.get("name", "").strip(),
            sender=request.POST.get("sender", "").strip(),
            recipients=[r.strip() for r in raw if r.strip()],
            enabled=request.POST.get("enabled") == "on",
        )
    except FunctionError as exc:
        messages.error(request, _problem(exc))
    else:
        messages.success(request, "Zustellprofil gespeichert.")
    return _done(request, domain, "functions")


@portal_view
@require_POST
def profile_delete(request: HttpRequest, domain_uuid: uuid.UUID, pk: int) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    services.delete_profile(
        request.user,  # type: ignore[arg-type]
        get_object_or_404(DeliveryProfile, pk=pk, domain=domain),
    )
    messages.success(request, "Zustellprofil gelöscht.")
    return _done(request, domain, "functions")


@portal_view
@require_POST
def secret_set(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    """Der Wert wird nur entgegengenommen und nie wieder angezeigt."""
    domain = _domain_for(request, domain_uuid)
    try:
        set_secret(
            request.user,  # type: ignore[arg-type]
            domain,
            request.POST.get("environment", ""),
            request.POST.get("name", "").strip(),
            request.POST.get("value", ""),
        )
    except FunctionError as exc:
        messages.error(request, _problem(exc))
    else:
        messages.success(request, "Secret gespeichert. Der Wert wird nicht mehr angezeigt.")
    response = _done(request, domain, "functions")
    response["Cache-Control"] = "no-store"
    return response


@portal_view
@require_POST
def secret_toggle(request: HttpRequest, domain_uuid: uuid.UUID, pk: int) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    secret = get_object_or_404(Secret, pk=pk, domain=domain)
    set_secret_enabled(request.user, secret, not secret.enabled)  # type: ignore[arg-type]
    messages.success(request, "Secret aktiviert." if secret.enabled else "Secret deaktiviert.")
    return _done(request, domain, "functions")


@portal_view
@require_POST
def secret_delete(request: HttpRequest, domain_uuid: uuid.UUID, pk: int) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    delete_secret(request.user, get_object_or_404(Secret, pk=pk, domain=domain))  # type: ignore[arg-type]
    messages.success(request, "Secret gelöscht.")
    return _done(request, domain, "functions")


@portal_view
@require_POST
def routes_import(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    try:
        result = routes.import_routes(request.user, domain, request.POST.get("routes", ""))  # type: ignore[arg-type]
    except FunctionError as exc:
        messages.error(request, _problem(exc))
    else:
        messages.success(
            request,
            f"{result['endpoints']} Endpunkt(e) und {result['profiles']} Profil(e) importiert.",
        )
    return _done(request, domain, "functions")
