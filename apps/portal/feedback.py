"""Fehlgeschlagene Aktionen dem Benutzer melden und ins Docker-Log schreiben."""

import logging

from django.contrib import messages
from django.http import HttpRequest

from config.errorlog import log_failure

logger = logging.getLogger(__name__)


def log_action(request: HttpRequest, exc: Exception) -> None:
    log_failure(logger, exc, "Aktion %s fehlgeschlagen", request.path, level=logging.WARNING)


def report(request: HttpRequest, exc: Exception, text: str = "") -> None:
    log_action(request, exc)
    messages.error(request, text or str(exc))
