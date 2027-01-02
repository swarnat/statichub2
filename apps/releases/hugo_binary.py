"""Aufruf des festen Hugo-Programms, gemeinsam für den KI-Editor und die Veröffentlichung."""

import logging
import os
import subprocess  # nosec B404 - ausschließlich festes Hugo-Binary ohne Shell
from pathlib import Path
from tempfile import TemporaryFile
from typing import IO

logger = logging.getLogger(__name__)

# Gleich mit deploy/install-hugo.sh, ein Test vergleicht beide.
VERSION = "0.152.2"
BINARY = "/usr/local/bin/hugo"
MAX_LOG = 8192
MAX_REASON = 400


def _log_output(root: Path, errors: IO[bytes], output: bytes) -> str:
    """Letzte Hugo-Meldungen ins Docker-Log, ohne Steuerzeichen und temporäre Pfade.

    Warnungen stehen auf stderr, den eigentlichen Abbruchgrund schreibt Hugo auf stdout.
    Liefert diesen Grund.
    """
    errors.seek(max(0, errors.seek(0, os.SEEK_END) - MAX_LOG))
    text = errors.read() + b"\n" + output[-MAX_LOG:]
    reason = ""
    for line in text.decode("utf-8", "replace").replace(f"{root}/", "").splitlines():
        message = "".join(c for c in line if c.isprintable()).strip()
        if message:
            logger.error("hugo: %s", message)
            if message.lower().startswith("error"):
                reason = message[:MAX_REASON]
    return reason


def invoke(
    root: Path, args: list[str], *, binary: str, timeout: float, env: dict[str, str] | None = None
) -> bytes:
    """Startet Hugo in `root/src`. Ein Fehler trägt den Abbruchgrund als Notiz."""
    with TemporaryFile(dir=root) as errors:
        try:
            result = subprocess.run(  # nosec B603  # noqa: S603 - festes Binary und feste Argumente
                [binary, *args],
                cwd=root / "src",
                check=True,
                timeout=timeout,
                env={
                    "HOME": str(root),
                    "PATH": "/nonexistent",
                    "TMPDIR": str(root),
                    "GOMAXPROCS": "2",
                    "HUGO_SECURITY_EXEC_ALLOW": "none",
                    "HUGO_SECURITY_HTTP_URLS": "none",
                    "HUGO_SECURITY_FUNCS_GETENV": "none",
                    **(env or {}),
                },
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=errors,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            exc.add_note(_log_output(root, errors, exc.output or b""))
            raise
    return result.stdout
