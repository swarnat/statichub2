"""Begrenzte Lesezugriffe im isolierten Runner."""

import json
from collections.abc import Iterable, Iterator
from typing import Any

from .budget import tokens
from .workspace import Workspace

Json = dict[str, Any]
PAGE = 60
MARGIN = 96
MIN_BUDGET = 256


def page(items: Iterable[object], offset: str, budget: int) -> list[object] | Json:
    selected: list[object] = []
    remaining = budget - MARGIN
    for index, item in enumerate(items):
        if index < int(offset):
            continue
        remaining -= tokens(json.dumps(item, ensure_ascii=False)) + 2
        if remaining < 0 and not selected:
            return {"error": "Entry too long. Narrow the query.", "next_offset": index + 1}
        if len(selected) == PAGE or remaining < 0:
            return {"items": selected, "next_offset": index}
        selected.append(item)
    return selected


def directory(workspace: Workspace, directory: str = "") -> Iterator[str]:
    prefix = "" if directory in {"", ".", "/"} else directory.rstrip("/") + "/"
    return (path for path in workspace.list_readable() if path.startswith(prefix))


def matches(workspace: Workspace, text: str, path: str = "") -> Iterator[Json]:
    if not text:
        raise ValueError("Leere Suche.")
    newlines = text.count("\n")
    for name in [path] if path else workspace.list_readable():
        content = workspace.peek(name).content
        start = 0
        line = 1
        while (pos := content.find(text, start)) >= 0:
            line += content.count("\n", start, pos)
            yield {
                "path": name,
                "line": line,
                "offset": pos,
                "snippet": content[max(0, pos - 80) : pos + 160],
            }
            start = pos + len(text)
            line += newlines


def _line_start(content: str, line: int) -> int:
    if line < 1:
        raise ValueError("Ungültige Zeilennummer.")
    pos = 0
    for _ in range(line - 1):
        pos = content.index("\n", pos) + 1
    return pos


class Reader:
    def __init__(self, workspace: Workspace, lines: int) -> None:
        self.workspace = workspace
        self.lines = lines
        self.seen: dict[str, tuple[str, int]] = {}

    def read(
        self, path: str, budget: int, start_line: str = "1", end_line: str = "", offset: str = "0"
    ) -> Json:
        if budget < MIN_BUDGET:
            raise ValueError("Zu wenig Platz für einen Ausschnitt.")
        item = self.workspace.peek(path)
        content = item.content
        start = max(int(offset), _line_start(content, int(start_line)))
        line = content.count("\n", 0, start) + 1
        count = min(self.lines, int(end_line) - line + 1) if end_line else self.lines
        if count < 1 or (start and start >= len(content)):
            raise ValueError("Ungültiger Ausschnitt.")
        chunk = content[start : start + budget * 5]
        parts = chunk.split("\n", count)
        if len(parts) > count:
            chunk = "\n".join(parts[:count]) + "\n"
        while tokens(json.dumps(chunk, ensure_ascii=False)) > budget - 160:
            chunk = chunk[: len(chunk) * 3 // 4]
        end = start + len(chunk)
        self.workspace.read_file(path)
        sha, previous = self.seen.get(path, ("", 0))
        covered = previous if sha == item.sha256 else 0
        if start <= covered:
            covered = max(covered, end)
        self.seen[path] = (item.sha256, covered)
        result: Json = {"content": chunk, "start_line": line, "offset": start}
        if covered == len(content):
            result["sha256"] = item.sha256
        if end < len(content):
            result["next_offset"] = end
        return result

    def whole_file(self, path: str, expected_sha256: str, content: str) -> None:
        current = self.workspace.peek(path)
        if self.seen.get(path) != (current.sha256, len(current.content)):
            raise ValueError("Datei zuerst vollständig lesen.")
        self.workspace.replace_file(path, expected_sha256, content)
