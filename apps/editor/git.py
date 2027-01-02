"""Lesezugriff auf einen unveränderlichen Website-Stand über GitHub oder GitLab."""

import copy
import http.client
import json
import re
import tarfile
import time
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from http import HTTPStatus
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from django.core.exceptions import ValidationError

from apps.functions.crypto import decrypt
from apps.functions.errors import FunctionError
from apps.functions.tls import strict_context
from apps.releases import metadata
from apps.releases.archive import safe_relative_path
from apps.releases.errors import InvalidArchiveError
from apps.releases.inventory import url_for_html_file

from . import folders, submodules
from .models import SourceRepository
from .projects import (
    FOLDERS,
    HUGO_CONFIGS,
    build_input,
    media_file,
    project_source,
    readable,
)
from .validators import (
    GIT_ENDPOINTS,
    validate_branch,
    validate_directory,
    validate_git_endpoint,
    validate_project,
)
from .workspace import CONFIG, MAX_FILE_BYTES, SOURCE_TYPES, Workspace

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
LINKS = "Verknüpfungen und Submodule sind im Website-Ordner gesperrt."
SUBMODULE = "160000"
# Öffentliche Themes auf diesen Servern liest der Worker ohne Zugangsdaten.
PUBLIC_HOSTS = {"github.com": "github", "gitlab.com": "gitlab"}
ARCHIVE_HOST = "codeload.github.com"
# Beispielseite und Galeriebilder eines Themes braucht der Build nicht.
THEME_EXTRAS = {"exampleSite", "images"}


class GitError(Exception):
    """Nur feste, für die Anzeige geeignete Meldungen."""


class FinalError(GitError):
    """Erneutes Versuchen kann daran nichts ändern."""


class OutdatedError(FinalError):
    """Das Repository hat einen neueren Stand. Der Hub liest ihn danach selbst neu ein."""


OUTDATED = (
    "Die Website wurde inzwischen an anderer Stelle geändert. Der neue Stand wird gerade "
    "eingelesen. Bitte verwirf diesen Dialog und starte die Bearbeitung in einer Minute neu."
)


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
    submodules: dict[str, str] = field(default_factory=dict)
    upload_config: str = ""

    def project_files(self) -> Iterator[tuple[str, str]]:
        for path, oid in self.blobs.items():
            if self.kind != "templates" and metadata.private(path):
                continue
            if self.kind != "hugo" or build_input(path):
                yield path, oid

    @property
    def media_prefix(self) -> str:
        if self.kind == "hugo":
            return "static/"
        return PUBLIC_PREFIX if self.kind == "templates" else ""

    @property
    def media_paths(self) -> list[str]:
        """Öffentliche Medien als URL, Hugo-Ressourcen als Pfad unter assets/."""
        prefix = self.media_prefix
        paths = []
        for name in self.blobs:
            if name.startswith(prefix + MEDIA_PREFIX) or (
                name.startswith(prefix) and media_file(name)
            ):
                paths.append("/" + name.removeprefix(prefix))
            elif self._resource(name) and media_file(name):
                paths.append(name)
        return paths

    def _resource(self, name: str) -> bool:
        return self.kind == "hugo" and name.startswith(folders.RESOURCES)

    def _media_target(self, name: str) -> str:
        path = name if self._resource(name) else self.media_prefix + name
        if path in self.blobs:
            raise GitError("Mediendatei existiert bereits.")
        return path

    def git_files(self, files: dict[str, bytes]) -> dict[str, bytes]:
        if not self.media_prefix and CONFIG.intersection(files):
            raise GitError("Template-Konfiguration ohne Manifest.")
        mapped = {}
        for name, data in files.items():
            if self.media_prefix and name.lower().startswith(self.media_prefix + MEDIA_PREFIX):
                raise GitError("Medien nur über die Medienverwaltung ändern.")
            is_media = name.startswith(MEDIA_PREFIX) or media_file(name)
            mapped[self._media_target(name) if is_media else name] = data
        return mapped


def _is_website_file(name: str, entry: dict[str, Any]) -> bool:
    if entry["type"] == "tree" and entry["mode"] == "040000":
        return False
    if entry["type"] != "blob" or entry["mode"] not in ("100644", "100755"):
        raise GitError(LINKS)
    return (
        name in metadata.MANIFESTS
        or bool(metadata.OFFLINE_DATA.fullmatch(name))
        or not any(part.startswith(".") for part in PurePosixPath(name).parts)
    )


def _editable(path: PurePosixPath) -> bool:
    return path.parts[0].lower() != "media" and path.suffix.lower() in SOURCE_TYPES


def _source_text(data: bytes) -> str:
    try:
        return data.decode()
    except UnicodeError:
        raise GitError("Website-Quellen müssen UTF-8 verwenden.") from None


def _is_reference(path: str, inventory: Inventory) -> bool:
    """Für die KI lesbar, aber nie bearbeitbar: Hugo-Konfiguration und eingecheckte Themes."""
    parts = PurePosixPath(path).parts
    return (
        inventory.kind == "hugo"
        and build_input(path)
        and readable(path)
        and not is_source(path, inventory)
        and not (parts[0] == "themes" and THEME_EXTRAS.intersection(parts[2:3]))
    )


def is_source(path: str, inventory: Inventory) -> bool:
    if inventory.kind in {"hugo", "custom"}:
        return project_source(path, inventory.kind)
    editable = _editable(PurePosixPath(path))
    if inventory.kind != "templates":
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
    links = {}
    upload_config = ""
    seen: set[str] = set()
    for entry in entries:
        name = _relative(entry["path"], prefix)
        if name in seen or len(seen) >= MAX_ENTRIES:
            raise GitError("Zu viele oder doppelte Einträge im Git-Baum.")
        seen.add(name)
        modes[name] = entry["mode"]
        if entry["type"] == "commit" and entry["mode"] == SUBMODULE:
            links[name] = _oid(entry.get("sha", entry.get("id")))
            continue
        if not _is_website_file(name, entry):
            if name == folders.CONFIG_FILE and entry["type"] == "blob":
                upload_config = _oid(entry.get("sha", entry.get("id")))
            continue
        path = PurePosixPath(name)
        blobs[name] = _oid(entry.get("sha", entry.get("id")))
        if _editable(path) and path.suffix.lower() in {".html", ".htm"}:
            pages[url_for_html_file(name)] = name
    inventory = _project(commit, blobs, pages, modes, kind)
    return replace(
        inventory, submodules=_theme_links(links, inventory.kind), upload_config=upload_config
    )


def _theme_links(links: dict[str, str], kind: str) -> dict[str, str]:
    """Submodule nur als schreibgeschützte Hugo-Themes. Nicht gebaute Ordner entfallen."""
    if links and kind != "hugo":
        raise GitError(LINKS)
    themes = {}
    for path, commit in links.items():
        parts = PurePosixPath(path).parts
        if not build_input(path) or any(part.startswith(".") for part in parts):
            continue
        if parts[0] != "themes" or len(parts) == 1:
            raise GitError("Submodule sind bei Hugo nur unterhalb von themes/ erlaubt.")
        themes[path] = commit
    return themes


def _theme_files(entries: Iterator[dict[str, Any]], theme: str) -> dict[str, str]:
    files: dict[str, str] = {}
    for count, entry in enumerate(entries):
        if count >= MAX_ENTRIES:
            raise GitError("Zu viele Dateien im Theme.")
        parts = PurePosixPath(entry["path"]).parts
        if (
            entry["type"] == "tree"
            or parts[0] in THEME_EXTRAS
            or any(part.startswith(".") for part in parts)
        ):
            continue
        name = _relative(entry["path"], "")
        if entry["type"] != "blob" or entry["mode"] not in ("100644", "100755"):
            if parts[0] in FOLDERS:
                raise GitError("Verknüpfungen und weitere Submodule im Theme sind gesperrt.")
            continue
        if build_input(f"{theme}/{name}"):
            files[name] = _oid(entry.get("sha", entry.get("id")))
    return files


def _has_project_files(blobs: dict[str, str]) -> bool:
    return bool({"AGENTS.md", "README.md"}.intersection(blobs)) or any(
        project_source(p, "custom") for p in blobs
    )


def _project(
    commit: str, blobs: dict[str, str], pages: dict[str, str], modes: dict[str, str], kind: str
) -> Inventory:
    try:
        manifest = metadata.manifest(blobs)
    except InvalidArchiveError as exc:
        raise GitError(str(exc)) from exc
    if manifest in metadata.TEMPLATES:
        if kind not in {"", "templates"}:
            raise GitError("Projekttyp passt nicht zum StaticHub-Manifest.")
        kind = "templates"
    elif kind == "templates":
        raise GitError("StaticHub-Manifest fehlt.")
    elif (
        (kind in {"", "hugo"} and manifest in metadata.HUGO)
        or kind == "hugo"
        or (
            not kind
            and HUGO_CONFIGS.intersection(blobs)
            and any(p.startswith("content/") for p in blobs)
        )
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
        if urlsplit(repo.api_endpoint).scheme != "https" or repo.provider not in GIT_ENDPOINTS:
            raise GitError("Git benötigt einen unterstützten Anbieter mit HTTPS.")
        self.branch = quote(repo.branch, safe="")
        self.root = repo.webroot
        self.kind = repo.project_type
        self.deadline = time.monotonic() + 180
        try:
            token = decrypt(repo.ciphertext)
        except FunctionError:
            raise GitError("Git-Zugriffstoken fehlt oder ist nicht lesbar.") from None
        if not re.fullmatch(r"[!-~]+", token):
            raise GitError("Ungültiges Git-Zugriffstoken.")
        self.connect(
            repo.provider,
            repo.api_endpoint,
            repo.project,
            {"Authorization": f"Bearer {token}"}
            if repo.provider == "github"
            else {"PRIVATE-TOKEN": token},
        )

    def connect(self, provider: str, endpoint: str, project: str, auth: dict[str, str]) -> None:
        """Zugangsdaten und Zieladresse immer gemeinsam setzen."""
        self.endpoint = urlsplit(endpoint)
        self.github = provider == "github"
        self.project = project
        path = (
            f"repos/{project}" if self.github else f"projects/{quote(project, safe='')}/repository"
        )
        self.base = f"{self.endpoint.path.rstrip('/')}/{path}"
        self._auth = auth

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
        status, _, data = self._exchange(
            method,
            f"https://{self.endpoint.netloc}{path}",
            limit,
            {**self._auth, "Accept": accept, "Content-Type": JSON_MIME},
            body,
        )
        if status != HTTPStatus.OK and not (method == "POST" and status == HTTPStatus.CREATED):
            raise GitError(f"Git-Abfrage fehlgeschlagen (HTTP {status}).")
        return data

    def exchange(self, method: str, path: str, body: bytes | None = None) -> tuple[int, str, bytes]:
        """Anfrage an den eingestellten Dienst, deren Status der Aufrufer bewertet."""
        return self._exchange(
            method,
            f"https://{self.endpoint.netloc}{path}",
            MAX_METADATA,
            {**self._auth, "Accept": JSON_MIME, "Content-Type": JSON_MIME},
            body,
        )

    def _exchange(
        self,
        method: str,
        url: str,
        limit: int,
        headers: dict[str, str],
        body: bytes | None = None,
    ) -> tuple[int, str, bytes]:
        """Eine Anfrage ohne Weiterleitung. Der Aufrufer bewertet den Status."""
        target = urlsplit(url)
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise GitError("Zeitlimit für Git-Abfrage überschritten.")
        connection = http.client.HTTPSConnection(
            target.netloc, timeout=min(15, remaining), context=strict_context()
        )
        try:
            connection.request(
                method,
                f"{target.path}?{target.query}" if target.query else target.path,
                body=body,
                headers={**headers, "User-Agent": "StaticHub"},
            )
            response = connection.getresponse()
            data = response.read(limit + 1)
            if len(data) > limit:
                raise GitError("Git-Antwort überschreitet das Größenlimit.")
        except (OSError, http.client.HTTPException):
            raise GitError("Git-Dienst nicht erreichbar oder TLS-Fehler.") from None
        finally:
            connection.close()
        return response.status, response.getheader("Location") or "", data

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
        manifest = metadata.manifest(inventory.blobs)
        if manifest in metadata.TEMPLATES:
            self.manifest = self._blob(inventory.blobs[manifest], MAX_FILE_BYTES)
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
        if submodules.blob_oid(data) != oid:
            raise GitError("Git-Datei stimmt nicht mit der Objekt-ID überein.")
        return data

    def analysis_text(self, oid: str) -> str:
        data = self._blob(oid, MAX_FILE_BYTES)
        if b"\x00" in data:
            raise GitError("Analyse erfordert UTF-8-Textdateien.")
        return _source_text(data)

    def upload_folders(self, inventory: Inventory) -> folders.Folders:
        if not inventory.upload_config:
            return []
        try:
            data = self._blob(inventory.upload_config, folders.MAX_CONFIG)
            return folders.parse(data, inventory.kind)
        except folders.FolderError as exc:
            raise GitError(f"{folders.CONFIG_FILE}: {exc}") from None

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
            data = self.manifest if path in metadata.TEMPLATES else self._blob(oid, limit)
            if len(data) > limit:
                raise GitError("Git-Antwort überschreitet das Größenlimit.")
            remaining -= len(data)
            if source:
                sources[path] = _source_text(data)
            else:
                assets[path] = data
        if include_assets:
            for path, commit in inventory.submodules.items():
                files = self._theme(inventory.commit, path, commit, remaining)
                remaining -= sum(map(len, files.values()))
                assets |= files
        return inventory, Workspace(sources, writable=writable, kind=inventory.kind), assets

    def references(self, inventory: Inventory) -> dict[str, str]:
        """Textdateien der Hugo-Konfiguration und Themes zum Nachschlagen beim Bearbeiten."""
        files: dict[str, bytes] = {}
        remaining = MAX_TOTAL
        for path, oid in inventory.blobs.items():
            if _is_reference(path, inventory):
                # Grenze wie beim Build. Zu große Texte entfallen unten ohne Abbruch.
                files[path] = self._blob(oid, min(remaining, MAX_ASSET))
                remaining -= len(files[path])
        for path, commit in inventory.submodules.items():
            theme = self._theme(inventory.commit, path, commit, remaining)
            remaining -= sum(map(len, theme.values()))
            files |= {name: data for name, data in theme.items() if readable(name)}
        result = {}
        for path, data in files.items():
            if len(data) <= MAX_FILE_BYTES and b"\x00" not in data:
                try:
                    result[path] = data.decode()
                except UnicodeError:
                    continue
        return result

    def _theme(self, parent: str, path: str, commit: str, limit: int) -> dict[str, bytes]:
        """Schreibgeschütztes Theme am Commit, den das Website-Repository festhält."""
        try:
            urls = submodules.parse(self._gitmodules(parent))
            url = urls[f"{self.root}/{path}" if self.root else path]
            files = self._submodule_reader(url).snapshot(path, commit, limit)
        except GitError as exc:
            raise GitError(f"Theme-Submodul {path[:80]}: {exc}") from None
        except (
            ValidationError,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
            RecursionError,
        ):
            raise GitError(
                f"Theme-Submodul {path[:80]}: Eintrag in .gitmodules fehlt oder ist ungültig."
            ) from None
        return {f"{path}/{name}": data for name, data in files.items()}

    def _gitmodules(self, commit: str) -> bytes:
        if self.github:
            return self._get(
                f"/contents/.gitmodules?ref={commit}",
                MAX_FILE_BYTES,
                "application/vnd.github.raw+json",
            )
        return self._get(f"/files/%2Egitmodules/raw?ref={commit}", MAX_FILE_BYTES)

    def _submodule_reader(self, url: str) -> "GitReader":
        """Das Token geht nur an die konfigurierte API. Andere Server bleiben anonym."""
        own = self.endpoint.hostname or ""
        own = "github.com" if own == "api.github.com" else own
        prefix = self.endpoint.path.rstrip("/").removesuffix("/api/v4")
        host, project = submodules.locate(url, own, self.project, prefix)
        reader = copy.copy(self)
        reader.root = ""
        if host == own:
            provider, endpoint = "github" if self.github else "gitlab", self.endpoint.geturl()
            auth = self._auth
        elif host in PUBLIC_HOSTS:
            provider = PUBLIC_HOSTS[host]
            endpoint, auth = GIT_ENDPOINTS[provider], {}
        else:
            raise GitError("Git-Server nicht freigegeben.")
        validate_project(project)
        if provider == "github" and project.count("/") != 1:
            raise GitError("Ungültiger Projektpfad.")
        reader.connect(provider, endpoint, project, auth)
        return reader

    def snapshot(self, theme: str, commit: str, limit: int) -> dict[str, bytes]:
        entries = (
            iter(self._tree(commit, "?recursive=1"))
            if self.github
            else self._gitlab_entries(commit)
        )
        wanted = _theme_files(entries, theme)
        try:
            files = submodules.unpack(self._archive(commit), wanted, limit)
        except (tarfile.TarError, EOFError, OSError, zlib.error):
            raise GitError(INVALID) from None
        remaining = limit - sum(map(len, files.values()))
        for name, oid in wanted.items():
            if name not in files:
                files[name] = self._blob(oid, min(remaining, MAX_ASSET))
                remaining -= len(files[name])
        return files

    def _archive(self, commit: str) -> bytes:
        """Ein Abruf statt einer Anfrage je Datei, wichtig für anonyme Anfragelimits."""
        if not self.github:
            return self._get(f"/archive.tar.gz?sha={commit}", MAX_TOTAL, "application/octet-stream")
        status, location, _ = self._exchange(
            "GET",
            f"https://{self.endpoint.netloc}{self.base}/tarball/{commit}",
            MAX_METADATA,
            {**self._auth, "Accept": "application/vnd.github+json"},
        )
        target = urlsplit(location)
        allowed = {ARCHIVE_HOST}
        if self.endpoint.hostname != "api.github.com":
            # GitHub Enterprise liefert Archive auf dem eigenen Server oder dessen Subdomain.
            allowed = {self.endpoint.netloc, f"codeload.{self.endpoint.netloc}"}
        if status != HTTPStatus.FOUND or target.scheme != "https" or target.netloc not in allowed:
            raise GitError(f"Archiv nicht abrufbar (HTTP {status}).")
        status, _, data = self._exchange("GET", location, MAX_TOTAL, {})
        if status != HTTPStatus.OK:
            raise GitError(f"Archiv nicht abrufbar (HTTP {status}).")
        return data
