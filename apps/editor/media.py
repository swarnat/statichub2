"""Private Entwurfsmedien, Inhaltsprüfung im Hintergrund und Export für den Harness."""

from __future__ import annotations

import base64
import hashlib
import json
import logging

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

from config.errorlog import log_failure

from . import folders
from .models import EditDraft, EditMedia, ReferenceImage, RepositoryCheck

logger = logging.getLogger(__name__)

JPEG_MIME = "image/jpeg"
MIMES = {
    ".jpg": JPEG_MIME,
    ".jpeg": JPEG_MIME,
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}
MAX_DESCRIPTION = 300
MAX_REFERENCES = 4


def _read_upload(file: UploadedFile[bytes]) -> tuple[str, str, bytes]:
    original = file.name or ""
    suffix = Path(original).suffix.lower()
    if suffix not in MIMES or not original.isprintable():
        raise ValidationError(f"{original[:80]}: Erlaubt sind JPEG, PNG, GIF, WebP und PDF.")
    if not file.size or file.size > settings.EDITOR_MEDIA_FILE_BYTES:
        raise ValidationError(f"{original[:80]}: Datei ist leer oder überschreitet das Dateilimit.")
    payload = file.read(settings.EDITOR_MEDIA_FILE_BYTES + 1)
    if len(payload) != file.size:
        raise ValidationError("Unvollständige Datei.")
    return original, suffix, payload


def make_upload(file: UploadedFile[bytes], folder: str = folders.DEFAULT) -> EditMedia:
    original, suffix, payload = _read_upload(file)
    stem = slugify(Path(original).stem)[:80] or "datei"
    digest = hashlib.sha256(payload).hexdigest()[:16]
    return EditMedia(
        original_name=original,
        path=f"{folder}/{stem}-{digest}{suffix}",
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


def _folder(request: HttpRequest, probe: RepositoryCheck) -> str:
    """Nur im Repository definierte Zielordner, ohne Auswahl der erste."""
    allowed = [item["path"] for item in probe.folders]
    folder = request.POST.get("folder") or allowed[0]
    if folder not in allowed:
        raise ValidationError("Bitte einen der angebotenen Ordner auswählen.")
    return folder


def update_media(request: HttpRequest, draft: EditDraft, probe: RepositoryCheck) -> None:
    """Aufruf in derselben Transaktion wie das Speichern des Entwurfs."""
    reference_size = update_references(
        request, draft, vision=probe.repository.text_profile.supports_vision
    )
    existing = list(draft.media.defer("payload"))
    remove = set(request.POST.getlist("remove_media"))
    kept = [item for item in existing if str(item.pk) not in remove]
    uploads = request.FILES.getlist("media")
    if len(kept) + len(uploads) > settings.EDITOR_MEDIA_COUNT:
        raise ValidationError("Zu viele Dateien für einen Entwurf.")
    size = sum(item.size for item in kept) + sum(file.size or 0 for file in uploads)
    if size + reference_size > settings.EDITOR_MEDIA_TOTAL_BYTES:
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
    folder = _folder(request, probe) if uploads else ""
    for file in uploads:
        media = make_upload(file, folder)
        if media.path in paths:
            raise ValidationError("Eine Datei mit diesem Medienpfad ist bereits vorhanden.")
        paths.add(media.path)
        media.draft = draft
        media.save()


def update_references(request: HttpRequest, draft: EditDraft, *, vision: bool) -> int:
    remove = set(request.POST.getlist("remove_reference"))
    for item in draft.references.defer("payload"):
        if str(item.pk) in remove:
            item.delete()
    uploads = request.FILES.getlist("references")
    sizes = list(draft.references.values_list("size", flat=True))
    if (uploads or sizes) and not vision:
        raise ValidationError("Das Textprofil unterstützt keine Referenzbilder. Bitte entfernen.")
    if len(uploads) + len(sizes) > MAX_REFERENCES:
        raise ValidationError(f"Höchstens {MAX_REFERENCES} Referenzbilder pro Auftrag.")
    for file in uploads:
        if Path(file.name or "").suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
            raise ValidationError("Für Referenzbilder sind JPEG, PNG und WebP erlaubt.")
        name, suffix, payload = _read_upload(file)
        draft.references.create(
            original_name=name, mime=MIMES[suffix], size=len(payload), payload=payload
        )
        sizes.append(len(payload))
    return sum(sizes)


def reference_urls(draft: EditDraft) -> list[str]:
    urls = []
    for item in draft.references.order_by("pk"):
        if not item.finished or item.error or not item.payload:
            raise ValidationError("Referenzbild prüfen oder entfernen.")
        urls.append(f"data:{JPEG_MIME};base64," + base64.b64encode(item.payload).decode("ascii"))
    return urls


def list_media(draft: EditDraft) -> list[dict[str, Any]]:
    """Nur relative URLs und Metadaten, keine Binärdaten oder privaten Download-Links."""
    result = []
    for item in draft.media.defer("payload").order_by("pk"):
        if not item.ready:
            raise ValidationError("Bitte Medienprüfung abwarten oder abgelehnte Dateien entfernen.")
        # Hugo-Ressourcen haben keine eigene URL, Pfadangabe relativ zu assets/.
        public = item.path.startswith("/")
        result.append(
            {
                **(
                    {"url": item.path}
                    if public
                    else {"resource": item.path.removeprefix(folders.RESOURCES)}
                ),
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
def _claim(model: type[EditMedia] | type[ReferenceImage]) -> EditMedia | ReferenceImage | None:
    now = timezone.now()
    item = (
        model.objects.select_for_update(skip_locked=True)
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


def _inspect(payload: bytes, mime: str, *options: str) -> bytes:
    # Festes Programm und feste Argumente. Upload ausschließlich über stdin.
    result = subprocess.run(  # nosec B603  # noqa: S603 - keine Eingaben als Befehle
        [sys.executable, "-I", str(Path(__file__).with_name("inspect_media.py")), mime, *options],
        input=bytes(payload),
        stdout=subprocess.PIPE,
        timeout=15,
        check=True,
        env={},
    )
    return result.stdout


def inspect_payload(payload: bytes, mime: str) -> tuple[int | None, int | None]:
    width, height = json.loads(_inspect(payload, mime))
    return width, height


def check_next_media() -> bool:
    item = _claim(EditMedia) or _claim(ReferenceImage)
    if not item:
        return False
    claim = {"pk": item.pk, "started": item.started, "finished": None}
    current = type(item).objects.filter(**claim)
    payload = current.values_list("payload", flat=True).first()
    if payload is None:
        return True
    try:
        if isinstance(item, ReferenceImage):
            jpeg = _inspect(bytes(payload), item.mime, "reference")
            current.update(finished=timezone.now(), payload=jpeg, mime=JPEG_MIME)
        else:
            width, height = inspect_payload(bytes(payload), item.mime)
            EditMedia.objects.filter(**claim).update(
                finished=timezone.now(), width=width, height=height
            )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        log_failure(logger, exc, "Medienprüfung %s", item.pk)
        current.update(
            finished=timezone.now(),
            payload=b"",
            error="Prüfung fehlgeschlagen. Bitte Datei entfernen und Format oder Größe prüfen.",
        )
    return True
