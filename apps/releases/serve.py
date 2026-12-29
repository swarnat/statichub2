"""Sichere Auflösung und Auslieferung von Dateien aus einer Revision."""

import mimetypes
from pathlib import Path, PurePath
from urllib.parse import quote

from django.http import FileResponse, Http404, HttpResponsePermanentRedirect
from django.utils.http import url_has_allowed_host_and_scheme

_FIRST_PRINTABLE = 0x20
_DEL = 0x7F
# Python 3.12 kennt diese Typen ohne `/etc/mime.types` (schlankes Docker-Image) nicht.
_WEB_TYPES = {
    ".otf": "font/otf",
    ".ttf": "font/ttf",
    ".webp": "image/webp",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}


def content_type(name: str) -> str:
    """MIME-Typ anhand der Dateiendung, unabhängig von den Typdateien des Betriebssystems."""
    known = _WEB_TYPES.get(PurePath(name).suffix.lower())
    return known or mimetypes.guess_type(name)[0] or "application/octet-stream"


def resolve_revision_path(root: Path, url_path: str) -> Path | str | None:
    """Löst `url_path` im Webroot `root` auf, wie ein statischer Webserver.

    Liefert den Dateipfad, bei einem Verzeichnis ohne abschließenden Slash den
    Weiterleitungs-Pfad (als `str`) und sonst `None`. Pfade außerhalb des Webroots
    (auch über Symlinks) ergeben `None`.
    """
    if any(
        ord(ch) < _FIRST_PRINTABLE or ord(ch) == _DEL for ch in url_path
    ):  # NUL, CR, LF und andere
        return None
    base = root.resolve()
    target = (base / url_path.lstrip("/")).resolve()
    if not target.is_relative_to(base):
        return None
    if target.is_dir():
        if url_path and not url_path.endswith("/"):
            # Immer genau ein führender Slash: `//host/` wäre ein Redirect auf einen fremden Host.
            # `quote` verhindert außerdem, dass Sonderzeichen den Location-Header verändern.
            return "/" + quote(url_path.strip("/"), safe="/") + "/"
        target /= "index.html"
    return target if target.is_file() else None


def serve_revision_file(root: Path, url_path: str) -> FileResponse | HttpResponsePermanentRedirect:
    """Liefert eine Datei aus der Revision oder wirft `Http404`."""
    resolved = resolve_revision_path(root, url_path)
    if resolved is None:
        raise Http404
    if isinstance(resolved, str):
        if not url_has_allowed_host_and_scheme(resolved, allowed_hosts=None):
            raise Http404  # nur relative Ziele auf demselben Host sind erlaubt
        return HttpResponsePermanentRedirect(resolved)
    response = FileResponse(resolved.open("rb"), content_type=content_type(resolved.name))
    response["X-Content-Type-Options"] = "nosniff"
    return response
