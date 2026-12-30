"""Skills für den KI-Editor: Anleitungen per URL laden und als Lesedateien bereitstellen."""

import hashlib
import logging
import re
from http import HTTPStatus
from typing import Any

import yaml
from django.utils import timezone

from apps.functions.errors import FunctionError
from apps.functions.ssrf import fetch_public
from config.errorlog import log_failure

from .models import EditorSkill, SourceRepository
from .workspace import SKILLS

logger = logging.getLogger(__name__)

MAX_BYTES = 64 * 1024
MAX_DESCRIPTION = 1024
FRONTMATTER = re.compile(r"---\n(.*?)\n---(?:\n|$)", re.DOTALL)
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


class SkillError(Exception):
    """Feste, für den Admin geeignete Meldungen."""


def parse(data: bytes) -> tuple[str, str, str]:
    """Name, Beschreibung und vollständiger Text einer SKILL.md."""
    try:
        text = data.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeError:
        raise SkillError("Die Datei ist kein UTF-8-Text.") from None
    head = FRONTMATTER.match(text)
    if not head or "\x00" in text:
        raise SkillError("Kopfbereich mit name und description fehlt. Adresse der SKILL.md prüfen.")
    try:
        meta = yaml.safe_load(head[1])
    except (yaml.YAMLError, ValueError, RecursionError):
        raise SkillError("Der Kopfbereich ist kein gültiges YAML.") from None
    name = meta.get("name") if isinstance(meta, dict) else None
    description = meta.get("description") if isinstance(meta, dict) else None
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise SkillError("name braucht Kleinbuchstaben, Ziffern oder Bindestriche.")
    if not isinstance(description, str) or not description.strip():
        raise SkillError("description fehlt.")
    if len(description) > MAX_DESCRIPTION:
        raise SkillError("description ist länger als 1.024 Zeichen.")
    return name, description.strip(), text


def _download(url: str) -> bytes:
    try:
        result = fetch_public(url, timeout=15, max_bytes=MAX_BYTES)
    except FunctionError as exc:
        raise SkillError(str(exc)) from exc
    except ValueError as exc:
        raise SkillError("Ungültige Adresse.") from exc
    if result.status != HTTPStatus.OK:
        raise SkillError(f"Abruf fehlgeschlagen (HTTP {result.status}). Direkte Adresse prüfen.")
    return result.body


def _load(skill: EditorSkill) -> dict[str, Any]:
    name, description, text = parse(_download(skill.url))
    if EditorSkill.objects.filter(name=name).exclude(pk=skill.pk).exists():
        raise SkillError(f"Ein anderer Skill heißt bereits {name}.")
    return {
        "name": name,
        "description": description,
        "text": text,
        "sha256": hashlib.sha256(text.encode()).hexdigest(),
        "loaded": timezone.now(),
        "error": "",
    }


def load_next_skill() -> bool:
    skill = EditorSkill.objects.exclude(requested=None).order_by("requested").first()
    if not skill:
        return False
    try:
        values = _load(skill)
    except SkillError as exc:
        # Der bisher geladene Stand bleibt nutzbar.
        log_failure(logger, exc, "Skill %s laden", skill.pk)
        values = {"error": str(exc)[:250]}
    # Nicht speichern, wenn die Adresse inzwischen geändert oder neu angefordert wurde.
    EditorSkill.objects.filter(pk=skill.pk, url=skill.url, requested=skill.requested).update(
        requested=None, **values
    )
    return True


def versions(repo: SourceRepository) -> dict[str, str]:
    """Geladene Skills mit Prüfsumme. Ein geänderter Stand beendet laufende Dialoge."""
    return dict(repo.skills.exclude(text="").order_by("name").values_list("name", "sha256"))


def bundle(repo: SourceRepository) -> tuple[list[dict[str, str]], dict[str, str]]:
    """Übersicht für den Auftrag und die zugehörigen Lesedateien."""
    overview, files = [], {}
    for skill in repo.skills.exclude(text="").order_by("name"):
        path = f"{SKILLS}{skill.name}/SKILL.md"
        overview.append({"name": skill.name, "description": skill.description, "file": path})
        files[path] = skill.text
    return overview, files
