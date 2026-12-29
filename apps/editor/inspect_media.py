"""Verarbeitet genau eine Datei ohne Django. Aufruf im begrenzten Prüfprozess."""

import json
import resource
import sys
from io import BytesIO

from PIL import Image, ImageOps
from pypdf import PdfReader
from pypdf.generic import DictionaryObject

MAX_PIXELS = 40_000_000
MAX_EDGE = 16384
MAX_FRAMES = 300
MAX_PAGES = 2000


class InvalidMediaError(ValueError):
    """Datei erfüllt die Medienregeln nicht."""


def inspect_pdf(data: bytes) -> None:
    if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        raise InvalidMediaError
    pdf = PdfReader(BytesIO(data), strict=True)
    if pdf.is_encrypted or not 1 <= len(pdf.pages) <= MAX_PAGES:
        raise InvalidMediaError
    root = pdf.root_object
    if any(key in root for key in ("/OpenAction", "/AA", "/AcroForm", "/Collection")):
        raise InvalidMediaError
    names = root.get("/Names")
    if names and any(key in names.get_object() for key in ("/JavaScript", "/EmbeddedFiles")):
        raise InvalidMediaError
    for page in pdf.pages:
        if "/AA" in page:
            raise InvalidMediaError
        for annotation in page.annotations or []:
            check_annotation(annotation.get_object())


def check_annotation(annotation: DictionaryObject) -> None:
    if annotation.get("/Subtype") != "/Link" or "/AA" in annotation:
        raise InvalidMediaError
    if "/A" in annotation:
        action = annotation["/A"]
        if (
            not isinstance(action, DictionaryObject)
            or action.get("/S") not in ("/GoTo", "/URI")
            or "/Next" in action
        ):
            raise InvalidMediaError
        if action.get("/S") == "/URI" and not str(action.get("/URI")).lower().startswith(
            ("https://", "http://", "mailto:")
        ):
            raise InvalidMediaError


def inspect_media(data: bytes, mime: str) -> tuple[int | None, int | None]:
    if mime == "application/pdf":
        inspect_pdf(data)
        return None, None
    formats = {"image/png": "PNG", "image/webp": "WEBP", "image/jpeg": "JPEG", "image/gif": "GIF"}
    expected = formats[mime]
    with Image.open(BytesIO(data), formats=[expected]) as image:
        if max(image.size) > MAX_EDGE or image.width * image.height > MAX_PIXELS:
            raise InvalidMediaError
        image.verify()
    with Image.open(BytesIO(data), formats=[expected]) as image:
        remaining = MAX_PIXELS
        size = image.size
        for frame in range(MAX_FRAMES + 1):
            try:
                image.seek(frame)
            except EOFError:
                return size
            remaining -= image.width * image.height
            if remaining < 0 or max(image.size) > MAX_EDGE:
                raise InvalidMediaError
            image.load()
    raise InvalidMediaError


def reference_jpeg(data: bytes, mime: str) -> bytes:
    if mime not in {"image/jpeg", "image/png", "image/webp"}:
        raise InvalidMediaError
    inspect_media(data, mime)
    with Image.open(BytesIO(data)) as image:
        if getattr(image, "is_animated", False):
            raise InvalidMediaError
        image.thumbnail((1536, 1536), Image.Resampling.LANCZOS)
        ImageOps.exif_transpose(image, in_place=True)
        pixels = image.convert("RGBA")
        clean = Image.new("RGB", image.size, "white")
        clean.paste(pixels, mask=pixels.getchannel("A"))
        output = BytesIO()
        clean.save(output, "JPEG", quality=90)
        return output.getvalue()


def main() -> None:
    memory = 512 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_CPU, (8, 8))
    data = sys.stdin.buffer.read()
    if sys.argv[2:] == ["reference"]:
        sys.stdout.buffer.write(reference_jpeg(data, sys.argv[1]))
        return
    result = inspect_media(data, sys.argv[1])
    sys.stdout.write(json.dumps(result))


if __name__ == "__main__":
    main()
