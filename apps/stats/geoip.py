"""Lädt die freie Länderdatenbank von DB-IP für LogLynx. Eigener Dienst ohne Datenbankzugang.

Läuft bei jedem Start des Stacks vor LogLynx. Schlägt der Download fehl, startet LogLynx
trotzdem und verwendet die vorhandene Datei, sonst fehlt nur die Auswertung nach Ländern.
"""

import gzip
import io
import logging
import time
import urllib.error
import urllib.request
import zlib
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from pathlib import Path

from config.errorlog import log_failure

logger = logging.getLogger(__name__)
# Volume, das LogLynx nur lesend einbindet.
TARGET = Path("/var/lib/geoip/country.mmdb")
_URL = "https://download.db-ip.com/free/dbip-country-lite-{:%Y-%m}.mmdb.gz"
_MAX_AGE = 30 * 24 * 60 * 60
_MAX_BYTES = 100 * 1024 * 1024
# Abschnitt am Dateiende, an dem jede MaxMind-DB erkennbar ist.
_MARKER = b"\xab\xcd\xefMaxMind.com"


class DownloadError(Exception):
    """Die Länderdatenbank war nicht abrufbar oder unbrauchbar."""


def _download(month: datetime) -> bytes:
    # Die Standardkennung von Python weist der Anbieter mit 403 ab.
    request = urllib.request.Request(  # noqa: S310 (feste HTTPS-Adresse)
        _URL.format(month), headers={"User-Agent": "geoip-update/1.0"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:  # nosec B310  # noqa: S310
        packed = response.read(_MAX_BYTES + 1)
    if len(packed) > _MAX_BYTES:
        raise DownloadError("Die Länderdatenbank ist zu groß.")
    with gzip.GzipFile(fileobj=io.BytesIO(packed)) as archive:
        data = archive.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES or _MARKER not in data[-128 * 1024 :]:
        raise DownloadError("Die Länderdatenbank ist unbrauchbar.")
    return data


def fetch(now: datetime) -> bytes:
    """Ausgabe des laufenden Monats. Am Monatsanfang fehlt sie manchmal noch."""
    try:
        return _download(now)
    except urllib.error.HTTPError as exc:
        if exc.code != HTTPStatus.NOT_FOUND:
            raise DownloadError(f"Der Anbieter antwortet mit Status {exc.code}.") from exc
        return _download(now.replace(day=1) - timedelta(days=1))


def update(target: Path) -> bool:
    """Ersetzt eine fehlende oder über 30 Tage alte Datei."""
    if target.is_file() and time.time() - target.stat().st_mtime < _MAX_AGE:
        return False
    data = fetch(datetime.now(UTC))
    temporary = target.with_suffix(".new")
    temporary.write_bytes(data)
    temporary.replace(target)
    return True


def main(target: Path) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        if update(target):
            logger.info("Länderdatenbank aktualisiert (IP Geolocation by DB-IP, https://db-ip.com)")
    except (OSError, EOFError, zlib.error, DownloadError) as exc:
        log_failure(logger, exc, "Länderdatenbank nicht geladen, Statistik läuft ohne neue Daten")


if __name__ == "__main__":
    main(TARGET)
