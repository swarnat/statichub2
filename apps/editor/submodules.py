"""Theme-Submodule auflösen und Archive gegen Git-Objekt-IDs prüfen. Kein Netzwerkzugriff."""

import gzip
import hashlib
import posixpath
import re
from io import BytesIO
from urllib.parse import urlsplit

from apps.releases.tarstream import TarReader

SCP = re.compile(r"(?:[\w.-]+@)?([\w.-]+):(?!/)(\S+)", re.ASCII)
# Wert in Git-Konfiguration: Text in Anführungszeichen, freier Text oder Kommentar bis Zeilenende.
VALUE = re.compile(r'"([^"]*)"|([^"#;]+)|[#;].*')
SCHEMES = {"https", "http", "ssh", "git"}
MAX_SCAN = 500 * 1024 * 1024


def blob_oid(data: bytes) -> str:
    # SHA-1 ist das Git-Objektformat, kein Sicherheits- oder Passwort-Hash.
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()


def _value(raw: str) -> str:
    return "".join(match[1] or match[2] or "" for match in VALUE.finditer(raw)).strip()


def parse(data: bytes) -> dict[str, str]:
    """Pfad und Adresse je Abschnitt aus .gitmodules."""
    modules: list[dict[str, str]] = []
    for raw in data.decode().splitlines():
        line = raw.strip()
        if line.startswith("["):
            modules.append({})
        elif modules:
            key, _, value = line.partition("=")
            modules[-1][key.strip().lower()] = _value(value)
    return {item["path"]: item["url"] for item in modules if {"path", "url"} <= item.keys()}


def locate(url: str, host: str, project: str, prefix: str = "") -> tuple[str, str]:
    """Host und Projektpfad. Zugangsdaten und Ports der Adresse werden nie verwendet.

    prefix ist der Unterpfad einer eigenen GitLab-Instanz und gilt nur für deren Host.
    """
    if url.startswith(("./", "../")):
        return host, posixpath.normpath(f"{project}/{url}").removesuffix(".git")
    if match := SCP.fullmatch(url):
        target, path = match[1].lower(), match[2]
    else:
        parts = urlsplit(url)
        if parts.scheme not in SCHEMES or not parts.hostname:
            raise ValueError("Nicht unterstützte Submodul-Adresse.")
        target, path = parts.hostname, parts.path
        if target == host and parts.scheme in {"https", "http"}:
            path = path.removeprefix(prefix)
    return target, path.strip("/").removesuffix(".git")


def unpack(data: bytes, wanted: dict[str, str], limit: int) -> dict[str, bytes]:
    """Nur erwartete Dateien mit passender Objekt-ID im Speicher lesen, nichts entpacken.

    Abweichungen, etwa durch export-ignore oder LFS, fehlen im Ergebnis.
    """
    result: dict[str, bytes] = {}
    scanned = 0
    with gzip.open(BytesIO(data)) as raw:
        archive = TarReader(raw, seekable=True)
        for member in archive:
            scanned += member.size
            if scanned > MAX_SCAN:
                raise ValueError("Archiv überschreitet das Größenlimit.")
            name = member.name.partition("/")[2]
            if name not in wanted or not member.isreg() or member.size > limit:
                continue
            file = archive.tar.extractfile(member)
            content = file.read() if file else b""
            if blob_oid(content) == wanted[name]:
                limit -= len(content)
                result[name] = content
    return result
