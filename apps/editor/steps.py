"""Werkzeugaufrufe der KI für Menschen beschreiben. Alle Angaben sind gekürzt."""

import json
from typing import Any

MAX_VALUE = 160
MAX_ANSWER = 400
MAX_NAMES = 8
LONG = {"content"}  # Vollständige Dateien stehen schon im Quellvergleich.


def clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def record(name: str, args: dict[str, str]) -> dict[str, Any]:
    """Kompakter Eintrag für das Protokoll."""
    short = {k: clip(v, MAX_VALUE) for k, v in args.items() if k not in LONG}
    return {"tool": name, "args": short}


def _lines(args: dict[str, str]) -> str:
    start, end = args.get("start_line"), args.get("end_line")
    if start and end:
        return f", Zeilen {start} bis {end}"
    if start:
        return f", ab Zeile {start}"
    return ", nächster Abschnitt" if args.get("offset", "0") != "0" else ""


def describe(step: dict[str, Any]) -> str:
    name, args = step["tool"], step["args"]
    path = args.get("path", "")
    texts = {
        "list_files": f"Sieht sich die Dateien in {args.get('directory') or 'der Website'} an",
        "read_file": f"Liest {path}{_lines(args)}",
        "search_text": f"Sucht „{args.get('text', '')}“" + (f" in {path}" if path else ""),
        "replace_text": f"Ändert {path}: „{args.get('old', '')}“ → „{args.get('new', '')}“",
        "replace_file": f"Schreibt {path} neu",
        "create_file": f"Legt {path} an",
        "list_media": "Sieht sich die Medien des Entwurfs an",
        "generate_image": f"Erzeugt ein Bild: {args.get('prompt', '')}",
        "ask_user": "Stellt eine Rückfrage",
        "finish": "Schließt die Bearbeitung ab",
    }
    return texts.get(name, name)


def _name(item: object) -> str:
    if isinstance(item, dict):
        place = item.get("path") or item.get("url") or item.get("resource") or ""
        return f"{place} (Zeile {item['line']})" if "line" in item else str(place)
    return str(item)


def answer(raw: str) -> str:
    """Ergebnis eines Werkzeugs in einem kurzen Text."""
    try:
        value = json.loads(raw)
    except ValueError:
        value = raw
    if isinstance(value, list):
        text = _listing(value, more=False)
    elif isinstance(value, dict) and isinstance(value.get("items"), list):
        text = _listing(value["items"], more="next_offset" in value)
    elif isinstance(value, dict):
        text = _single(value) or raw
    else:
        text = raw
    return clip(text, MAX_ANSWER)


def _single(value: dict[str, Any]) -> str:
    if "error" in value:
        return f"Nicht ausgeführt: {value['error']}"
    if value.get("ok") is True:
        return "Erledigt"
    if isinstance(value.get("content"), str):
        return value["content"].strip() or "Leere Datei"
    return _name(value)


def _listing(value: list[Any], *, more: bool) -> str:
    if not value:
        return "Keine Treffer"
    names = ", ".join(_name(item) for item in value[:MAX_NAMES])
    rest = ", …" if more or len(value) > MAX_NAMES else ""
    count = "1 Eintrag" if len(value) == 1 else f"{len(value)} Einträge"
    return f"{count}: {names}{rest}"
