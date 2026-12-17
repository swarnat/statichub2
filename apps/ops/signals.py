"""Hält die Caddy-Konfiguration aktuell, wenn sich Domains ändern."""

import logging
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from apps.domains.models import Domain

from . import caddy

logger = logging.getLogger(__name__)


def _sync_after_commit() -> None:
    try:
        caddy.sync()
    except caddy.CaddyError:
        logger.exception("Caddy-Konfiguration konnte nicht übernommen werden")


@receiver([post_save, post_delete], sender=Domain)
def domain_changed(sender: type[Domain], **_kwargs: Any) -> None:  # noqa: ARG001
    """Nur Hostname und LogLynx-Schalter wirken auf Caddy. Deployments lösen nichts aus."""
    if settings.CADDY_AUTO_SYNC:
        transaction.on_commit(_sync_after_commit)
