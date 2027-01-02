"""Kleines Hugo-Projekt und der echte Dienst im Hintergrund."""

from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from typing import Any

from apps.releases import hugo_service

BINARY = Path(".venv/bin/hugo").resolve()
PROJECT: dict[str, bytes] = {
    "statichub.hugo.json": b'{"version": 1}',
    "hugo.yaml": b"baseURL: https://gemeinde.example.org/\ndisableKinds: [taxonomy, term, rss]\n",
    "content/_index.md": b"---\ntitle: Start\n---\nWillkommen",
    "content/token-key.md": b"---\ntitle: Schluessel\n---\nDatei mit auffaelligem Namen",
    "layouts/index.html": b"<h1>{{ .Title }}</h1>{{ .Content }}"
    b"{{ range .Site.Data.termine }}<p>{{ .title }}</p>{{ end }}",
    "layouts/_default/single.html": b"<h1>{{ .Title }}</h1>{{ .Content }}",
    "layouts/_default/list.html": b"<h1>{{ .Title }}</h1>",
    "static/.well-known/security.txt": b"Contact: mailto:info@example.org",
    "data/termine.json": b'[{"title": "Beispieltermin"}]',
    ".github/workflows/deploy.yml": b"geheim",
    "public/alt.html": b"alte Ausgabe",
}


@contextmanager
def hugo_server(path: Path) -> Any:
    with hugo_service.Server(str(path), hugo_service.Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()
