"""Lesezugriff auf einen unveränderlichen Website-Stand über GitHub oder GitLab."""

import hashlib
import http.client
import json
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from django.core.exceptions import ValidationError

from apps.functions.crypto import decrypt
from apps.functions.errors import FunctionError
from apps.functions.tls import strict_context
from apps.releases.archive import safe_relative_path
from apps.releases.errors import InvalidArchiveError
from apps.releases.inventory import url_for_html_file

from .models import SourceRepository
from .projects import HUGO_CONFIGS, build_input, project_source
from .validators import validate_branch, validate_directory, validate_git_endpoint, validate_project
from .workspace import CONFIG, MANIFEST, MAX_FILE_BYTES, SOURCE_TYPES, Workspace

PUBLIC_PREFIX = "public/"
MEDIA_PREFIX = "media/"
JSON_MIME = "application/json"
MAX_METADATA = 8 * 1024 * 1024
MAX_TEMPLATE_PAGES = 128
MAX_ENTRIES = 20000
MAX_TOTAL = 100 * 1024 * 1024
MAX_ASSET = 20 * 1024 * 1024
PAGE_SIZE = 100
INVALID = "Ungültige Antwort des Git-Dienstes."


class GitError(Exception):
    """Nur feste, für die Anzeige geeignete Meldungen."""


def _oid(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{40}", value):
        raise GitError(INVALID)
    return value


def _relative(value: str, prefix: str) -> str:
    if not isinstance(value, str) or not value.startswith(prefix):
        raise GitError("Datei außerhalb des Website-Verzeichnisses.")
    name = value.removeprefix(prefix)
    try:
        path = safe_relative_path(name)
    except InvalidArchiveError:
        raise GitError("Ungültiger Git-Pfad.") from None
    if str(path) != name or not name.isprintable():
        raise GitError("Ungültiger Git-Pfad.")
    return name


@dataclass(frozen=True)
class Inventory:
    commit: str
    blobs: dict[str, str]
    pages: dict[str, str]
    modes: dict[str, str] = field(default_factory=dict)

    kind: str = "static"

    def project_files(self) -> Iterator[tuple[str, str]]:
        for path, oid in self.blobs.items():
            if self.kind != "hugo" or build_input(path):
                yield path, oid

    @property
    def media_prefix(self) -> str:
        if self.kind == "hugo":
            return "static/"
        return PUBLIC_PREFIX if MANIFEST in self.blobs else ""

    @property
    def media_paths(self) -> list[str]:
        prefix = self.media_prefix
        return [
            "/" + name.removeprefix(prefix)
            for name in self.blobs
            if name.startswith(prefix + MEDIA_PREFIX)
        ]

    def git_files(self, files: dict[str, bytes]) -> dict[str, bytes]:
        if not self.media_prefix:
            if CONFIG.intersection(files):
                raise GitError("Template-Konfiguration ohne Manifest.")
            return files
        mapped = {}
        for name, data in files.items():
            path = name
            if path.lower().startswith(self.media_prefix + MEDIA_PREFIX):
                raise GitError("Medien nur über die Medienverwaltung ändern.")
            if path.startswith(MEDIA_PREFIX):
                path = self.media_prefix + path
                if path in self.blobs:
                    raise GitError("Mediendatei existiert bereits.")
            mapped[path] = data
        return mapped


def _is_website_file(name: str, entry: dict[str, Any]) -> bool:
    if entry["type"] == "tree" and entry["mode"] == "040000":
        return False
    if entry["type"] != "blob" or entry["mode"] not in ("100644", "100755"):
        raise GitError("Verknüpfungen und Submodule sind im Website-Ordner gesperrt.")
    return not any(part.startswith(".") for part in PurePosixPath(name).parts)


def _editable(path: PurePosixPath) -> bool:
    return path.parts[0].lower() != "media" and path.suffix.lower() in SOURCE_TYPES


def _source_text(data: bytes) -> str:
    try:
        return data.decode()
    except UnicodeError:
        raise GitError("Website-Quellen müssen UTF-8 verwenden.") from None


def is_source(path: str, inventory: Inventory) -> bool:
    if inventory.kind in {"hugo", "custom"}:
        return project_source(path, inventory.kind)
    editable = _editable(PurePosixPath(path))
    if MANIFEST not in inventory.blobs:
        return editable
    return path in CONFIG or (
        editable
        and path.startswith(("_pages/", "_includes/", PUBLIC_PREFIX))
        and not path.lower().startswith(PUBLIC_PREFIX + MEDIA_PREFIX)
    )


def _inventory(
    commit: str, entries: Iterator[dict[str, Any]], prefix: str, kind: str = ""
) -> Inventory:
    blobs: dict[str, str] = {}
    pages: dict[str, str] = {}
    modes = {}
    seen: set[str] = set()
    for entry in entries:
        name = _relative(entry["path"], prefix)
        if name in seen or len(seen) >= MAX_ENTRIES:
            raise GitError("Zu viele oder doppelte Einträge im Git-Baum.")
        seen.add(name)
        modes[name] = entry["mode"]
        if not _is_website_file(name, entry):
            continue
        path = PurePosixPath(name)
        blobs[name] = _oid(entry.get("sha", entry.get("id")))
        if _editable(path) and path.suffix.lower() in {".html", ".htm"}:
            pages[url_for_html_file(name)] = name
    return _project(commit, blobs, pages, modes, kind)


def _has_project_files(blobs: dict[str, str]) -> bool:
    return bool({"AGENTS.md", "README.md"}.intersection(blobs)) or any(
        project_source(p, "custom") for p in blobs
    )


def _project(
    commit: str, blobs: dict[str, str], pages: dict[str, str], modes: dict[str, str], kind: str
) -> Inventory:
    if MANIFEST in blobs:
        if kind not in {"", "templates"}:
            raise GitError("Projekttyp passt nicht zum StaticHub-Manifest.")
        kind = "templates"
    elif kind == "templates":
        raise GitError("StaticHub-Manifest fehlt.")
    elif kind == "hugo" or (
        not kind
        and HUGO_CONFIGS.intersection(blobs)
        and any(p.startswith("content/") for p in blobs)
    ):
        kind = "hugo"
        pages.clear()
    elif kind == "custom" or (not kind and not pages and _has_project_files(blobs)):
        kind = "custom"
        pages = {url: path for url, path in pages.items() if project_source(path, kind)}
    elif not pages:
        raise GitError("Keine HTML-Seiten gefunden. Projektverzeichnis prüfen oder Hugo wählen.")
    return Inventory(commit, blobs, pages, modes, kind or "static")


class GitReader:
    """Ein Reader je Auftrag. Keine Redirects oder URLs aus Providerantworten verwenden."""

    def __init__(self, repo: SourceRepository) -> None:
        try:
            validate_git_endpoint(repo.provider, repo.api_endpoint)
            validate_project(repo.project)
            validate_branch(repo.branch)
            if repo.webroot:
                validate_directory(repo.webroot)
        except ValidationError:
            raise GitError("Git-Konfiguration und freigegebene HTTPS-Adresse prüfen.") from None
        self.endpoint = urlsplit(repo.api_endpoint)
        if self.endpoint.scheme != "https" or repo.provider not in {"github", "gitlab"}:
            raise GitError("Git benötigt einen unterstützten Anbieter mit HTTPS.")
        self.github = repo.provider == "github"
        self.branch = quote(repo.branch, safe="")
        self.root = repo.webroot
        self.kind = repo.project_type
        self.deadline = time.monotonic() + 180
        project = (
            f"repos/{repo.project}"
            if self.github
            else f"projects/{quote(repo.project, safe='')}/repository"
        )
        self.base = f"{self.endpoint.path.rstrip('/')}/{project}"
        try:
            token = decrypt(repo.ciphertext)
        except FunctionError:
            raise GitError("Git-Zugriffstoken fehlt oder ist nicht lesbar.") from None
        if not re.fullmatch(r"[!-~]+", token):
            raise GitError("Ungültiges Git-Zugriffstoken.")
        self._auth = (
            {"Authorization": f"Bearer {token}"} if self.github else {"PRIVATE-TOKEN": token}
        )

    def _get(self, path: str, limit: int, accept: str = JSON_MIME) -> bytes:
        return self._request("GET", self.base + path, limit, accept)

    def _request(
        self,
        method: str,
        path: str,
        limit: int = MAX_METADATA,
        accept: str = JSON_MIME,
        body: bytes | None = None,
    ) -> bytes:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise GitError("Zeitlimit für Git-Abfrage überschritten.")
        connection = http.client.HTTPSConnection(
            self.endpoint.netloc, timeout=min(15, remaining), context=strict_context()
        )
        try:
            connection.request(
                method,
                path,
                body=body,
                headers={
                    **self._auth,
                    "Accept": accept,
                    "Content-Type": JSON_MIME,
                    "User-Agent": "StaticHub",
                },
            )
            response = connection.getresponse()
            if response.status != HTTPStatus.OK and not (
                method == "POST" and response.status == HTTPStatus.CREATED
            ):
                raise GitError(f"Git-Abfrage fehlgeschlagen (HTTP {response.status}).")
            data = response.read(limit + 1)
            if len(data) > limit:
                raise GitError("Git-Antwort überschreitet das Größenlimit.")
        except (OSError, http.client.HTTPException):
            raise GitError("Git-Dienst nicht erreichbar oder TLS-Fehler.") from None
        finally:
            connection.close()
        return data

    def _json(self, path: str) -> Any:
        return json.loads(self._get(path, MAX_METADATA))

    def _tree(self, sha: str, query: str = "") -> list[dict[str, Any]]:
        result = self._json(f"/git/trees/{sha}{query}")
        if result["truncated"] is not False:
            raise GitError("GitHub hat den Dateibaum gekürzt.")
        entries: list[dict[str, Any]] = result["tree"]
        return entries

    def _github(self) -> Inventory:
        commit = self._json(f"/branches/{self.branch}")["commit"]
        tree = _oid(commit["commit"]["tree"]["sha"])
        for part in PurePosixPath(self.root).parts:
            matches = [
                item
                for item in self._tree(tree)
                if item["path"] == part and item["type"] == "tree" and item["mode"] == "040000"
            ]
            if len(matches) != 1:
                raise GitError("Website-Verzeichnis nicht gefunden.")
            tree = _oid(matches[0]["sha"])
        return _inventory(
            _oid(commit["sha"]), iter(self._tree(tree, "?recursive=1")), "", self.kind
        )

    def _gitlab_entries(self, commit: str) -> Iterator[dict[str, Any]]:
        page = 1
        while True:
            params = urlencode(
                {
                    "ref": commit,
                    "path": self.root,
                    "recursive": "true",
                    "per_page": PAGE_SIZE,
                    "page": page,
                }
            )
            entries = self._json(f"/tree?{params}")
            if not isinstance(entries, list) or len(entries) > PAGE_SIZE:
                raise GitError(INVALID)
            yield from entries
            if len(entries) < PAGE_SIZE:
                return
            page += 1

    def inventory(self) -> Inventory:
        inventory = self._inventory()
        if MANIFEST in inventory.blobs:
            self.manifest = self._blob(inventory.blobs[MANIFEST], MAX_FILE_BYTES)
            try:
                pages = json.loads(self.manifest)["pages"]
                if not isinstance(pages, dict) or not pages or len(pages) > MAX_TEMPLATE_PAGES:
                    raise GitError("Ungültige Template-Seitenliste.")
                inventory.pages.clear()
                for name in pages:
                    source = "_pages/" + name
                    if source not in inventory.blobs or not name.endswith(".html"):
                        raise GitError("Ungültige Template-Seitenliste.")
                    inventory.pages[url_for_html_file(name)] = source
            except (ValueError, TypeError, KeyError, RecursionError):
                raise GitError("Template-Manifest oder Seitenpfad ungültig.") from None
        return inventory

    def _inventory(self) -> Inventory:
        try:
            if self.github:
                return self._github()
            commit = _oid(self._json(f"/branches/{self.branch}")["commit"]["id"])
            return _inventory(
                commit,
                self._gitlab_entries(commit),
                f"{self.root}/" if self.root else "",
                self.kind,
            )
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            raise GitError(INVALID) from None

    def _blob(self, oid: str, limit: int) -> bytes:
        if self.github:
            data = self._get(f"/git/blobs/{oid}", limit, "application/vnd.github.raw+json")
        else:
            data = self._get(f"/blobs/{oid}/raw", limit, "application/octet-stream")
        # SHA-1 ist das Git-Objektformat, kein Sicherheits- oder Passwort-Hash.
        digest = hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False)
        if digest.hexdigest() != oid:
            raise GitError("Git-Datei stimmt nicht mit der Objekt-ID überein.")
        return data

    def analysis_text(self, oid: str) -> str:
        data = self._blob(oid, MAX_FILE_BYTES)
        if b"\x00" in data:
            raise GitError("Analyse erfordert UTF-8-Textdateien.")
        return _source_text(data)

    def checkout(
        self, *, writable: frozenset[str] | None, include_assets: bool = True
    ) -> tuple[Inventory, Workspace, dict[str, bytes]]:
        """Quellen und statische Assets ausschließlich per festgehaltener Blob-ID lesen."""
        inventory = self.inventory()
        return self.load(inventory, writable=writable, include_assets=include_assets)

    def load(
        self, inventory: Inventory, *, writable: frozenset[str] | None, include_assets: bool = True
    ) -> tuple[Inventory, Workspace, dict[str, bytes]]:
        sources: dict[str, str] = {}
        assets: dict[str, bytes] = {}
        remaining = MAX_TOTAL
        for path, oid in inventory.project_files():
            source = is_source(path, inventory)
            if not source and not include_assets:
                continue
            limit = min(remaining, MAX_FILE_BYTES if source else MAX_ASSET)
            data = self.manifest if path == MANIFEST else self._blob(oid, limit)
            if len(data) > limit:
                raise GitError("Git-Antwort überschreitet das Größenlimit.")
            remaining -= len(data)
            if source:
                sources[path] = _source_text(data)
            else:
                assets[path] = data
        return inventory, Workspace(sources, writable=writable, kind=inventory.kind), assets
