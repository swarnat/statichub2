"""Domainbezogene Freigabe und Steuerung der Datenquellen."""

import uuid
from typing import cast

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from apps.domains.models import Domain
from apps.domains.permissions import DomainPermission, has_domain_permission
from apps.functions.models import FunctionAudit
from apps.releases.models import DataSchedule, DataSource

from .views import _domain_for, _tab, is_htmx, portal_view

MAX_ID_DIGITS = 18


def control(source: DataSource, action: str) -> None:
    if action == "approve":
        source.approved = True
    elif action == "pause":
        source.paused = True
    elif action == "resume":
        source.paused = False
        source.next_run = timezone.now()
    elif action == "refresh" and source.active and not source.paused:
        source.next_run = timezone.now()
    else:
        raise Http404
    source.save(update_fields=["approved", "paused", "next_run"])


@transaction.atomic
def update(request: HttpRequest, domain: Domain) -> None:
    locked = Domain.objects.select_for_update().get(pk=domain.pk)
    schedule, _ = DataSchedule.objects.get_or_create(domain=locked)
    action = request.POST.get("action", "")
    target = domain.hostname
    if action == "automatic":
        if not has_domain_permission(request.user, domain, DomainPermission.REVIEW):
            raise PermissionDenied
        schedule.automatic = request.POST.get("enabled") == "on"
        target = str(schedule.automatic)
    elif action == "restart":
        schedule.paused = False
        locked.data_sources.filter(active=True, paused=False).update(next_run=timezone.now())
    else:
        pk = request.POST.get("source", "")
        if not pk.isdecimal() or len(pk) > MAX_ID_DIGITS:
            raise Http404
        source = get_object_or_404(locked.data_sources, pk=int(pk))
        control(source, action)
        target = f"{source.name}/{source.digest}"
    schedule.generation = uuid.uuid4()
    schedule.lease_until = None
    schedule.save()
    FunctionAudit.objects.create(
        domain=locked, user=cast(User, request.user), action="data_" + action, target=target
    )


@portal_view
@require_http_methods(["GET", "POST"])
def sources(request: HttpRequest, domain_uuid: uuid.UUID) -> HttpResponse:
    domain = _domain_for(request, domain_uuid)
    if not has_domain_permission(request.user, domain, DomainPermission.FUNCTIONS):
        raise PermissionDenied
    if request.method == "POST":
        update(request, domain)
        messages.success(request, "Datenquellen aktualisiert.")
        if not is_htmx(request):
            return redirect("portal:sources", domain_uuid=domain.uuid)
    return _tab(
        request,
        domain,
        "sources",
        "portal/tabs/sources.html",
        {
            "schedule": DataSchedule.objects.filter(domain=domain).first(),
            "sources": domain.data_sources.order_by("-active", "name", "-pk"),
            "hugo_paused": not settings.FEATURES.hugo,
            "no_store": True,
        },
    )
