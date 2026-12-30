"""Fehlerbeschreibungen für das Docker-Log, ohne Nutzdaten und Secrets."""

import logging
import subprocess  # nosec B404 - nur Ausnahmetypen, kein Aufruf
from pathlib import Path

_LIMIT = 500


def _message(exc: BaseException) -> str:
    """Nur eigene Meldungen und Systemfehler im Wortlaut. Fremde Texte können Eingaben enthalten."""
    if type(exc).__module__.startswith("apps."):
        return " ".join(str(exc).split())[:_LIMIT]
    if isinstance(exc, subprocess.TimeoutExpired):
        return f"Zeitlimit {exc.timeout:g} s"
    if isinstance(exc, subprocess.CalledProcessError):
        return f"Exit-Code {exc.returncode}"
    if isinstance(exc, OSError) and exc.strerror:
        return str(exc.strerror)[:_LIMIT]
    return ""


def _place(exc: BaseException) -> str:
    trace = exc.__traceback__
    if trace is None:
        return ""
    while trace.tb_next:
        trace = trace.tb_next
    return f" ({Path(trace.tb_frame.f_code.co_filename).name}:{trace.tb_lineno})"


def describe(exc: BaseException) -> str:
    """Fehlertyp, Meldung und Codestelle samt Ursachen, auch bei `raise ... from None`."""
    parts: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        message = _message(current)
        parts.append(type(current).__name__ + (f": {message}" if message else "") + _place(current))
        current = current.__cause__ or current.__context__
    return " <- ".join(parts)


def log_failure(
    logger: logging.Logger, exc: BaseException, text: str, *args: object, level: int = logging.ERROR
) -> None:
    """Fehlschlag ohne Traceback melden, denn dessen Texte könnten Eingaben enthalten."""
    logger.log(level, "%s: %s", text % args, describe(exc))


def configure() -> None:
    """Log-Ausgabe für die isolierten Dienste, die ohne Django-Einstellungen starten."""
    logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)s %(name)s: %(message)s")
