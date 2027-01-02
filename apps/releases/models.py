"""Revisionen und Audit-Ereignisse."""

import uuid
from typing import Any, ClassVar

from django.conf import settings
from django.db import models

from apps.domains.models import DeployToken, Domain


class ImmutableRevisionError(Exception):
    """Revisionen werden nach dem Anlegen nie verändert."""


class Revision(models.Model):
    """Unveränderliche, angenommene Revision einer Domain."""

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    domain = models.ForeignKey(Domain, on_delete=models.PROTECT, related_name="revisions")
    number = models.PositiveIntegerField()
    artifact_hash = models.CharField(max_length=64, db_index=True)
    context_hashes = models.JSONField(default=dict, blank=True)
    source_data = models.JSONField(default=dict, blank=True)
    source_ids = models.JSONField(default=dict, blank=True)
    configured_from = models.ForeignKey(
        "self", null=True, on_delete=models.PROTECT, related_name="+"
    )
    refreshed_from = models.ForeignKey("self", null=True, on_delete=models.PROTECT)
    renderer_version = models.CharField(max_length=64, blank=True)
    input_hash = models.CharField(max_length=64, blank=True)
    archive_sha256 = models.CharField(max_length=64)
    git_commit = models.CharField(max_length=64, blank=True)
    pipeline_ref = models.CharField(max_length=255, blank=True)
    # NULL erlaubt mehrere Revisionen ohne Schlüssel unter dem Unique-Constraint.
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)  # noqa: DJ001  # NOSONAR
    file_count = models.PositiveIntegerField()
    total_bytes = models.PositiveBigIntegerField()
    config_snapshot = models.JSONField(default=dict, blank=True)
    uploaded_by_token = models.ForeignKey(
        DeployToken, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["domain", "-number"]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["domain", "number"], name="unique_revision_number"),
            models.UniqueConstraint(
                fields=["domain", "idempotency_key"],
                condition=models.Q(idempotency_key__isnull=False),
                name="unique_idempotency_key_per_domain",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.domain} #{self.number}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise ImmutableRevisionError("Revisionen sind unveränderlich.")
        super().save(*args, **kwargs)

    def delete(self, *_args: Any, **_kwargs: Any) -> tuple[int, dict[str, int]]:
        raise ImmutableRevisionError("Revisionen werden nie gelöscht.")


class ReleaseEvent(models.Model):
    """Audit-Eintrag zu Veröffentlichungen, Rollbacks und Wiederherstellungen."""

    class Action(models.TextChoices):
        UPLOAD_LIVE = "upload_live", "Upload live geschaltet"
        UPLOAD_DRAFT = "upload_draft", "Upload als Entwurf bereitgestellt"
        CONFIG_LIVE = "config_live", "Funktionskonfiguration live geschaltet"
        CONFIG_DRAFT = "config_draft", "Funktionskonfiguration als Entwurf übernommen"
        ROLLBACK = "rollback", "Rollback"
        RECOVERED = "recovered", "Live-Stand aus Zeiger wiederhergestellt"
        REPAIRED = "repaired", "Live-Zeiger aus Datenbank wiederhergestellt"
        APPROVED = "approved", "Entwurf freigegeben"
        DISCARDED = "discarded", "Entwurf verworfen"

    domain = models.ForeignKey(Domain, on_delete=models.PROTECT, related_name="release_events")
    action = models.CharField(max_length=32, choices=Action.choices)
    revision = models.ForeignKey(
        Revision, null=True, on_delete=models.PROTECT, related_name="events"
    )
    previous_revision = models.ForeignKey(
        Revision, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    actor_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    actor_token = models.ForeignKey(
        DeployToken, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    detail = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.domain}: {self.action}"


class RevisionReport(models.Model):
    """Beim Upload ermittelte Hinweise: Canonical-URLs, eigene Links, externe Abhängigkeiten."""

    revision = models.OneToOneField(Revision, on_delete=models.PROTECT, related_name="report")
    data = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"Bericht zu {self.revision}"


class DeploymentJob(models.Model):
    """Dauerhafte Warteschlange. Der Token bleibt als Fremdschlüssel erhalten."""

    uuid = models.UUIDField(default=uuid.uuid4, unique=True)
    token = models.ForeignKey(DeployToken, on_delete=models.PROTECT)
    digest = models.CharField(max_length=64)
    meta = models.JSONField()
    mode = models.CharField(max_length=16)
    state = models.CharField(max_length=20, default="queued", db_index=True)
    # Leer für den Deployment-Worker, `hugo` nach der Übergabe an den Hugo-Worker.
    queue = models.CharField(max_length=12, blank=True, default="")
    result = models.JSONField(default=dict)
    # Begonnene Verarbeitungen. Steigt über eins, wenn der Worker dabei abbricht.
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.uuid} ({self.state})"


class DataSchedule(models.Model):
    domain = models.OneToOneField(Domain, on_delete=models.CASCADE)
    automatic = models.BooleanField(default=False)
    pending = models.BooleanField(default=False)
    paused = models.BooleanField(default=False)
    generation = models.UUIDField(default=uuid.uuid4)
    lease_until = models.DateTimeField(null=True)
    # Täglicher Neubau, nur solange ein Hugo-Projekt live ist.
    rebuild_at = models.DateTimeField(null=True, db_index=True)
    rebuild_error = models.CharField(max_length=500, blank=True, default="")

    def __str__(self) -> str:
        return str(self.domain)


class DataSource(models.Model):
    domain = models.ForeignKey(Domain, on_delete=models.CASCADE, related_name="data_sources")
    name = models.CharField(max_length=64)
    digest = models.CharField(max_length=64)
    config = models.JSONField()
    approved = models.BooleanField(default=False)
    paused = models.BooleanField(default=False)
    active = models.BooleanField(default=False)
    next_run = models.DateTimeField(null=True, db_index=True)
    success = models.DateTimeField(null=True)
    failures = models.PositiveIntegerField(default=0)
    # Zeitpunkt einer abgelehnten Anmeldung. Bis das Secret sich ändert, folgt kein Versuch.
    rejected_at = models.DateTimeField(null=True)
    history = models.JSONField(default=list)
    values = models.JSONField(null=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["domain", "name", "digest"], name="domain_source_definition"
            )
        ]

    def __str__(self) -> str:
        return self.name
