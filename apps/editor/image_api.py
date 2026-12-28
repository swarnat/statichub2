"""OpenAI-kompatible Bildgenerierung für den vertrauenswürdigen Worker."""

import base64
import http.client
import json
import re
from http import HTTPStatus
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError

from apps.functions.crypto import decrypt
from apps.functions.errors import FunctionError
from apps.functions.tls import strict_context

from .models import ImageGenerationProfile
from .validators import validate_endpoint


class ImageError(Exception):
    """Fehlermeldungen enthalten weder Prompt noch Antwort oder Zugangsdaten."""


class UncertainImageError(ImageError):
    """Kostenpflichtige Anfrage möglicherweise bereits verarbeitet."""


def _headers(profile: ImageGenerationProfile) -> dict[str, str]:
    try:
        validate_endpoint(profile.endpoint)
        key = decrypt(profile.ciphertext) if profile.ciphertext else ""
    except (ValidationError, FunctionError):
        raise ImageError("Bildprofil und API-Zugang prüfen.") from None
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if key:
        if not re.fullmatch(r"[!-~]+", key) or urlsplit(profile.endpoint).scheme != "https":
            raise ImageError("Ein gültiger API-Schlüssel benötigt HTTPS.")
        headers["Authorization"] = f"Bearer {key}"
    return headers


def request_image(profile: ImageGenerationProfile, prompt: str) -> bytes:
    headers = _headers(profile)
    endpoint = urlsplit(profile.endpoint)
    if profile.output_format not in {"png", "jpeg", "webp"}:
        raise ImageError("Nicht unterstütztes Bildformat.")
    if endpoint.scheme != "https":
        raise ImageError("Bildgenerierung erfordert HTTPS.")
    body = json.dumps(
        {
            "model": profile.model,
            "prompt": prompt,
            "size": profile.size,
            "quality": profile.quality,
            "output_format": profile.output_format,
            "n": 1,
        }
    ).encode()
    client = http.client.HTTPSConnection(
        endpoint.netloc, timeout=profile.timeout, context=strict_context()
    )
    limit = settings.EDITOR_MEDIA_FILE_BYTES
    max_response = 4 * ((limit + 2) // 3) + 65536
    try:
        client.request(
            "POST", endpoint.path.rstrip("/") + "/images/generations", body=body, headers=headers
        )
        response = client.getresponse()
        if response.status != HTTPStatus.OK:
            raise ImageError(f"Bilddienst meldet HTTP {response.status}.")
        raw = response.read(max_response + 1)
    except (http.client.HTTPException, OSError):
        raise UncertainImageError(
            "Ausgang der Bildanfrage unklar. Keine automatische Wiederholung."
        ) from None
    finally:
        client.close()
    if len(raw) > max_response:
        raise ImageError("Antwort des Bilddienstes zu groß.")
    try:
        entries = json.loads(raw)["data"]
        if not isinstance(entries, list) or len(entries) != 1:
            raise ImageError("Erwartet wurde genau ein Bild.")
        data = base64.b64decode(entries[0]["b64_json"], validate=True)
    except (TypeError, KeyError, ValueError, RecursionError):
        raise ImageError("Ungültige Bildantwort.") from None
    if not data or len(data) > limit:
        raise ImageError("Bild leer oder zu groß.")
    return data
