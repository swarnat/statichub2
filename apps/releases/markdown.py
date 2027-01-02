"""Fremdes Markdown für Hugo entschärfen.

Hugo baut häufig mit `unsafe: true` und wertet Shortcodes aus. Übrig bleiben dürfen
nur Markdown ohne HTML, ohne Hugo-Kürzel und ohne Links, die etwas ausführen.
Alle Muster laufen in linearer Zeit, denn die Texte kommen von außen.
"""

import re

_SAFE = r"(?:https?:|mailto:|tel:|/)"
_AUTOLINK = re.compile(r"<(https?://[^\s<>]+|[^\s<>@]+@[^\s<>@]+)>")
_TAG = re.compile(r"<[a-zA-Z/!?][^<>]*>")
_TAG_START = re.compile(r"<(?=[a-zA-Z/!?])")
_LINK = re.compile(rf"\]\((?!\s?{_SAFE})[^()\s]*\)", re.IGNORECASE)
# Was die vorige Regel nicht erfasst, verliert nur seine Bedeutung als Link.
_LINK_START = re.compile(rf"\]\((?!{_SAFE})", re.IGNORECASE)
_REFERENCE = re.compile(rf"\]:(?![ \t]?{_SAFE})", re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_BULLET = re.compile(r"^[^\S\n]*[•·][^\S\n]*")
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")
_BLOCK = re.compile(r"^\s*[#>|]")


def clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\u00a0", " ")
    text = _CONTROL.sub("", text)
    text = _AUTOLINK.sub(r"\1", text)
    text = _TAG.sub("", text)
    text = _LINK.sub("]", text)
    text = _LINK_START.sub("] (", text)
    text = _REFERENCE.sub("] :", text)
    text = text.replace("** **", " ")
    text = "\n".join(_keep_breaks(_rows(text)))
    # Zuletzt, damit kein vorheriger Schritt wieder ein Tag oder Kürzel zusammensetzt.
    text = _TAG_START.sub("< ", text)
    return re.sub(r"\{(?=\{)", "{ ", text)


def title(text: str) -> str:
    return " ".join(clean(text).replace("\\\n", " ").split())


def _rows(text: str) -> list[str]:
    """Zeilen ohne Rand und mit höchstens einer Leerzeile.

    Ein Backslash in einer sonst leeren Zeile ist in ChurchTools eine Leerzeile.
    """
    rows: list[str] = []
    for line in text.split("\n"):
        row = _BULLET.sub("- ", line.rstrip())
        if row.strip() == "\\":
            row = ""
        if not row and rows:
            rows[-1] = rows[-1].rstrip("\\").rstrip()
        if row or (rows and rows[-1]):
            rows.append(row)
    if rows:
        rows[-1] = rows[-1].rstrip("\\").rstrip()
    while rows and not rows[-1]:
        rows.pop()
    return rows


def _keep_breaks(rows: list[str]) -> list[str]:
    """Markdown verbände einfache Zeilenwechsel sonst zu einem Absatz."""
    result = []
    for row, after in zip(rows, [*rows, ""][1:], strict=True):
        ending = ""
        if row and after and not row.endswith("\\"):
            here, following = bool(_ITEM.match(row)), bool(_ITEM.match(after))
            if here != following:
                ending = "\n"
            elif not here and not _BLOCK.match(row) and not _BLOCK.match(after):
                ending = "\\"
        result.append(row + ending)
    return result
