"""Datenmodell der dynamischen Funktionen."""

import uuid
from typing import ClassVar

from django.conf import settings
from django.db import models

from apps.domains.models import Domain


class Environment(models.TextChoices):
    PRODUCTION = "production", "Produktion"
    PREVIEW = "preview", "Vorschau"


class Secret(models.Model):
    """Verschlüsselter Wert pro Domain und Umgebung. Der Klartext wird nie angezeigt."""

    domain = models.ForeignKey(Domain, on_delete=models.CASCADE, related_name="secrets")
    environment = models.CharField(
        max_length=16, choices=Environment.choices, default=Environment.PRODUCTION
    )
    name = models.CharField(max_length=40)
    ciphertext = models.TextField()
    enabled = models.BooleanField(default=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["domain", "environment", "name"], name="unique_secret_per_env"
            )
        ]

    def __str__(self) -> str:
        return f"{self.domain} {self.environment}/{self.name}"  # kein Wert


class SMTPProvider(models.Model):
    domain = models.ForeignKey(Domain, on_delete=models.CASCADE, related_name="smtp_providers")
    name = models.CharField(max_length=40)
    ciphertext = models.TextField()
    enabled = models.BooleanField(default=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["domain", "name"], name="unique_smtp_provider")
        ]

    def __str__(self) -> str:
        return self.name


class DeliveryProfile(models.Model):
    """Zustellprofil für E-Mail: Absender und Empfänger stehen nie im Request."""

    domain = models.ForeignKey(Domain, on_delete=models.CASCADE, related_name="delivery_profiles")
    name = models.CharField(max_length=40)
    provider = models.ForeignKey(SMTPProvider, on_delete=models.RESTRICT, null=True, blank=True)
    sender = models.EmailField()
    recipients = models.JSONField(default=list)
    enabled = models.BooleanField(default=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["domain", "name"], name="unique_profile_name")
        ]

    def __str__(self) -> str:
        return f"{self.domain} Profil {self.name}"


class FunctionEndpoint(models.Model):
    """Konfigurierter Endpunkt. Wirksam wird er erst über die Revision (Snapshot)."""

    class Access(models.TextChoices):
        SAME_ORIGIN = "same_origin", "Nur von der eigenen Website"
        PUBLIC = "public", "Öffentlich"

    domain = models.ForeignKey(Domain, on_delete=models.CASCADE, related_name="endpoints")
    method = models.CharField(max_length=6)
    path = models.CharField(max_length=200)
    function = models.CharField(max_length=60)
    config = models.JSONField(default=dict)
    access = models.CharField(max_length=16, choices=Access.choices, default=Access.SAME_ORIGIN)
    rate_limit_per_minute = models.PositiveIntegerField(default=10)
    max_body_bytes = models.PositiveIntegerField(default=65536)
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["path", "method"]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["domain", "method", "path"], name="unique_endpoint")
        ]

    def __str__(self) -> str:
        return f"{self.method} {self.path}"


class FunctionExecution(models.Model):
    """Audit und Protokoll jedes Aufrufs, zugleich Grundlage des Rate-Limits."""

    execution_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    domain = models.ForeignKey(Domain, on_delete=models.CASCADE, related_name="executions")
    revision_uuid = models.UUIDField(null=True, blank=True)
    environment = models.CharField(max_length=16, choices=Environment.choices)
    method = models.CharField(max_length=6)
    path = models.CharField(max_length=200)
    function = models.CharField(max_length=60, blank=True)
    status_code = models.PositiveSmallIntegerField()
    outcome = models.CharField(max_length=24)
    detail = models.CharField(max_length=300, blank=True)
    client_hash = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["domain", "path", "client_hash", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.method} {self.path} -> {self.status_code}"


class MailJob(models.Model):
    """Hintergrundjob für `send_mail.v1` mit unterscheidbaren Endzuständen."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Wartet"
        RUNNING = "running", "Läuft"
        SENT = "sent", "Gesendet"
        FAILED = "failed", "Eindeutig fehlgeschlagen"
        UNKNOWN = "unknown", "Ausgang unklar"
        SIMULATED = "simulated", "Simuliert"

    execution_id = models.UUIDField(unique=True)
    domain = models.ForeignKey(Domain, on_delete=models.CASCADE, related_name="mail_jobs")
    environment = models.CharField(max_length=16, choices=Environment.choices)
    path = models.CharField(max_length=200)
    # NULL erlaubt mehrere Jobs ohne Schlüssel unter dem Unique-Constraint.
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)  # noqa: DJ001  # NOSONAR
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.QUEUED)
    message = models.JSONField(default=dict)
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=300, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["domain", "path", "idempotency_key"],
                condition=models.Q(idempotency_key__isnull=False),
                name="unique_mail_idempotency",
            )
        ]

    def __str__(self) -> str:
        return f"Mail {self.execution_id} ({self.status})"


class FunctionAudit(models.Model):
    """Wer hat wann welche Funktionskonfiguration geändert. Ohne Secret-Werte."""

    domain = models.ForeignKey(Domain, on_delete=models.CASCADE, related_name="function_audit")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    action = models.CharField(max_length=40)
    target = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.action} {self.target}"
