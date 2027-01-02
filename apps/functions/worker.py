"""Hintergrundjobs der Funktionen (E-Mail-Zustellung)."""

import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from config.errorlog import log_failure

from . import mailer
from .models import MailJob

logger = logging.getLogger(__name__)


def recover_stale_jobs() -> int:
    """Ein abgestürzter Worker lässt Jobs in `running`. Der Ausgang ist dann unklar.

    Sie werden bewusst nicht erneut gesendet, sondern als `unknown` markiert.
    """
    limit = timezone.now() - timedelta(seconds=settings.FUNCTIONS_JOB_STALE_SECONDS)
    count = MailJob.objects.filter(status=MailJob.Status.RUNNING, heartbeat_at__lt=limit).update(
        status=MailJob.Status.UNKNOWN,
        error="Der Worker brach während der Zustellung ab, der Ausgang ist unklar.",
        finished_at=timezone.now(),
    )
    if count:
        logger.error("%s Mailjob(s) während der Zustellung abgebrochen, Ausgang unklar", count)
    return count


def claim_next() -> MailJob | None:
    with transaction.atomic():
        job = (
            MailJob.objects.select_for_update(skip_locked=True)
            .filter(status=MailJob.Status.QUEUED, environment="production")
            .order_by("created_at")
            .first()
        )
        if job is None:
            return None
        job.status = MailJob.Status.RUNNING
        job.attempts += 1
        job.heartbeat_at = timezone.now()
        job.save(update_fields=["status", "attempts", "heartbeat_at"])
        return job


def run_next_job() -> bool:
    """Arbeitet einen Job ab. Die Datenbank ist während des SMTP-Aufrufs nicht gesperrt."""
    recover_stale_jobs()
    job = claim_next()
    if job is None:
        return False
    try:
        result = mailer.deliver(job.message, str(job.execution_id), job.domain_id)
    except Exception as exc:
        # Ein einzelner Job darf den Worker nicht beenden. Ob gesendet wurde, ist hier offen.
        log_failure(logger, exc, "Mailjob %s unerwartet abgebrochen", job.execution_id)
        result = mailer.DeliveryResult(mailer.UNKNOWN, "Unerwarteter Fehler bei der Zustellung.")
    if result.state == mailer.SENT:
        job.status = MailJob.Status.SENT
    elif result.state == mailer.FAILED:
        job.status = MailJob.Status.FAILED
    elif result.state == mailer.UNKNOWN:
        job.status = MailJob.Status.UNKNOWN
    elif job.attempts < settings.FUNCTIONS_MAIL_MAX_ATTEMPTS:
        job.status = MailJob.Status.QUEUED  # nachweislich nicht gesendet: Wiederholung ist sicher
    else:
        job.status = MailJob.Status.FAILED
    job.error = result.error[:300]
    if job.status != MailJob.Status.QUEUED:
        job.finished_at = timezone.now()
    job.save(update_fields=["status", "error", "finished_at"])
    if job.error:
        logger.error("Mailjob %s: %s, %s", job.execution_id, job.status, job.error)
    else:
        logger.info("Mailjob %s: %s", job.execution_id, job.status)
    return True
