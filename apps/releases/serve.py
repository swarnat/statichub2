"""Sichere Auslieferung von Dateien aus einer Revision (Vorschau und Review)."""

import mimetypes
from pathlib import Path

from django.http import FileResponse, Http404, HttpResponsePermanentRedirect


def serve_revision_file(root: Path, url_path: str) -> FileResponse | HttpResponsePermanentRedirect:
    """Liefert `url_path` aus dem Webroot `root` wie ein statischer Webserver.

    Pfade außerhalb des Webroots (auch über Symlinks) ergeben 404. Verzeichnisse
    liefern `index.html`, ein Verzeichnis ohne abschließenden Slash wird umgeleitet.
    """
    if "\x00" in url_path:
        raise Http404
    base = root.resolve()
    target = (base / url_path.lstrip("/")).resolve()
    if not target.is_relative_to(base):
        raise Http404
    if target.is_dir():
        if url_path and not url_path.endswith("/"):
            return HttpResponsePermanentRedirect("/" + url_path + "/")
        target /= "index.html"
    if not target.is_file():
        raise Http404
    content_type, _enc = mimetypes.guess_type(target.name)
    response = FileResponse(
        target.open("rb"), content_type=content_type or "application/octet-stream"
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response
