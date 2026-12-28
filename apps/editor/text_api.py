"""OpenAI-kompatible Chat Completions mit begrenzten Werkzeugaufrufen."""

import http.client
import json
import re
from http import HTTPStatus
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError

from apps.functions.crypto import decrypt
from apps.functions.errors import FunctionError
from apps.functions.tls import strict_context

from .harness import MAX_CALLS_PER_REPLY, HarnessError, Json, parse_call, tools
from .models import InferenceProfile
from .validators import validate_endpoint

MAX_REPLY = 8 * 1024 * 1024
MAX_INPUT = 16 * 1024 * 1024


def _headers(profile: InferenceProfile) -> dict[str, str]:
    try:
        validate_endpoint(profile.endpoint)
        key = decrypt(profile.ciphertext) if profile.ciphertext else ""
    except (ValidationError, FunctionError):
        raise HarnessError("Textprofil und API-Zugang prüfen.") from None
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if key:
        if not re.fullmatch(r"[!-~]+", key):
            raise HarnessError("Ungültiger API-Schlüssel.")
        headers["Authorization"] = "Bearer " + key
    return headers


def _request(profile: InferenceProfile, body: bytes) -> bytes:
    headers = _headers(profile)
    endpoint = urlsplit(profile.endpoint)
    if endpoint.scheme != "https":
        raise HarnessError("Text-Inferenz benötigt HTTPS.")
    client = http.client.HTTPSConnection(
        endpoint.netloc, timeout=profile.timeout, context=strict_context()
    )
    try:
        client.request(
            "POST", endpoint.path.rstrip("/") + "/chat/completions", body=body, headers=headers
        )
        response = client.getresponse()
        if response.status != HTTPStatus.OK:
            raise HarnessError(f"Textdienst meldet HTTP {response.status}.")
        data = response.read(MAX_REPLY + 1)
    except (OSError, http.client.HTTPException):
        raise HarnessError("Textdienst nicht erreichbar oder Zeitlimit überschritten.") from None
    finally:
        client.close()
    if len(data) > MAX_REPLY:
        raise HarnessError("Antwort des Textdienstes zu groß.")
    return data


def _validated_calls(calls: object, *, images: bool) -> list[Json]:
    if not isinstance(calls, list) or not 1 <= len(calls) <= MAX_CALLS_PER_REPLY:
        raise HarnessError("Unerwartete Anzahl von Werkzeugaufrufen.")
    result: list[Json] = []
    ids: set[str] = set()
    for call in calls:
        key = call["id"]
        if call["type"] != "function" or not isinstance(key, str) or not key or key in ids:
            raise HarnessError("Ungültige oder doppelte Werkzeugkennung.")
        ids.add(key)
        name, args = parse_call(call, images=images)
        result.append(
            {
                "id": key,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
            }
        )
    return result


def complete(
    profile: InferenceProfile, messages: list[Json], *, images: bool
) -> tuple[list[Json], int]:
    body = json.dumps(
        {
            "model": profile.model,
            "messages": messages,
            "tools": tools(images=images),
            "tool_choice": "required",
            "parallel_tool_calls": True,
            "max_tokens": profile.max_output,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    # Konservative Obergrenze für unbekannte Tokenizer kompatibler Anbieter.
    if not profile.max_output or len(body) > min(
        MAX_INPUT, profile.max_context - profile.max_output
    ):
        raise HarnessError("Kontextlimit erreicht. Auftrag verkleinern oder Textprofil anpassen.")
    raw = _request(profile, body)
    try:
        payload = json.loads(raw)
        calls = _validated_calls(payload["choices"][0]["message"]["tool_calls"], images=images)
        tokens = int((payload.get("usage") or {}).get("total_tokens", 0))
        if not 0 <= tokens <= profile.max_context:
            raise HarnessError("Tokenlimit überschritten.")
    except (
        KeyError,
        IndexError,
        TypeError,
        ValueError,
        AttributeError,
        RecursionError,
        OverflowError,
    ):
        raise HarnessError("Textdienst liefert keinen gültigen Werkzeugaufruf.") from None
    return calls, tokens
