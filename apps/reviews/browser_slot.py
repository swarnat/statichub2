"""Ein gemeinsamer Browser für Release- und Editor-Vergleiche."""

from collections.abc import Callable
from functools import wraps

from django.db import connection

# Fester Schlüssel je PostgreSQL-Datenbank für den seriellen Browserdienst.
BROWSER_LOCK = 0x5354485542425257


def with_browser_slot[**P](run: Callable[P, bool]) -> Callable[P, bool]:
    """Reserviert den Browser vor der Jobübernahme, ohne eine Transaktion offen zu halten."""

    @wraps(run)
    def guarded(*args: P.args, **kwargs: P.kwargs) -> bool:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [BROWSER_LOCK])
            if not cursor.fetchone()[0]:
                return False
        try:
            return run(*args, **kwargs)
        finally:
            # Beim Abbruch des Prozesses gibt PostgreSQL die Sitzungssperre selbst frei.
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [BROWSER_LOCK])

    return guarded
