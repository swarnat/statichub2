"""Asynchroner Upload von Vorlagen, Bildern und Dokumenten im KI-Editor."""

import uuid

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from apps.domains.models import Domain
from apps.domains.permissions import DomainPermission, has_domain_permission
from apps.editor.media import update_media
from apps.editor.models import (
    EditDraft,
    EditRun,
    ImageRequest,
    RepositoryCheck,
    SourceRepository,
)

from .views import _domain_for, is_htmx, media_context, portal_view

PANELS = {
    "media": ("portal/_editor_media.html", "portal/_editor_media_item.html"),
    "references": ("portal/_editor_references.html", "portal/_editor_reference_item.html"),
}


def _editable(request: HttpRequest, domain_uuid: uuid.UUID, kind: str) -> Domain:
    domain = _domain_for(request, domain_uuid)
    if not has_domain_permission(request.user, domain, DomainPermission.EDIT_SOURCE):
        raise PermissionDenied
    if kind not in PANELS:
        raise Http404
    return domain


@transaction.atomic
def _store(request: HttpRequest, domain: Domain) -> str:
    """Dateien am Entwurf ablegen und dessen neue Version liefern."""
    repo = get_object_or_404(
        SourceRepository.objects.select_for_update(), domain=domain, enabled=True
    )
    probe = RepositoryCheck.objects.filter(repository=repo).exclude(commit="").first()
    if not probe:
        raise ValidationError("Die Seitenliste fehlt. Bitte die Git-Leseprüfung wiederholen.")
    draft, created = EditDraft.objects.get_or_create(
        domain=domain, author_id=request.user.pk, defaults={"commit": probe.commit}
    )
    if EditRun.objects.filter(draft=draft).exists():
        raise ValidationError("Bitte zuerst die laufende Bearbeitung beenden.")
    if request.POST.get("version", "") != ("" if created else draft.updated.isoformat()):
        raise ValidationError("Der Entwurf wurde in einem anderen Fenster geändert. Neu laden.")
    if ImageRequest.objects.filter(draft=draft, finished=None).exists():
        # Eine neue Version würde das bereits bezahlte Bild verwerfen.
        raise ValidationError("Bitte die laufende Bildanfrage abwarten.")
    update_media(request, draft, probe)
    draft.save(update_fields=["updated"])
    return draft.updated.isoformat()


@portal_view
@require_POST
def upload(request: HttpRequest, domain_uuid: uuid.UUID, kind: str) -> HttpResponse:
    domain = _editable(request, domain_uuid, kind)
    version, error = "", ""
    try:
        version = _store(request, domain)
    except ValidationError as exc:
        error = exc.messages[0]
    if not is_htmx(request):
        if error:
            messages.error(request, error)
        return redirect("portal:editor", domain_uuid=domain.uuid)
    repo = get_object_or_404(SourceRepository, domain=domain, enabled=True)
    draft = EditDraft.objects.filter(domain=domain, author_id=request.user.pk).first()
    probe = RepositoryCheck.objects.filter(repository=repo).first()
    context = {
        **media_context(request, repo, probe, draft),
        "domain": domain,
        "draft": draft,
        "panel": PANELS[kind][0],
        "upload_error": error,
        "async_upload": True,
        # Nach einem Fehler leer, damit ein Konflikt mit einem zweiten Fenster bestehen bleibt.
        "version": version,
    }
    response = render(request, "portal/_editor_upload.html", context)
    response["Cache-Control"] = "no-store"
    return response


@portal_view
@require_GET
def upload_status(
    request: HttpRequest, domain_uuid: uuid.UUID, kind: str, item_id: int
) -> HttpResponse:
    domain = _editable(request, domain_uuid, kind)
    draft = get_object_or_404(
        EditDraft, domain=domain, author_id=request.user.pk, domain__sourcerepository__enabled=True
    )
    items = draft.media if kind == "media" else draft.references
    item = get_object_or_404(items.defer("payload"), pk=item_id)
    number = items.filter(pk__lte=item.pk).count()
    context = {"domain": domain, "item": item, "number": number, "async_upload": True}
    response = render(request, PANELS[kind][1], context)
    response["Cache-Control"] = "no-store"
    return response
