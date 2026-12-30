"""Portal-Aktionen für Funktionen, Secrets und Zustellprofile (Recht „Funktionen“)."""

import uuid
from typing import cast

from django.contrib import messages
from django.contrib.auth.models import User
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from apps.domains.models import Domain
from apps.functions import routes, services
from apps.functions.errors import FunctionError
from apps.functions.models import DeliveryProfile, FunctionAudit, FunctionEndpoint, Secret
from apps.functions.registry import get_type
from apps.functions.secrets import delete_secret, set_secret, set_secret_enabled
from apps.releases.configuration import apply_configuration
from apps.releases.errors import ReleaseError

from .feedback import log_action, report
from .function_forms import EndpointForm, ProviderForm
from .views import _domain_for, _done, _render_tab, portal_view


def _problem(exc: FunctionError) -> str:
    details = getattr(exc, "errors", None) or {}
    suffix = " (" + "; ".join(f"{k}: {v}" for k, v in details.items()) + ")" if details else ""
    return f"{exc}{suffix}"


@portal_view
@require_POST
def endpoint_save(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    user = cast(User, request.user)
    services.require_functions(user, domain)
    pk = request.POST.get("endpoint")
    if pk and not pk.isdecimal():
        raise Http404
    endpoint = get_object_or_404(domain.endpoints, pk=pk) if pk else None
    kind = get_type(endpoint.function if endpoint else request.POST.get("function", ""))
    if not kind:
        raise Http404
    form = EndpointForm(domain, kind, endpoint, request.POST)
    if form.is_valid():
        values = form.cleaned_data
        try:
            saved = services.save_endpoint(
                user,
                domain,
                method=endpoint.method if endpoint else kind.methods[0],
                path=endpoint.path if endpoint else f"/api/{uuid.uuid4()}",
                function=kind.id,
                config=form.configuration(),
                access=values["access"],
                rate_limit_per_minute=values["rate_limit"],
                max_body_bytes=values["max_body"],
                enabled=values["enabled"],
            )
        except FunctionError as exc:
            log_action(request, exc)
            form.add_error(None, _problem(exc))
        else:
            messages.success(
                request,
                f"{saved.method} {saved.path} gespeichert. Er wirkt mit der nächsten Revision.",
            )
            return _done(request, domain, "functions")
    return _render_tab(request, domain, "functions", wizard=form)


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
    services.require_functions(cast(User, request.user), domain)
    pk = request.POST.get("provider")
    if pk and not pk.isdecimal():
        raise Http404
    provider = get_object_or_404(domain.smtp_providers, pk=pk, enabled=True) if pk else None
    raw = request.POST.get("recipients", "").replace(",", "\n").splitlines()
    try:
        services.save_profile(
            request.user,  # type: ignore[arg-type]
            domain,
            name=request.POST.get("name", "").strip(),
            provider=provider,
            sender=request.POST.get("sender", "").strip(),
            recipients=[r.strip() for r in raw if r.strip()],
            enabled=request.POST.get("enabled") == "on",
        )
    except FunctionError as exc:
        report(request, exc, _problem(exc))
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
        report(request, exc, _problem(exc))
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
        report(request, exc, _problem(exc))
    else:
        messages.success(
            request,
            f"{result['endpoints']} Endpunkt(e) und {result['profiles']} Profil(e) importiert.",
        )
    return _done(request, domain, "functions")


@portal_view
@require_POST
@sensitive_post_parameters()
def provider_save(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    user = cast(User, request.user)
    services.require_functions(user, domain)
    form = ProviderForm(request.POST)
    if form.is_valid():
        values = form.cleaned_data.copy()
        try:
            services.save_provider(user, domain, values.pop("name"), values)
        except FunctionError as exc:
            log_action(request, exc)
            form.add_error(None, _problem(exc))
        else:
            messages.success(request, "SMTP-Provider gespeichert und aktiviert.")
            return _done(request, domain, "functions")
    return _render_tab(request, domain, "functions", provider_form=form)


@portal_view
@require_POST
def provider_toggle(request: HttpRequest, domain_uuid: uuid.UUID, pk: int) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    user = cast(User, request.user)
    services.require_functions(user, domain)
    provider = get_object_or_404(domain.smtp_providers, pk=pk)
    provider.enabled = not provider.enabled
    provider.save(update_fields=["enabled"])
    FunctionAudit.objects.create(
        domain=domain,
        user=user,
        action="smtp_enabled" if provider.enabled else "smtp_disabled",
        target=provider.name,
    )
    messages.success(
        request, "SMTP-Provider aktiviert." if provider.enabled else "SMTP-Provider deaktiviert."
    )
    return _done(request, domain, "functions")


@portal_view
@require_POST
def configuration_apply(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    try:
        revision = apply_configuration(
            cast(User, request.user), domain, request.POST.get("stamp", "")
        )
    except ReleaseError as exc:
        report(request, exc)
    except OSError as exc:
        report(
            request, exc, "Fehler beim Zugriff auf den Release-Speicher. Bitte den Stand prüfen."
        )
    else:
        if revision.domain.mode == Domain.Mode.DIRECT:
            messages.success(
                request, f"Konfiguration übernommen. Revision {revision.number} ist live."
            )
        else:
            messages.success(
                request,
                f"Konfiguration übernommen. Entwurf {revision.number} steht zur Prüfung bereit.",
            )
    return _done(request, domain, "functions")
