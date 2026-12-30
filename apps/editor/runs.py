"""Auftrag, Dialog und Freigabe weiterer Dateien am privaten Entwurf."""

import uuid

from django.core.exceptions import ValidationError

from .forms import new_page_path
from .harness import MAX_MESSAGE, MAX_TURNS, Json
from .models import (
    EditCheckpoint,
    EditDraft,
    EditRun,
    ImageRequest,
    InferenceProfile,
    RepositoryCheck,
    SourceRepository,
    prompt_versions,
)
from .skills import versions
from .workspace import source_path

# Nachricht im Dialog, wenn der Benutzer die Bearbeitung am Aufruflimit beendet hat.
PARTIAL = "Zwischenstand zur Prüfung eingereicht."


def configuration(repo: SourceRepository) -> Json:
    text = repo.text_profile
    image = repo.image_profile
    skills = versions(repo)
    return {
        "repository": [
            repo.pk,
            repo.api_endpoint,
            repo.project,
            repo.branch,
            repo.webroot,
            repo.provider,
        ],
        "project_type": repo.project_type
        or (repo.probe.project_type if hasattr(repo, "probe") else ""),
        **({"vision": True} if text.supports_vision else {}),
        **({"skills": skills} if skills else {}),
        "memory": repo.memory,
        "instructions": repo.instructions,
        "text": [
            text.pk,
            text.endpoint,
            text.model,
            text.max_calls,
            text.max_context,
            text.max_output,
        ],
        "image": [
            image.pk,
            image.endpoint,
            image.model,
            image.quality,
            image.size,
            image.output_format,
        ]
        if image
        else None,
    }


def start_run(repo: SourceRepository, draft: EditDraft, probe: RepositoryCheck) -> EditRun:
    """Nur nach validierter Formularübernahme unter Repository-Sperre."""
    if ImageRequest.objects.filter(draft=draft, finished=None).exists():
        raise ValidationError("Bitte die laufende Bildanfrage abwarten.")
    if draft.media.exclude(error="").exists() or draft.references.exclude(error="").exists():
        raise ValidationError("Abgelehnte Dateien zuerst entfernen.")
    if draft.scope == EditDraft.Scope.NEW:
        target = new_page_path(draft.path)
        if probe.project_type == "hugo":
            if not draft.path.endswith("/"):
                raise ValidationError("Für Hugo einen Pfad wie /team/ wählen.")
            target = "content/" + draft.path[1:] + "index.md"
    else:
        target = probe.pages.get(draft.path, "")
    if draft.scope != EditDraft.Scope.SITE and not target:
        raise ValidationError("Zielseite fehlt im Git-Stand.")
    try:
        prompts = prompt_versions(draft.domain)
    except ValueError as exc:
        raise ValidationError("Englische Promptvorlagen unvollständig.") from exc
    return EditRun.objects.create(
        draft=draft,
        version=draft.updated,
        profile=configuration(repo),
        prompts=prompts,
        target=target,
    )


def _check_turn(run: EditRun, turn: str) -> None:
    if str(run.turn) != turn or run.version != run.draft.updated:
        raise ValidationError("Dieser Dialog ist veraltet.")


def allowance(profile: InferenceProfile, calls: int) -> int:
    limit = min(MAX_TURNS, profile.max_calls)
    if profile.max_session_calls:
        limit = min(limit, profile.max_session_calls - calls)
    return max(0, limit)


def require_budget(repo: SourceRepository, run: EditRun) -> None:
    if not allowance(repo.text_profile, run.calls):
        raise ValidationError("Aufruflimit der Sitzung erreicht. Bitte das Textprofil prüfen.")


def retry_run(repo: SourceRepository, run: EditRun, turn: str, action: str = "retry") -> None:
    """Unter Repository- und Laufsperre die letzte Eingabe erneut einreihen."""
    _check_turn(run, turn)
    if action in {"resume", "finalize"}:
        if run.state != EditRun.State.PAUSED or not EditCheckpoint.objects.filter(run=run).exists():
            raise ValidationError("Kein pausierter Zwischenstand vorhanden.")
    elif run.state != EditRun.State.FAILED:
        raise ValidationError("Nur fehlgeschlagene Bearbeitungen können wiederholt werden.")
    if not RepositoryCheck.objects.filter(repository=repo, commit=run.draft.commit).exists():
        raise ValidationError("Der geprüfte Git-Stand fehlt oder hat sich geändert.")
    current = configuration(repo)
    # Nur Modell und Limits dürfen wechseln, niemals das Ziel für private Daten.
    previous = run.profile
    if current["text"][:2] != previous["text"][:2] or current != {
        **previous,
        "text": current["text"],
    }:
        raise ValidationError("Die Projektkonfiguration hat sich geändert. Bitte neu starten.")
    if action != "finalize":
        require_budget(repo, run)
    elif not EditCheckpoint.objects.filter(run=run, files__gt=0).exists():
        raise ValidationError("Noch keine Änderungen zur Prüfung vorhanden.")
    EditCheckpoint.objects.filter(run=run).update(finalize=action == "finalize")
    run.profile = current
    run.state = EditRun.State.QUEUED
    run.turn_calls = 0
    run.turn = uuid.uuid4()
    run.error = ""
    run.heartbeat = None
    run.save(update_fields=["profile", "state", "turn", "turn_calls", "error", "heartbeat"])


def reply(run: EditRun, turn: str, action: str, answer: str) -> None:
    _check_turn(run, turn)
    if run.state == EditRun.State.SCOPE and action in {"approve", "decline"}:
        path = run.pending_path
        if action == "approve":
            source_path(path, run.profile.get("project_type", ""))
            run.extra_paths = [*run.extra_paths, path]
            answer = f"Bearbeitung von {path} erlaubt."
        else:
            answer = f"Bearbeitung von {path} abgelehnt."
        run.pending_path = ""
    elif run.state in {EditRun.State.QUESTION, EditRun.State.READY} and action == "answer":
        if not answer.strip() or len(answer) > MAX_MESSAGE:
            raise ValidationError("Bitte eine Antwort mit höchstens 8.000 Zeichen eingeben.")
    else:
        raise ValidationError("Diese Antwort passt nicht zum aktuellen Dialog.")
    run.dialog = [*run.dialog, {"role": "user", "content": answer.strip()}]
    run.state = EditRun.State.QUEUED
    run.turn_calls = 0
    run.turn = uuid.uuid4()
    run.save(update_fields=["dialog", "state", "turn", "turn_calls", "pending_path", "extra_paths"])
