"""Anmeldeversuche, kurzlebig und ohne Klartext."""

from django.db import models


class LoginAttempt(models.Model):
    """Ein noch nicht erfolgreicher Anmeldeversuch. Name und Adresse nur als Schlüssel-Hash."""

    account = models.CharField(max_length=64)
    # Leer, wenn die Adresse nicht öffentlich ist und damit mehrere Besucher meinen kann.
    client = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = (
            models.Index(fields=["account", "created_at"]),
            models.Index(fields=["client", "created_at"]),
        )

    def __str__(self) -> str:
        return f"Anmeldeversuch {self.pk}"
