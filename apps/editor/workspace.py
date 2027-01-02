"""Dateiwerkzeuge für eine geprüfte Arbeitskopie. Kein Zugriff auf das Host-Dateisystem."""

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import PurePosixPath

from apps.releases.archive import safe_relative_path
from apps.releases.errors import InvalidArchiveError
from apps.releases.metadata import TEMPLATES

from .projects import check_config, hugo_config, project_source

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_MATCHES = 100
CONFIG = {*TEMPLATES, "_data/site.json"}
# .skills bleibt für Projektdateien gesperrt. Nur das Template-Manifest darf versteckt sein.
SKILLS = ".skills/"
SOURCE_TYPES = {".html", ".htm", ".css", ".js"}


def source_path(name: str, kind: str = "") -> PurePosixPath:
    """Nur kanonische, relative Quellpfade außerhalb der Medienverwaltung."""
    try:
        path = safe_relative_path(name)
    except InvalidArchiveError as exc:
        raise ValueError("Ungültiger Quellpfad.") from exc
    permitted = path.suffix.lower() in SOURCE_TYPES or name in CONFIG
    if kind in {"hugo", "custom"}:
        permitted = project_source(name, kind)
    if (
        str(path) != name
        or not permitted
        or path.parts[0].lower() == "media"
        or (name not in TEMPLATES and any(part.startswith(".") for part in path.parts))
        or not name.isprintable()
    ):
        raise ValueError("Gesperrter Quellpfad.")
    return path


@dataclass(frozen=True)
class Source:
    content: str
    sha256: str

    @classmethod
    def from_text(cls, content: str) -> "Source":
        data = content.encode()
        if len(data) > MAX_FILE_BYTES or b"\x00" in data:
            raise ValueError("Unzulässiger Dateiinhalt.")
        return cls(content, hashlib.sha256(data).hexdigest())


class ReadOnlyError(PermissionError):
    """Nachschlagewerke wie Themes und Skills sind auch auf Anfrage nie bearbeitbar."""


class Workspace:
    """Nur reguläre UTF-8-Quellen einer Domain, Änderungen als separater Vorschlag.

    Der Worker legt die Schreibfreigabe fest. None bedeutet die gesamte Website,
    die leere Menge reinen Lesezugriff. Verzeichnis- und Binärkonflikte muss
    der Worker zusätzlich am vollständigen Git-Baum prüfen.
    """

    def __init__(
        self,
        sources: dict[str, str],
        *,
        writable: frozenset[str] | None,
        kind: str = "",
        references: dict[str, str] | None = None,
    ) -> None:
        self.kind = kind
        self._references = {k: Source.from_text(v) for k, v in (references or {}).items()}
        self._original = {
            str(source_path(k, kind)): Source.from_text(v) for k, v in sources.items()
        }
        self._files = self._original.copy()
        self._writable = writable
        self._read: dict[str, str] = {}

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """Bei Fehlern Dateien und Lesebestätigungen gemeinsam zurücksetzen."""
        files, read = self._files.copy(), self._read.copy()
        try:
            yield
        except Exception:
            self._files, self._read = files, read
            raise

    def list_files(self) -> list[str]:
        return sorted(self._files)

    def list_readable(self) -> list[str]:
        """Eigene Quellen zuerst, danach schreibgeschützte Nachschlagewerke."""
        return [*self.list_files(), *sorted(self._references)]

    def is_reference(self, path: str) -> bool:
        return (
            path in self._references
            or path.startswith(SKILLS)
            or (self.kind == "hugo" and path.startswith("themes/"))
        )

    def peek(self, path: str) -> Source:
        """Suche ohne Lesebestätigung für Schreibwerkzeuge."""
        return self._references[path] if path in self._references else self._files[path]

    def read_file(self, path: str) -> Source:
        file = self.peek(path)
        self._read[path] = file.sha256
        return file

    def search_text(self, text: str) -> list[str]:
        if not text:
            raise ValueError("Leere Suche.")
        return [p for p in self.list_files() if text in self._files[p].content][:MAX_MATCHES]

    def _write(self, path: str, content: str) -> None:
        self._writable_target(path)
        source_path(path, self.kind)
        if any(name in self._original for name in TEMPLATES):
            if path in TEMPLATES and path not in self._original:
                raise ValueError("Zweites Template-Manifest.")
            if path.lower().startswith("public/media/") or not (
                path in CONFIG or path.startswith(("_pages/", "_includes/", "public/"))
            ):
                raise ValueError("Gesperrter Template-Pfad.")
        elif path in CONFIG:
            raise ValueError("Keine Template-Website.")
        if self._writable is not None and path not in self._writable:
            raise PermissionError("Änderung außerhalb der Freigabe.")
        if self.kind == "hugo" and hugo_config(path):
            original = self._original.get(path)
            check_config(path, original.content if original else None, content)
        self._files[path] = Source.from_text(content)
        self._read.pop(path, None)

    def _writable_target(self, path: str) -> None:
        if self.is_reference(path):
            raise ReadOnlyError(path)

    def create_file(self, path: str, content: str) -> None:
        if path in self._files:
            raise FileExistsError(path)
        self._write(path, content)

    def replace_file(self, path: str, expected_sha256: str, content: str) -> None:
        self._writable_target(path)
        if self._read.get(path) != expected_sha256 or self._files[path].sha256 != expected_sha256:
            raise ValueError("Datei zuerst neu lesen.")
        self._write(path, content)

    def replace_text(self, path: str, old: str, new: str) -> None:
        self._writable_target(path)
        current = self._files[path]
        start = current.content.find(old)
        if not old or start < 0 or current.content.find(old, start + 1) >= 0:
            raise ValueError("Die Textstelle ist nicht eindeutig.")
        self.replace_file(path, current.sha256, current.content.replace(old, new, 1))

    def changes(self) -> dict[str, str]:
        return {p: f.content for p, f in self._files.items() if f != self._original.get(p)}
