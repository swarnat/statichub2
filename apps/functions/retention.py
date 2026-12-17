"""Aufbewahrung: Aufrufprotokolle und zugestellte Nachrichten werden begrenzt gehalten.

Mail-Jobs enthalten die Formulareingaben (personenbezogene Daten). Erledigte Jobs werden
deshalb nach der Frist gelöscht. Wartende, laufende und unklare Jobs bleiben, bis sich
jemand darum gekümmert hat.
"""

from datetime import timedelta

from django.utils import timezone

from .models import FunctionExecution, MailJob

_FINISHED = (MailJob.Status.SENT, MailJob.Status.FAILED, MailJob.Status.SIMULATED)


def purge(days: int) -> dict[str, int]:
    """Löscht Protokolle und erledigte Mail-Jobs, die älter als `days` Tage sind."""
    limit = timezone.now() - timedelta(days=days)
    executions, _ = FunctionExecution.objects.filter(created_at__lt=limit).delete()
    jobs, _ = MailJob.objects.filter(status__in=_FINISHED, created_at__lt=limit).delete()
    return {"executions": executions, "mail_jobs": jobs}
