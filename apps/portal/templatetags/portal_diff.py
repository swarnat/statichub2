"""Quellcode-Änderungen für die Anzeige nach Dateien und Zeilenart aufteilen."""

from dataclasses import dataclass, field

from django import template

register = template.Library()

_KINDS = {"+": "add", "-": "del", "@": "meta"}


@dataclass
class FileDiff:
    name: str
    lines: list[tuple[str, str]] = field(default_factory=list)


@register.filter
def diff_files(value: str) -> list[FileDiff]:
    """Zerlegt einen Unified Diff. Dateiköpfe stehen immer vor dem ersten Abschnitt `@@`."""
    files: list[FileDiff] = []
    lines = value.removesuffix("\n").split("\n")
    index = 0
    while index < len(lines):
        line = lines[index]
        following, section = [*lines[index + 1 : index + 3], "", ""][:2]
        if line.startswith("--- ") and following.startswith("+++ ") and section[:2] == "@@":
            name = following[4:] if following[4:] != "/dev/null" else line[4:]
            files.append(FileDiff(name.removeprefix("a/").removeprefix("b/").strip()))
            index += 2
            continue
        if not files:
            files.append(FileDiff(""))
        files[-1].lines.append((_KINDS.get(line[:1], ""), line))
        index += 1
    return files
