"""Git-Leseprüfungen einreihen. Ohne Worker-Abhängigkeiten, auch für Admin und Portal."""

from django.db import transaction
from django.db.models import QuerySet

from .models import RepositoryCheck, SourceRepository


@transaction.atomic
def enqueue_checks(repositories: QuerySet[SourceRepository], *, analyze: bool = False) -> int:
    selected = list(repositories.select_for_update(of=("self",)).order_by("pk"))
    RepositoryCheck.objects.filter(repository__in=selected).delete()
    RepositoryCheck.objects.bulk_create(
        [RepositoryCheck(repository=repo, analyze=analyze) for repo in selected]
    )
    return len(selected)


def refresh(domain_id: int, stale: str) -> None:
    """Seitenliste nach einer Übernahme oder einem fremden Commit selbst erneuern.

    Nur wenn sie noch den überholten Stand zeigt. Sonst läuft die Prüfung schon oder ist fertig.
    """
    enqueue_checks(SourceRepository.objects.filter(domain_id=domain_id, probe__commit=stale))
