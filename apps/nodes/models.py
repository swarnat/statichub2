"""Zugänge und gemeldeter Stand der Auslieferungsknoten."""

import secrets
from datetime import timedelta
from typing import ClassVar, Self

from django.conf import settings
from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone

from apps.domains.models import hash_token

_PREFIX = "shn_"
_LOOKUP_LENGTH = 12
_SEEN_INTERVAL = timedelta(seconds=15)
_OFFLINE_AFTER = timedelta(seconds=90)
PROBLEM_LENGTH = 1000


class Node(models.Model):
    """Ein Knoten. Das Token wird nur gehasht gespeichert."""

    name = models.CharField(max_length=100)
    lookup_prefix = models.CharField(max_length=16, editable=False)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    # Kennung des zuletzt ausgelieferten und des zuletzt übernommenen Sollzustands.
    offered_state = models.CharField(max_length=64, blank=True)
    applied_state = models.CharField(max_length=64, blank=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    problem = models.CharField(max_length=PROBLEM_LENGTH, blank=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["name", "pk"]

    def __str__(self) -> str:
        return f"{self.name} ({self.lookup_prefix}…)"

    @classmethod
    def issue(cls, name: str, created_by: User | None = None) -> tuple[Self, str]:
        """Legt einen Knoten an. Der Klartext des Tokens wird nur hier zurückgegeben."""
        plaintext = _PREFIX + secrets.token_urlsafe(32)
        node = cls.objects.create(
            name=name,
            lookup_prefix=plaintext[:_LOOKUP_LENGTH],
            token_hash=hash_token(plaintext),
            created_by=created_by,
        )
        return node, plaintext

    @classmethod
    def authenticate(cls, plaintext: str) -> Self | None:
        if not plaintext:
            return None
        return cls.objects.filter(token_hash=hash_token(plaintext), revoked_at__isnull=True).first()

    def revoke(self) -> None:
        if self.revoked_at is None:
            self.revoked_at = timezone.now()
            self.save(update_fields=["revoked_at"])

    def seen(self, state: str) -> None:
        """Merkt Kontakt und angebotenen Stand. Bei jeder Abfrage zu schreiben wäre unnötig."""
        now = timezone.now()
        fresh = self.last_seen_at is not None and now - self.last_seen_at < _SEEN_INTERVAL
        if fresh and self.offered_state == state:
            return
        self.last_seen_at, self.offered_state = now, state
        self.save(update_fields=["last_seen_at", "offered_state"])

    def report(self, state: str, problem: str) -> None:
        self.problem = problem[:PROBLEM_LENGTH]
        self.last_seen_at = timezone.now()
        fields = ["problem", "last_seen_at"]
        if not problem:
            self.applied_state, self.applied_at = state, self.last_seen_at
            fields += ["applied_state", "applied_at"]
        self.save(update_fields=fields)

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None

    @property
    def status(self) -> str:
        """Kennung für die Anzeige im Portal."""
        if self.revoked_at:
            return "revoked"
        if self.last_seen_at is None:
            return "new"
        if timezone.now() - self.last_seen_at > _OFFLINE_AFTER:
            return "offline"
        if self.problem:
            return "problem"
        return "current" if self.applied_state == self.offered_state else "syncing"
