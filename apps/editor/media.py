"""Private Entwurfsmedien, Inhaltsprüfung im Hintergrund und Export für den Harness."""

from __future__ import annotations

import hashlib
import json

# Fester Prüfprozess ohne Shell.
import subprocess  # nosec B404
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.db.models import Q
from django.http import HttpRequest
from django.utils import timezone
from django.utils.text import slugify

from .models import EditDraft, EditMedia, RepositoryCheck

MIMES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}
MAX_DESCRIPTION = 300


def make_upload(file: UploadedFile[bytes]) -> EditMedia:
    original = file.name or ""
    suffix = Path(original).suffix.lower()
    if suffix not in MIMES or not original.isprintable():
        raise ValidationError("Erlaubt sind JPEG, PNG, GIF, WebP und PDF.")
    if not file.size or file.size > settings.EDITOR_MEDIA_FILE_BYTES:
        raise ValidationError("Eine Datei ist leer oder überschreitet das Dateilimit.")
    payload = file.read(settings.EDITOR_MEDIA_FILE_BYTES + 1)
    if len(payload) != file.size:
        raise ValidationError("Unvollständige Datei.")
    stem = slugify(Path(original).stem)[:80] or "datei"
    digest = hashlib.sha256(payload).hexdigest()[:16]
    return EditMedia(
        original_name=original,
        path=f"/media/{stem}-{digest}{suffix}",
        size=len(payload),
        payload=payload,
        mime=MIMES[suffix],
    )


def _describe(request: HttpRequest, item: EditMedia) -> None:
    description = request.POST.get(f"description_{item.pk}", item.description).strip()
    if len(description) > MAX_DESCRIPTION:
        raise ValidationError("Die Medienbeschreibung ist zu lang.")
    if description != item.description:
        item.description = description
        item.save(update_fields=["description"])


def update_media(request: HttpRequest, draft: EditDraft, probe: RepositoryCheck) -> None:
    """Aufruf in derselben Transaktion wie das Speichern des Entwurfs."""
    existing = list(draft.media.defer("payload"))
    remove = set(request.POST.getlist("remove_media"))
    kept = [item for item in existing if str(item.pk) not in remove]
    uploads = request.FILES.getlist("media")
    if len(kept) + len(uploads) > settings.EDITOR_MEDIA_COUNT:
        raise ValidationError("Zu viele Dateien für einen Entwurf.")
    size = sum(item.size for item in kept) + sum(file.size or 0 for file in uploads)
    if size > settings.EDITOR_MEDIA_TOTAL_BYTES:
        raise ValidationError("Die Medien überschreiten das Gesamtlimit.")
    paths = set(probe.media_paths)
    for item in kept:
        if item.path in paths:
            raise ValidationError(
                "Dieser Medienpfad ist inzwischen im Repository belegt. Bitte die Datei entfernen."
            )
        _describe(request, item)
        paths.add(item.path)
    for item in existing:
        if str(item.pk) in remove:
            item.delete()
    for file in uploads:
        media = make_upload(file)
        if media.path in paths:
            raise ValidationError("Eine Datei mit diesem Medienpfad ist bereits vorhanden.")
        paths.add(media.path)
        media.draft = draft
        media.save()


def list_media(draft: EditDraft) -> list[dict[str, Any]]:
    """Nur relative URLs und Metadaten, keine Binärdaten oder privaten Download-Links."""
    result = []
    for item in draft.media.defer("payload").order_by("pk"):
        if not item.ready:
            raise ValidationError("Bitte Medienprüfung abwarten oder abgelehnte Dateien entfernen.")
        result.append(
            {
                "url": item.path,
                "original_name": item.original_name,
                "description": item.description,
                "type": item.mime,
                "width": item.width,
                "height": item.height,
                "source": "generated" if item.generated else "upload",
            }
        )
    return result


@transaction.atomic
def _claim() -> EditMedia | None:
    now = timezone.now()
    item = (
        EditMedia.objects.select_for_update(skip_locked=True)
        .defer("payload")
        .filter(finished=None)
        .filter(Q(started=None) | Q(started__lt=now - timedelta(minutes=2)))
        .order_by("pk")
        .first()
    )
    if item:
        item.started = now
        item.save(update_fields=["started"])
    return item


def inspect_payload(payload: bytes, mime: str) -> tuple[int | None, int | None]:
    # Festes Programm und feste Argumente. Upload ausschließlich über stdin.
    result = subprocess.run(  # nosec B603  # noqa: S603 - keine Eingaben als Befehle
        [sys.executable, "-I", str(Path(__file__).with_name("inspect_media.py")), mime],
        input=bytes(payload),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=15,
        check=True,
        env={},
    )
    width, height = json.loads(result.stdout)
    return width, height


def check_next_media() -> bool:
    item = _claim()
    if not item:
        return False
    current = EditMedia.objects.filter(pk=item.pk, started=item.started, finished=None)
    payload = current.values_list("payload", flat=True).first()
    if payload is None:
        return True
    try:
        width, height = inspect_payload(bytes(payload), item.mime)
    except (OSError, subprocess.SubprocessError, ValueError):
        current.update(
            finished=timezone.now(),
            payload=b"",
            error="Prüfung fehlgeschlagen. Bitte Datei entfernen und Format oder Größe prüfen.",
        )
    else:
        current.update(finished=timezone.now(), width=width, height=height)
    return True
