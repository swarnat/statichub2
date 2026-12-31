"""Englische Promptvorlagen mit unveränderlicher Versionshistorie im Admin."""

import uuid
from typing import ClassVar

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from apps.domains.models import Domain

from . import folders as upload
from .validators import (
    GIT_ENDPOINTS,
    raw_url,
    validate_branch,
    validate_directory,
    validate_endpoint,
    validate_git_endpoint,
    validate_project,
    validate_skill_url,
)


class Purpose(models.TextChoices):
    SYSTEM = "system", "Grundverhalten"
    ANALYZE = "analyze_request", "Auftrag analysieren"
    CLARIFY = "clarification", "Rückfragen"
    EDIT = "edit_page", "Unterseite bearbeiten"
    CREATE = "create_page", "Unterseite erstellen"
    GLOBAL = "global_edit", "Website bearbeiten"
    IMAGE = "image_generation", "Bild generieren"
    VALIDATE = "validate_changes", "Änderungen prüfen"
    SUMMARY = "summarize_changes", "Zusammenfassung"


class PromptVersion(models.Model):
    domain = models.ForeignKey(
        Domain,
        verbose_name="Domain",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        help_text="Leer lassen für eine globale Vorlage.",
    )
    purpose = models.CharField("Einsatz", choices=Purpose.choices, max_length=32)
    text = models.TextField(
        "Prompt (Englisch)", help_text="Nur englische Anweisungen. Keine Zugangsdaten eintragen."
    )
    created_at = models.DateTimeField("Erstellt", auto_now_add=True)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Erstellt von",
        null=True,
        on_delete=models.SET_NULL,
        editable=False,
    )

    class Meta:
        ordering: ClassVar[list[str]] = ["-id"]
        verbose_name = "Promptversion"
        verbose_name_plural = "Promptversionen"
        indexes = (models.Index(fields=["domain", "purpose", "-id"]),)

    def __str__(self) -> str:
        return f"{self.get_purpose_display()} · {self.domain or 'Global'} · #{self.pk}"


def prompt_versions(domain: Domain) -> dict[str, int]:
    """Fixiert je Einsatz die letzte Domainversion oder die globale Version."""
    versions: dict[str, int] = {}
    rows = (
        PromptVersion.objects.filter(models.Q(domain=domain) | models.Q(domain=None))
        .order_by("domain_id", "purpose", "-id")
        .distinct("domain_id", "purpose")
    )
    for purpose, pk in rows.values_list("purpose", "pk"):
        # PostgreSQL sortiert NULL aufsteigend zuletzt.
        versions.setdefault(purpose, pk)
    missing = set(Purpose.values) - versions.keys()
    if missing:
        raise ValueError("Unvollständige Promptkonfiguration.")
    return versions


class Connection(models.Model):
    endpoint = models.URLField("API-Basisadresse", validators=[validate_endpoint])
    ciphertext = models.TextField(editable=False, blank=True)

    class Meta:
        abstract = True


class InferenceProfile(Connection):
    class Logging(models.TextChoices):
        OFF = "off", "Aus"
        META = "metadata", "Metadaten"
        DEBUG = "debug", "Debug-Protokoll für Plattform-Admins"

    trace_mode = models.CharField(
        "KI-Protokoll",
        choices=Logging.choices,
        max_length=12,
        default=Logging.META,
        help_text="Debug speichert auch Prompts, Dialoge und Quelltexte verschlüsselt.",
    )
    trace_days = models.PositiveSmallIntegerField(
        "Aufbewahrung in Tagen", default=7, validators=[MinValueValidator(1), MaxValueValidator(90)]
    )

    auto_compact = models.BooleanField("Kontext automatisch komprimieren", default=True)
    compact_percent = models.PositiveSmallIntegerField(
        "Komprimierung ab (%)",
        default=75,
        validators=[MinValueValidator(25), MaxValueValidator(95)],
    )
    tool_tokens = models.PositiveIntegerField(
        "Geschätzte Token je Werkzeugergebnis",
        default=4000,
        validators=[MinValueValidator(256), MaxValueValidator(32000)],
    )
    read_lines = models.PositiveSmallIntegerField(
        "Zeilen je Lesevorgang",
        default=200,
        validators=[MinValueValidator(1), MaxValueValidator(2000)],
    )
    supports_vision = models.BooleanField(
        "Unterstützt Bildeingaben (Vision)",
        default=False,
        help_text="Erlaubt private Referenzbilder in Chat Completions mit Werkzeugaufrufen.",
    )
    name = models.CharField("Name", unique=True, max_length=100)
    model = models.CharField("Modell", max_length=160)
    timeout = models.PositiveIntegerField(
        "Zeitlimit in Sekunden", default=90, validators=[MinValueValidator(1)]
    )
    max_calls = models.PositiveSmallIntegerField(
        "Aufrufe je Durchgang",
        default=100,
        validators=[MinValueValidator(1), MaxValueValidator(1000)],
    )
    max_session_calls = models.PositiveIntegerField(
        "Aufrufe je Sitzung",
        default=500,
        help_text="0 erlaubt unbegrenzt viele manuell freigegebene Durchgänge.",
    )
    max_context = models.PositiveIntegerField("Kontextlimit in Token", default=32768)
    max_output = models.PositiveIntegerField("Ausgabelimit in Token", default=4096)

    class Meta:
        verbose_name = "Textprofil"
        verbose_name_plural = "Textprofile"

    def __str__(self) -> str:
        return self.name


class ImageGenerationProfile(Connection):
    name = models.CharField("Name", unique=True, max_length=100)
    model = models.CharField("Modell", max_length=160)
    timeout = models.PositiveIntegerField(
        "Zeitlimit in Sekunden", default=180, validators=[MinValueValidator(1)]
    )
    quality = models.CharField("Qualität", max_length=40, default="auto")
    size = models.CharField("Bildgröße", max_length=40, default="auto")
    output_format = models.CharField(
        "Ausgabeformat",
        max_length=4,
        choices=[("webp", "WebP"), ("png", "PNG"), ("jpeg", "JPEG")],
        default="webp",
    )

    class Meta:
        verbose_name = "Bildprofil"
        verbose_name_plural = "Bildprofile"

    def __str__(self) -> str:
        return self.name


class EditorSkill(models.Model):
    """Anleitung nach dem SKILL.md-Format. Der geladene Stand gilt bis zum nächsten Laden."""

    url = models.URLField(
        "Adresse der SKILL.md",
        max_length=500,
        unique=True,
        validators=[validate_skill_url],
        help_text=(
            "Öffentliche HTTPS-Adresse. Links zur Dateiansicht auf GitHub oder GitLab "
            "werden in die direkte Adresse umgewandelt."
        ),
    )
    name = models.CharField("Name", max_length=64, blank=True, editable=False)
    description = models.TextField("Beschreibung", blank=True, editable=False)
    text = models.TextField("Inhalt", blank=True, editable=False)
    sha256 = models.CharField(max_length=64, blank=True, editable=False)
    loaded = models.DateTimeField("Geladen am", null=True, editable=False)
    # Gesetzt bedeutet, dass der Worker den Skill laden soll.
    requested = models.DateTimeField(null=True, editable=False, default=timezone.now)
    error = models.CharField(max_length=250, blank=True, editable=False)

    class Meta:
        ordering: ClassVar[list[str]] = ["name", "url"]
        verbose_name = "Skill"
        verbose_name_plural = "Skills"
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["name"], condition=~models.Q(name=""), name="unique_skill_name"
            )
        ]

    def __str__(self) -> str:
        return f"{self.name or self.url} · {self.status}"

    @property
    def status(self) -> str:
        if self.requested:
            return "Wird geladen"
        if self.error:
            return f"Fehler, bisheriger Stand aktiv: {self.error}" if self.text else self.error
        return "Geladen"

    def clean(self) -> None:
        super().clean()
        self.url = raw_url(self.url)


class SourceRepository(Connection):
    endpoint = models.URLField("Eigene Git-API-Adresse", blank=True)
    domain = models.OneToOneField(Domain, on_delete=models.CASCADE, verbose_name="Domain")
    enabled = models.BooleanField("Editor aktivieren", default=False)
    provider = models.CharField(
        "Anbieter", choices=[("github", "GitHub"), ("gitlab", "GitLab")], max_length=6
    )
    project = models.CharField(
        "Projektpfad",
        max_length=255,
        validators=[validate_project],
        help_text="Beispiel: verein/website",
    )
    branch = models.CharField(
        "Zielbranch", max_length=255, default="main", validators=[validate_branch]
    )
    project_type = models.CharField(
        "Projekttyp",
        max_length=12,
        blank=True,
        choices=[
            ("", "Automatisch erkennen"),
            ("static", "Statisches HTML"),
            ("templates", "StaticHub Templates"),
            ("hugo", "Hugo"),
            ("custom", "Individuell"),
        ],
    )
    auto_analyze = models.BooleanField(
        "KI-Analyse bei Strukturänderungen",
        default=False,
        help_text=(
            "Sendet bei der Leseprüfung Dateinamen und Quellauszüge an das Textprofil. "
            "Kann Kosten verursachen."
        ),
    )
    memory = models.TextField("Projekt-Memory (Englisch)", blank=True, max_length=6000)
    memory_commit = models.CharField(
        "Analysierter Commit", max_length=40, blank=True, editable=False
    )
    memory_key = models.CharField(max_length=64, blank=True, editable=False)
    instructions = models.TextField(
        "Projektspezifische Anweisungen (Englisch)",
        blank=True,
        max_length=3000,
        help_text="Bleiben bei erneuter Analyse erhalten. Keine Zugangsdaten eintragen.",
    )
    analysis_prompt = models.TextField(
        "Analyse-Prompt (Englisch)",
        blank=True,
        max_length=3000,
        default=(
            "Describe the project type, content locations, URL conventions, layout "
            "components, media and editing conventions in concise English Markdown. "
            "Cite observed paths. Mark unknowns and omit guesses."
        ),
    )
    webroot = models.CharField(
        "Projektverzeichnis",
        max_length=255,
        blank=True,
        validators=[validate_directory],
        help_text="Beispiel: public. Leer für das Repository-Stammverzeichnis.",
    )
    text_profile = models.ForeignKey(
        InferenceProfile, verbose_name="Textprofil", on_delete=models.PROTECT
    )
    image_profile = models.ForeignKey(
        ImageGenerationProfile,
        verbose_name="Bildprofil",
        blank=True,
        null=True,
        on_delete=models.PROTECT,
        help_text="Leer lässt Bildgenerierung deaktiviert.",
    )
    skills = models.ManyToManyField(
        EditorSkill,
        verbose_name="Skills",
        blank=True,
        help_text="Anleitungen, die die KI bei der Bearbeitung dieser Website lesen kann.",
    )
    images_per_job = models.PositiveSmallIntegerField("Bilder je Auftrag", default=3)
    images_per_month = models.PositiveIntegerField(
        "Bilder pro Monat für diese Domain", default=0, help_text="0 sperrt Bildgenerierung."
    )

    class Meta:
        verbose_name = "Quellrepository"
        verbose_name_plural = "Quellrepositorys"

    def __str__(self) -> str:
        return str(self.domain)

    @property
    def api_endpoint(self) -> str:
        return self.endpoint or GIT_ENDPOINTS.get(self.provider, "")

    @property
    def custom_server(self) -> bool:
        return bool(
            self.endpoint and self.endpoint.removesuffix("/") != GIT_ENDPOINTS.get(self.provider)
        )

    def clean(self) -> None:
        super().clean()
        if self.provider in GIT_ENDPOINTS:
            self.endpoint = self.api_endpoint
            try:
                validate_git_endpoint(self.provider, self.endpoint)
            except ValidationError as exc:
                raise ValidationError({"endpoint": exc}) from exc


class RepositoryCheck(models.Model):
    """Je Repository nur die letzte angeforderte Leseprüfung."""

    repository = models.OneToOneField(
        SourceRepository, on_delete=models.CASCADE, related_name="probe"
    )
    analyze = models.BooleanField(default=False)
    project_type = models.CharField(max_length=12, blank=True)
    requested = models.DateTimeField(auto_now_add=True)
    started = models.DateTimeField(null=True)
    finished = models.DateTimeField(null=True)
    error = models.CharField(max_length=250, blank=True)
    commit = models.CharField(max_length=40, blank=True)
    pages = models.JSONField(default=dict)
    media_paths = models.JSONField(default=list)
    # Titel und Ziel aus .statichub/uploads.yaml. Leer bedeutet Standardordner.
    upload_folders = models.JSONField(default=list)
    # Darf das Token übernehmen? None, solange das nicht feststeht.
    can_write = models.BooleanField(null=True)
    access_note = models.CharField(max_length=250, blank=True)

    def __str__(self) -> str:
        if self.finished:
            status = f"{len(self.pages)} Seiten · {self.commit[:12]}"
            if self.error and self.commit:
                return f"{status} · Memory unverändert · {self.error}"
            return self.error or status
        return "Prüfung läuft" if self.started else "Eingereiht"

    @property
    def folders(self) -> list[dict[str, str]]:
        return self.upload_folders or upload.STANDARD


class EditDraft(models.Model):
    """Privater Auftrag vor Ausführung. Nie ein Deployment-Draft."""

    class Scope(models.TextChoices):
        PAGE = "page", "Bestehende Unterseite"
        SITE = "site", "Keine Einschränkung"
        NEW = "new", "Neue Unterseite"

    domain = models.ForeignKey(Domain, on_delete=models.CASCADE)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    commit = models.CharField(max_length=40)
    scope = models.CharField(
        "Bearbeitungsbereich", choices=Scope.choices, max_length=8, default=Scope.PAGE
    )
    path = models.CharField("URL-Pfad", max_length=1024, blank=True)
    location = models.CharField("Welche Stelle?", max_length=500, blank=True)
    title = models.CharField("Titel der neuen Unterseite", max_length=200, blank=True)
    allow_images = models.BooleanField(
        "KI darf Bilder im Rahmen des Kontingents generieren", default=False
    )
    instruction = models.TextField("Was möchtest du ändern?", max_length=8000)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["domain", "author"], name="one_private_editor_draft")
        ]

    def __str__(self) -> str:
        return f"{self.domain} · {self.get_scope_display()}"


class ReferenceImage(models.Model):
    """Private visuelle Vorlage ohne Website-Pfad oder Download-URL."""

    draft = models.ForeignKey(EditDraft, on_delete=models.CASCADE, related_name="references")
    original_name = models.CharField(max_length=255)
    mime = models.CharField(max_length=64)
    size = models.PositiveIntegerField()
    payload = models.BinaryField()
    started = models.DateTimeField(null=True)
    finished = models.DateTimeField(null=True)
    error = models.CharField(max_length=200, blank=True)

    def __str__(self) -> str:
        return self.original_name


class EditMedia(models.Model):
    """Privater Upload. Nur geprüfte Dateien werden für Vorschau und Export freigegeben."""

    draft = models.ForeignKey(EditDraft, on_delete=models.CASCADE, related_name="media")
    original_name = models.CharField(max_length=255)
    generated = models.BooleanField(default=False)
    path = models.CharField(max_length=250)
    mime = models.CharField(max_length=64)
    size = models.PositiveIntegerField()
    payload = models.BinaryField()
    description = models.CharField(max_length=300, blank=True)
    width = models.PositiveIntegerField(null=True)
    height = models.PositiveIntegerField(null=True)
    started = models.DateTimeField(null=True)
    finished = models.DateTimeField(null=True)
    error = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["draft", "path"], name="unique_draft_media_path")
        ]

    def __str__(self) -> str:
        return self.path

    @property
    def ready(self) -> bool:
        return self.finished is not None and not self.error


class ImageUsage(models.Model):
    """Ein Versuch je Werkzeugaufruf. Auch verworfene Entwürfe zählen zum Monatslimit."""

    call_id = models.UUIDField(unique=True)
    draft = models.ForeignKey(EditDraft, on_delete=models.SET_NULL, null=True)
    domain = models.ForeignKey(Domain, on_delete=models.CASCADE)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    created = models.DateTimeField(auto_now_add=True)
    model = models.CharField(max_length=160)
    status = models.CharField(
        max_length=20,
        default="reserved",
        choices=[
            ("reserved", "Reserviert"),
            ("done", "Erfolgreich"),
            ("failed", "Fehlgeschlagen"),
            ("unknown", "Ausgang unklar"),
        ],
    )
    media = models.OneToOneField(EditMedia, on_delete=models.SET_NULL, null=True)

    class Meta:
        verbose_name = "Bildgenerierung"
        verbose_name_plural = "Bildgenerierungen"
        indexes = (models.Index(fields=["domain", "created"]),)

    def __str__(self) -> str:
        return f"{self.domain} · {self.get_status_display()}"


class ImageRequest(models.Model):
    """Je privatem Entwurf die zuletzt angestoßene Bildanfrage."""

    draft = models.OneToOneField(EditDraft, on_delete=models.CASCADE, related_name="image_request")
    call_id = models.UUIDField(default=uuid.uuid4, unique=True)
    version = models.DateTimeField()
    profile_id = models.PositiveBigIntegerField()
    endpoint = models.URLField()
    model = models.CharField(max_length=160)
    prompt = models.TextField()
    started = models.DateTimeField(null=True)
    finished = models.DateTimeField(null=True)
    error = models.CharField(max_length=250, blank=True)

    def __str__(self) -> str:
        return str(self.call_id)


class EditRun(models.Model):
    """Ein Bearbeitungslauf auf einem festgehaltenen Entwurf."""

    class State(models.TextChoices):
        QUEUED = "queued", "Eingereiht"
        RUNNING = "running", "In Bearbeitung"
        PAUSED = "paused", "Pausiert · Aufruflimit erreicht"
        QUESTION = "question", "Rückfrage"
        READY = "ready", "Vorschlag verfügbar"
        FAILED = "failed", "Fehlgeschlagen"

    draft = models.OneToOneField(EditDraft, on_delete=models.CASCADE, related_name="run")
    version = models.DateTimeField()
    state = models.CharField(max_length=16, choices=State.choices, default=State.QUEUED)
    requested = models.DateTimeField(auto_now_add=True)
    heartbeat = models.DateTimeField(null=True)
    turn = models.UUIDField(default=uuid.uuid4)
    profile = models.JSONField()
    prompts = models.JSONField()
    target = models.CharField(max_length=1024, blank=True)
    dialog = models.JSONField(default=list)
    calls = models.PositiveIntegerField(default=0)
    turn_calls = models.PositiveIntegerField(default=0)
    tokens = models.PositiveIntegerField(default=0)
    error = models.CharField(max_length=300, blank=True)

    class Meta:
        verbose_name = "KI-Bearbeitung"
        verbose_name_plural = "KI-Bearbeitungen"

    def __str__(self) -> str:
        return f"{self.draft} · {self.get_state_display()}"

    @property
    def busy(self) -> bool:
        return self.state in {self.State.QUEUED, self.State.RUNNING}


class EditCheckpoint(models.Model):
    """Privater Zwischenstand bis zum nächsten Ergebnis oder Verwerfen des Dialogs."""

    run = models.OneToOneField(EditRun, on_delete=models.CASCADE, related_name="checkpoint")
    encrypted = models.TextField(editable=False)
    files = models.PositiveIntegerField()
    finalize = models.BooleanField(default=False)

    def __str__(self) -> str:
        return f"Zwischenstand #{self.run_id}"


class EditTrace(models.Model):
    run = models.ForeignKey(EditRun, on_delete=models.CASCADE, related_name="traces")
    turn = models.UUIDField()
    number = models.PositiveIntegerField()
    created = models.DateTimeField(auto_now_add=True)
    expires = models.DateTimeField(db_index=True)
    info = models.JSONField()
    encrypted = models.TextField(blank=True, editable=False)
    # Nur für die Anzeige, siehe trace.steps().
    steps: list[dict[str, str]]

    def __str__(self) -> str:
        return f"KI-Aufruf {self.number}"


class EditSuggestion(models.Model):
    """Unveränderlicher Zwischenstand je Dialogrunde, getrennt von Releases."""

    run = models.ForeignKey(EditRun, on_delete=models.CASCADE, related_name="suggestions")
    turn = models.UUIDField(unique=True)
    created = models.DateTimeField(auto_now_add=True)
    changes = models.JSONField()
    diff = models.TextField()
    summary = models.TextField()

    def __str__(self) -> str:
        return f"Vorschlag #{self.pk}"


class EditReview(models.Model):
    proposal_failed = models.BooleanField(default=False)
    suggestion = models.OneToOneField(
        EditSuggestion, on_delete=models.CASCADE, related_name="review"
    )
    started = models.DateTimeField(null=True)
    finished = models.DateTimeField(null=True)
    error = models.CharField(max_length=300, blank=True)
    pages = models.PositiveIntegerField(default=0)
    digest = models.CharField(max_length=64, blank=True, default="")

    def __str__(self) -> str:
        return f"Browserprüfung #{self.pk}"


class EditShot(models.Model):
    review = models.ForeignKey(EditReview, on_delete=models.CASCADE, related_name="shots")
    url = models.TextField()
    device = models.CharField(max_length=10)
    unexpected = models.BooleanField()
    issues = models.JSONField(default=list)
    structure = models.JSONField(default=dict)
    pixels = models.PositiveIntegerField(default=0)
    before = models.BinaryField(null=True)
    after = models.BinaryField()
    difference = models.BinaryField(null=True)

    def __str__(self) -> str:
        return f"{self.url} · {self.device}"


class Publication(models.Model):
    """Freigabeprotokoll bleibt nach dem Verwerfen des Dialogs erhalten."""

    class State(models.TextChoices):
        QUEUED = "queued", "Übernahme eingereiht"
        RUNNING = "running", "Wird übernommen"
        OPEN = "open", "Wartet auf automatische Prüfungen"
        FAILED = "failed", "Nicht übernommen"
        MERGED = "merged", "Übernommen"

    review = models.OneToOneField(EditReview, null=True, on_delete=models.SET_NULL)
    domain = models.ForeignKey(Domain, on_delete=models.CASCADE)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    turn = models.UUIDField(unique=True)
    created = models.DateTimeField(auto_now_add=True)
    started = models.DateTimeField(null=True)
    state = models.CharField(max_length=16, choices=State.choices, default=State.QUEUED)
    base = models.CharField(max_length=40)
    digest = models.CharField(max_length=64)
    head = models.CharField(max_length=40, blank=True)
    number = models.PositiveIntegerField(default=0)
    merged = models.CharField(max_length=40, blank=True)
    error = models.CharField(max_length=300, blank=True)
    # Nächster Übernahmeversuch und Ende des automatischen Wartens.
    next_try = models.DateTimeField(null=True)
    until = models.DateTimeField(null=True)
    # Nach einem Fehler beim Einreichen kann der alte Branch schon bestehen.
    attempt = models.PositiveSmallIntegerField(default=1)

    def __str__(self) -> str:
        return f"{self.domain} · {self.get_state_display()}"

    @property
    def waiting(self) -> bool:
        return self.state == self.State.OPEN and self.next_try is not None

    @property
    def branch(self) -> str:
        return f"statichub/edit-{self.turn}" + (f"-{self.attempt}" if self.attempt > 1 else "")

    @property
    def retry(self) -> str:
        """Aktion, mit der sich die Übernahme von Hand wiederholen lässt."""
        if self.state == self.State.OPEN and not self.waiting:
            return "merge"
        return "publish" if self.state == self.State.FAILED and not self.number else ""

    @property
    def busy(self) -> bool:
        return self.state in {self.State.QUEUED, self.State.RUNNING}
