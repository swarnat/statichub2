"""Auftragsgebundene Diagnose ohne HTTP-Header und ohne Bilddaten."""

import json
import logging
import re
from datetime import timedelta
from time import monotonic

from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from apps.functions.crypto import decrypt, encrypt
from apps.functions.errors import FunctionError
from config.errorlog import log_failure

from .budget import DEFAULT_FACTOR
from .harness import HarnessError, Json
from .models import EditRun, EditTrace, InferenceProfile
from .steps import answer, describe, record

logger = logging.getLogger(__name__)

MAX_DETAIL = 512 * 1024
REDACT = "[redacted]"
SENSITIVE = re.compile(
    r"(?i)data:[^\s,]{0,100};base64,[a-z0-9+/=]+|(?:sk-|gh[pousr]_|github_pat_|glpat-)[\w-]{8,}"
    r"|(?:bearer\s+|(?:api[_-]?key|password|secret|token|authorization)[\\\"'\s:=]{1,16})[^\s\\\"',;]+"
)


def _clean(value: object) -> object:
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items() if key != "image_url"}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    if isinstance(value, str):
        value = re.sub(r"(?i)bearer [^\s\\\",;]+", REDACT, value)
        return SENSITIVE.sub(REDACT, value).replace("\x00", "")
    return value


def steps(entries: list[EditTrace]) -> list[EditTrace]:
    """Aufrufe in Worten mit ihren Antworten. Eine Antwort steht erst am nächsten Eintrag."""
    for index, entry in enumerate(entries):
        calls = entry.info.get("steps", [])
        following = entries[index + 1 : index + 2]
        answers = following[0].info.get("answers", []) if following else []
        if len(answers) != len(calls):
            answers = [""] * len(calls)
        entry.steps = [
            {"text": describe(call), "answer": text}
            for call, text in zip(calls, answers, strict=True)
        ]
    return entries


def available(run: EditRun) -> QuerySet[EditTrace]:
    return run.traces.filter(expires__gt=timezone.now()).order_by("pk")


def export(entry: EditTrace, *, debug: bool) -> Json:
    result = {
        "number": entry.number,
        "time": entry.created.isoformat(),
        "turn": str(entry.turn),
        **entry.info,
    }
    if debug and entry.encrypted:
        try:
            result["details"] = json.loads(decrypt(entry.encrypted))
        except FunctionError as exc:
            log_failure(logger, exc, "KI-Protokoll")
            result["details"] = "Entschlüsselung fehlgeschlagen."
    return result


def _count(usage: Json, key: str) -> int | None:
    value = usage.get(key)
    return value if isinstance(value, int) and value >= 0 else None


class Trace:
    def __init__(self, run: EditRun, profile: InferenceProfile) -> None:
        self.run = run
        self.profile = profile
        self.factor = DEFAULT_FACTOR
        self.available = 0
        self.started = monotonic()
        self.details: Json = {}
        self.info: Json = {
            "model": profile.model,
            "limit": profile.max_context,
            "reserved": profile.max_output,
            "sent": False,
        }

    def results(self, messages: list[Json]) -> None:
        sizes = []
        for message in reversed(messages):
            if message.get("role") != "tool" or not isinstance(message.get("content"), str):
                break
            sizes.append(len(message["content"].encode()))
        if sizes:
            self.info["result_bytes"] = sizes[::-1]
            self.info["answers"] = [
                answer(str(_clean(m["content"]))) for m in messages[-len(sizes) :]
            ]
            if self.profile.trace_mode == InferenceProfile.Logging.DEBUG:
                self.details["last_results"] = [m["content"] for m in messages[-len(sizes) :]]

    def calls(self, calls: list[Json]) -> None:
        self.info["tools"] = [call["function"]["name"] for call in calls]
        self.info["steps"] = [
            record(
                call["function"]["name"],
                {
                    key: str(_clean(str(value)))
                    for key, value in json.loads(call["function"]["arguments"]).items()
                },
            )
            for call in calls
        ]

    def prepare(self, payload: Json, estimate: int, size: int) -> None:
        self.info.update(
            estimate=estimate,
            size=size,
            percent=round(100 * estimate / max(1, self.profile.max_context)),
        )
        if self.profile.trace_mode == InferenceProfile.Logging.DEBUG:
            self.details["request"] = payload

    def response(self, message: Json, usage: Json) -> None:
        self.info.update(
            input=_count(usage, "prompt_tokens"),
            output=_count(usage, "completion_tokens"),
            total=_count(usage, "total_tokens"),
        )
        actual = self.info["input"]
        if actual and self.info.get("estimate"):
            self.factor = max(
                self.factor, min(4.0, self.factor * actual / self.info["estimate"] * 1.05)
            )
        self.details["response"] = {
            key: message[key] for key in ("content", "tool_calls", "refusal") if key in message
        }

    def _encrypted(self) -> str:
        if self.profile.trace_mode != InferenceProfile.Logging.DEBUG:
            return ""
        raw = json.dumps(_clean(self.details), ensure_ascii=True)
        if len(raw.encode()) > MAX_DETAIL:
            self.info["notice"] = "Details über 512 KiB ausgelassen."
            return ""
        try:
            return encrypt(raw)
        except FunctionError as exc:
            log_failure(logger, exc, "KI-Protokoll")
            self.info["notice"] = "Verschlüsselung nicht verfügbar."
            return ""

    def finish(self, error: HarnessError | None = None) -> None:
        if self.profile.trace_mode == InferenceProfile.Logging.OFF:
            return
        self.info["ms"] = round((monotonic() - self.started) * 1000)
        if error:
            self.info["error"] = str(error)
        encrypted = self._encrypted()
        # Während der Inferenz kann der Autor den Dialog verworfen haben.
        with transaction.atomic():
            if (
                EditRun.objects.select_for_update()
                .filter(pk=self.run.pk, turn=self.run.turn)
                .exists()
            ):
                previous = self.run.traces.order_by("-pk").values_list("number", flat=True).first()
                EditTrace.objects.create(
                    run=self.run,
                    turn=self.run.turn,
                    number=max(self.run.calls, (previous or 0) + 1),
                    expires=timezone.now() + timedelta(days=self.profile.trace_days),
                    info=self.info,
                    encrypted=encrypted,
                )
