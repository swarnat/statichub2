"""Hilfen zum Bauen von Test-Archiven."""

import io
import tarfile
import zipfile


def make_zip(files: dict[str, bytes], extra: list[tuple[str, int, bytes]] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            # Fester Zeitstempel: Gleiche Dateien ergeben immer dasselbe Archiv.
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o40775 << 16 | 0x10) if name.endswith("/") else 0o600 << 16
            zf.writestr(info, data)
        for name, external_attr, data in extra or []:
            info = zipfile.ZipInfo(name)
            info.external_attr = external_attr << 16
            zf.writestr(info, data)
    return buffer.getvalue()


def make_tar(files: dict[str, bytes], members: list[tarfile.TarInfo] | None = None) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        for member in members or []:
            tf.addfile(member)
    return buffer.getvalue()


SITE = {"index.html": b"<h1>Start</h1>", "kontakt/index.html": b"<h1>Kontakt</h1>", "a.css": b"x{}"}
