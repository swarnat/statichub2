"""Sichere Auflösung und Auslieferung von Dateien aus einer Revision."""

import mimetypes
from pathlib import Path

from django.http import FileResponse, Http404, HttpResponsePermanentRedirect


def resolve_revision_path(root: Path, url_path: str) -> Path | str | None:
    """Löst `url_path` im Webroot `root` auf, wie ein statischer Webserver.

    Liefert den Dateipfad, bei einem Verzeichnis ohne abschließenden Slash den
    Weiterleitungs-Pfad (als `str`) und sonst `None`. Pfade außerhalb des Webroots
    (auch über Symlinks) ergeben `None`.
    """
    if "\x00" in url_path:
        return None
    base = root.resolve()
    target = (base / url_path.lstrip("/")).resolve()
    if not target.is_relative_to(base):
        return None
    if target.is_dir():
        if url_path and not url_path.endswith("/"):
            return "/" + url_path + "/"
        target /= "index.html"
    return target if target.is_file() else None


def serve_revision_file(root: Path, url_path: str) -> FileResponse | HttpResponsePermanentRedirect:
    """Liefert eine Datei aus der Revision oder wirft `Http404`."""
    resolved = resolve_revision_path(root, url_path)
    if resolved is None:
        raise Http404
    if isinstance(resolved, str):
        return HttpResponsePermanentRedirect(resolved)
    content_type, _enc = mimetypes.guess_type(resolved.name)
    response = FileResponse(
        resolved.open("rb"), content_type=content_type or "application/octet-stream"
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response
