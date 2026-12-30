"""Kontingent und Übernahme generierter Bilder außerhalb des HTTP-Requests."""

# Nur Fehlerklasse des begrenzten Medienprüfers.
import logging
from datetime import timedelta
from subprocess import SubprocessError  # nosec B404
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from django.utils.text import slugify

from apps.domains.permissions import DomainPermission, has_domain_permission
from config.errorlog import log_failure

from .image_api import ImageError, UncertainImageError, request_image
from .media import inspect_payload, make_upload
from .models import (
    EditDraft,
    EditMedia,
    ImageGenerationProfile,
    ImageRequest,
    ImageUsage,
    RepositoryCheck,
    SourceRepository,
)

logger = logging.getLogger(__name__)

MAX_PROMPT = 8000


def remaining(repo: SourceRepository, draft: EditDraft | None) -> int:
    if not repo.enabled or not repo.image_profile_id:
        return 0
    start = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month = ImageUsage.objects.filter(domain_id=repo.domain_id, created__gte=start).count()
    used = ImageUsage.objects.filter(draft=draft).count() if draft else 0
    return max(0, min(repo.images_per_job - used, repo.images_per_month - month))


def _locked(draft: EditDraft) -> tuple[SourceRepository, EditDraft]:
    repo = (
        SourceRepository.objects.select_for_update()
        .filter(domain_id=draft.domain_id, enabled=True)
        .first()
    )
    current = (
        EditDraft.objects.select_for_update()
        .filter(
            pk=draft.pk,
            domain_id=draft.domain_id,
            author_id=draft.author_id,
            updated=draft.updated,
            allow_images=True,
        )
        .first()
    )
    if not repo or not repo.image_profile or not current:
        raise ImageError("Entwurf geändert oder Bildgenerierung deaktiviert.")
    if not has_domain_permission(current.author, current.domain, DomainPermission.EDIT_SOURCE):
        raise ImageError("Bearbeitungsrecht fehlt.")
    return repo, current


@transaction.atomic
def _reserve(draft: EditDraft, call_id: UUID) -> tuple[ImageUsage, ImageGenerationProfile]:
    repo, current = _locked(draft)
    if ImageUsage.objects.filter(call_id=call_id).exists():
        raise ImageError("Diese Bildanfrage wurde bereits erfasst.")
    if not remaining(repo, current) or not repo.image_profile:
        raise ImageError("Bildkontingent ausgeschöpft.")
    if not RepositoryCheck.objects.filter(repository=repo, commit=current.commit).exists():
        raise ImageError("Git-Stand vor der Bildanfrage erneut prüfen.")
    if current.media.count() >= settings.EDITOR_MEDIA_COUNT:
        raise ImageError("Medienlimit erreicht.")
    pending = ImageRequest.objects.filter(draft=current, call_id=call_id).first()
    if pending and (pending.profile_id, pending.endpoint, pending.model) != (
        repo.image_profile.pk,
        repo.image_profile.endpoint,
        repo.image_profile.model,
    ):
        raise ImageError("Das Bildprofil wurde geändert. Anfrage verworfen.")
    usage = ImageUsage.objects.create(
        call_id=call_id,
        domain_id=current.domain_id,
        draft=current,
        author_id=current.author_id,
        model=repo.image_profile.model,
    )
    return usage, repo.image_profile


@transaction.atomic
def _attach(draft: EditDraft, usage: ImageUsage, item: EditMedia) -> None:
    repo, current = _locked(draft)
    probe = RepositoryCheck.objects.filter(repository=repo, commit=current.commit).first()
    if not probe or item.path in probe.media_paths or current.media.filter(path=item.path).exists():
        raise ImageError("Git-Stand oder Medienpfad hat sich geändert.")
    total = current.media.aggregate(total=Sum("size"))["total"] or 0
    total += current.references.aggregate(total=Sum("size"))["total"] or 0
    if (
        current.media.count() >= settings.EDITOR_MEDIA_COUNT
        or total + item.size > settings.EDITOR_MEDIA_TOTAL_BYTES
    ):
        raise ImageError("Medienlimit erreicht.")
    item.draft = current
    item.generated = True
    item.finished = timezone.now()
    item.save()
    usage.media = item
    usage.status = "done"
    usage.save(update_fields=["media", "status"])


def generate_image(draft: EditDraft, call_id: UUID, *, prompt: str, filename: str) -> EditMedia:
    """Der Worker liefert die persistierte Aufruf-ID und den englischen Bildprompt."""
    if not prompt.strip() or len(prompt) > MAX_PROMPT:
        raise ImageError("Bildprompt fehlt oder ist zu lang.")
    usage, profile = _reserve(draft, call_id)
    try:
        data = request_image(profile, prompt)
        name = (slugify(filename)[:80] or "image") + "." + profile.output_format
        item = make_upload(SimpleUploadedFile(name, data))
        item.width, item.height = inspect_payload(data, item.mime)
        _attach(draft, usage, item)
    except UncertainImageError:
        ImageUsage.objects.filter(pk=usage.pk).update(status="unknown")
        raise
    except ImageError:
        ImageUsage.objects.filter(pk=usage.pk).update(status="failed")
        raise
    except (ValidationError, ValueError, OSError, SubprocessError):
        ImageUsage.objects.filter(pk=usage.pk).update(status="failed")
        raise ImageError("Generiertes Bild ist ungültig.") from None
    return item


def enqueue_image(repo: SourceRepository, draft: EditDraft, prompt: str) -> None:
    """Der Aufrufer hält die Repository-Sperre und speichert gerade den Entwurf."""
    if not draft.allow_images or not repo.image_profile or not remaining(repo, draft):
        raise ValidationError("Bildgenerierung aktivieren und Kontingent prüfen.")
    if not prompt.strip() or len(prompt) > MAX_PROMPT:
        raise ValidationError(
            "Bitte einen englischen Bildprompt mit bis zu 8.000 Zeichen eingeben."
        )
    if ImageRequest.objects.filter(draft=draft, finished=None).exists():
        raise ValidationError("Für diesen Entwurf läuft bereits eine Bildanfrage.")
    ImageRequest.objects.filter(draft=draft).delete()
    ImageRequest.objects.create(
        draft=draft,
        version=draft.updated,
        profile_id=repo.image_profile.pk,
        endpoint=repo.image_profile.endpoint,
        model=repo.image_profile.model,
        prompt=prompt.strip(),
    )


@transaction.atomic
def _claim_image() -> ImageRequest | None:
    now = timezone.now()
    job = (
        ImageRequest.objects.select_for_update(skip_locked=True, of=("self",))
        .select_related("draft")
        .filter(finished=None)
        .filter(Q(started=None) | Q(started__lt=now - timedelta(minutes=15)))
        .order_by("pk")
        .first()
    )
    if job:
        job.started = now
        job.save(update_fields=["started"])
    return job


def run_next_image() -> bool:
    job = _claim_image()
    if not job:
        return False
    if job.version != job.draft.updated:
        error = "Der Entwurf hat sich geändert. Bildanfrage verworfen."
    else:
        error = ""
        try:
            generate_image(job.draft, job.call_id, prompt=job.prompt, filename="image")
        except ImageError as exc:
            log_failure(logger, exc, "Bildanfrage %s", job.pk)
            error = str(exc)
    ImageRequest.objects.filter(pk=job.pk, started=job.started).update(
        finished=timezone.now(), prompt="", error=error
    )
    return True
