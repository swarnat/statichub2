"""Gastzugänge für die Draft-Vorschau."""

from typing import ClassVar

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.domains.models import Domain
from apps.releases.models import Revision


class ShareLink(models.Model):
    """Zeitlich begrenzter, widerrufbarer Gastzugang auf genau eine Draft-Revision."""

    domain = models.ForeignKey(Domain, on_delete=models.PROTECT, related_name="share_links")
    revision = models.ForeignKey(Revision, on_delete=models.PROTECT, related_name="share_links")
    label = models.CharField(max_length=100)
    lookup_prefix = models.CharField(max_length=16, editable=False)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.label} ({self.domain})"

    def status(self) -> str:
        """`ok`, `revoked`, `expired` oder `superseded` (Draft wurde ersetzt oder entfernt)."""
        if self.revoked_at is not None:
            return "revoked"
        if self.expires_at <= timezone.now():
            return "expired"
        if self.domain.draft_revision_id != self.revision_id:
            return "superseded"
        return "ok"
