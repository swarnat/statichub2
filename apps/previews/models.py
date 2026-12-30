"""Gastzugänge für die Draft-Vorschau."""

from typing import ClassVar

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.domains.models import Domain


class ShareLink(models.Model):
    """Widerrufbarer Gastzugang zur Draft-Adresse einer Domain, unabhängig von der Revision."""

    domain = models.ForeignKey(Domain, on_delete=models.PROTECT, related_name="share_links")
    label = models.CharField(max_length=100)
    lookup_prefix = models.CharField(max_length=16, editable=False)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    # Leer bedeutet unbefristet, gültig bis zum Widerruf.
    expires_at = models.DateTimeField(null=True, blank=True)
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
        """`ok`, `revoked` oder `expired`."""
        if self.revoked_at is not None:
            return "revoked"
        if self.expires_at is not None and self.expires_at <= timezone.now():
            return "expired"
        return "ok"
