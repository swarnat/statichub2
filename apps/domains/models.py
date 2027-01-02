"""Domainmodell, Mitgliedschaften und Deploy-Tokens."""

import hashlib
import secrets
import uuid
from typing import ClassVar, Self

from django.conf import settings
from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone

from .access import hash_password
from .hostnames import validate_production_hostname

_DRAFT_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
_DRAFT_LABEL_LENGTH = 6
_DRAFT_PREFIX = "d-"
_LIVE_PREFIX = "l-"
_PLAINTEXT_PREFIX = "sh_"
_TOKEN_LOOKUP_LENGTH = 11


def generate_draft_label() -> str:
    """Zufälliges Label für die feste Draft-Subdomain, z. B. `d-k7m4qx`."""
    suffix = "".join(secrets.choice(_DRAFT_ALPHABET) for _ in range(_DRAFT_LABEL_LENGTH))
    return f"{_DRAFT_PREFIX}{suffix}"


def draft_label_of(label: str) -> str:
    """Draft-Label zum Label einer Live-Vorschau, sonst leer."""
    if not label.startswith(_LIVE_PREFIX):
        return ""
    return _DRAFT_PREFIX + label.removeprefix(_LIVE_PREFIX)


def hash_token(plaintext: str) -> str:
    """SHA-256 reicht, weil Tokens zufällig mit hoher Entropie erzeugt werden."""
    return hashlib.sha256(plaintext.encode()).hexdigest()


class Domain(models.Model):
    """Eine konfigurierte Produktionsdomain, zugleich das Deployment-Ziel."""

    class Mode(models.TextChoices):
        DIRECT = "direct", "Direktmodus"
        APPROVAL = "approval", "Freigabemodus"

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    hostname = models.CharField(max_length=253, unique=True)
    mode = models.CharField(max_length=16, choices=Mode.choices, default=Mode.DIRECT)
    draft_label = models.CharField(
        max_length=16, unique=True, default=generate_draft_label, editable=False
    )
    # Geht in das abgeleitete Vorschaupasswort ein. Erhöhen macht das bisherige ungültig.
    preview_password_version = models.PositiveIntegerField(default=1, editable=False)
    loglynx_enabled = models.BooleanField(default=False)
    # Aus, solange die Domain noch auf einen anderen Server zeigt. Jede Anfrage schlüge sonst
    # fehl und zählte gegen die Limits der Zertifizierungsstelle.
    certificate_enabled = models.BooleanField("Zertifikat anfordern", default=True)
    # Zugangsdaten bleiben beim Ausschalten erhalten. Das Passwort steht nur als Hash hier.
    access_enabled = models.BooleanField("Live-Website mit Passwort schützen", default=False)
    access_username = models.CharField("Benutzername", max_length=64, blank=True)
    access_password_hash = models.CharField(max_length=60, blank=True, editable=False)
    live_revision = models.ForeignKey(
        "releases.Revision", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    draft_revision = models.ForeignKey(
        "releases.Revision", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["hostname"]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # Ein Schutz ohne Zugangsdaten ließe die Website offen.
            models.CheckConstraint(
                condition=models.Q(access_enabled=False)
                | models.Q(("access_password_hash__gt", ""), ("access_username__gt", "")),
                name="access_needs_credentials",
            )
        ]

    def __str__(self) -> str:
        return self.hostname

    def save(self, *args: object, **kwargs: object) -> None:
        """Speichert nur validierte, normalisierte Hostnamen."""
        self.hostname = validate_production_hostname(self.hostname)
        super().save(*args, **kwargs)  # type: ignore[arg-type]

    @property
    def draft_hostname(self) -> str:
        """Feste Draft-Adresse dieser Domain."""
        return f"{self.draft_label}.{settings.PREVIEW_BASE_DOMAIN}"

    @property
    def live_preview_hostname(self) -> str:
        """Feste Adresse des Live-Stands, auch wenn die Domain noch auf einen anderen Host zeigt."""
        label = _LIVE_PREFIX + self.draft_label.removeprefix(_DRAFT_PREFIX)
        return f"{label}.{settings.PREVIEW_BASE_DOMAIN}"

    @property
    def own_hostnames(self) -> set[str]:
        """Alle Adressen, unter denen diese Website ausgeliefert wird."""
        return {self.hostname, self.draft_hostname, self.live_preview_hostname}

    def set_access_password(self, password: str) -> None:
        self.access_password_hash = hash_password(password)

    def clean(self) -> None:
        """Normalisiert den Hostnamen und prüft reservierte Hosts."""
        self.hostname = validate_production_hostname(self.hostname)


class DomainMembership(models.Model):
    """Rechte eines Benutzers an genau einer Domain."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="domain_memberships"
    )
    domain = models.ForeignKey(Domain, on_delete=models.CASCADE, related_name="memberships")
    can_review = models.BooleanField("Release-Prüfung und Freigabe", default=False)
    can_edit_source = models.BooleanField("Website-Quellen bearbeiten", default=False)
    can_publish_source = models.BooleanField("Ins Quellrepository übernehmen", default=False)
    can_view_stats = models.BooleanField("Statistik", default=False)
    can_configure_functions = models.BooleanField("Funktionskonfiguration", default=False)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["user", "domain"], name="unique_member_per_domain")
        ]

    def __str__(self) -> str:
        return f"{self.user} @ {self.domain}"


class DeployToken(models.Model):
    """Upload-Token für genau eine Domain. Der Klartext wird nie gespeichert."""

    domain = models.ForeignKey(Domain, on_delete=models.CASCADE, related_name="tokens")
    name = models.CharField(max_length=100)
    lookup_prefix = models.CharField(max_length=16, editable=False)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"{self.name} ({self.lookup_prefix}…)"

    @property
    def is_active(self) -> bool:
        """Ein Token gilt, solange es nicht widerrufen wurde."""
        return self.revoked_at is None

    @classmethod
    def issue(cls, domain: Domain, name: str, created_by: User | None = None) -> tuple[Self, str]:
        """Erzeugt ein Token. Der Klartext wird nur hier zurückgegeben."""
        plaintext = _PLAINTEXT_PREFIX + secrets.token_urlsafe(32)
        token = cls.objects.create(
            domain=domain,
            name=name,
            lookup_prefix=plaintext[:_TOKEN_LOOKUP_LENGTH],
            token_hash=hash_token(plaintext),
            created_by=created_by,
        )
        return token, plaintext

    @classmethod
    def authenticate(cls, plaintext: str) -> Self | None:
        """Findet ein aktives Token zum Klartext oder `None`."""
        token = (
            cls.objects.select_related("domain")
            .filter(token_hash=hash_token(plaintext), revoked_at__isnull=True)
            .first()
        )
        if token is not None:
            cls.objects.filter(pk=token.pk).update(last_used_at=timezone.now())
        return token

    def revoke(self) -> None:
        """Widerruft das Token. Wiederholtes Widerrufen ändert nichts."""
        if self.revoked_at is None:
            self.revoked_at = timezone.now()
            self.save(update_fields=["revoked_at"])

    def rotate(self, created_by: User | None = None) -> tuple[Self, str]:
        """Stellt ein neues Token gleichen Namens aus und widerruft dieses."""
        new_token, plaintext = type(self).issue(self.domain, self.name, created_by)
        self.revoke()
        return new_token, plaintext
