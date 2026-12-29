"""Lokale Schätzung für unbekannte Modellvokabulare. Kein Download im Runner."""

import json
import re
from typing import Any

# Kurze Wortstücke, Zifferngruppen, Einrückungen und einzelne Satzzeichen.
DEFAULT_FACTOR = 1.15
LEXEME = re.compile(r" ?[a-zA-Z_]{1,5}|\d{1,3}|[ \t]{1,6}|.", re.DOTALL | re.ASCII)
Json = dict[str, Any]


def tokens(text: str) -> int:
    return sum(1 for _ in LEXEME.finditer(text))


def cost(value: object) -> int:
    return tokens(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def _summary(group: list[Json], changed: set[str]) -> list[Json]:
    notes = []
    for call, output in zip(group[0]["tool_calls"], group[1:], strict=True):
        function = call["function"]
        args = json.loads(function["arguments"])
        path = args.get("path", "")
        name = function["name"]
        result = json.loads(output["content"])
        failed = isinstance(result, dict) and "error" in result
        note: Json = {"tool": name, "status": "failed" if failed else "ok"}
        if path:
            note["path"] = path
        if name == "read_file" and path in changed:
            output["content"] = '{"obsolete":true,"hint":"Read the current version if needed."}'
        if name in {"replace_file", "create_file", "replace_text"} and not failed:
            changed.add(path)
        if name == "generate_image" and not failed:
            note["url"] = result.get("url")
        notes.append(note)
    return notes


def _groups(history: list[Json]) -> list[list[Json]]:
    groups: list[list[Json]] = []
    for item in history[2:]:
        if item["role"] == "assistant":
            groups.append([item])
        elif groups and item["role"] == "tool":
            groups[-1].append(item)
        else:
            raise ValueError("Ungültige Werkzeughistorie.")
    return groups


def compact(history: list[Json], limit: int, hard: int, info: Json) -> None:
    """Nur vollständige Aufrufgruppen entfernen. Auftrag und Berechtigungen bleiben erhalten."""
    groups = _groups(history)
    if not groups:
        return
    original = cost(history)
    changed: set[str] = set()
    summaries = [_summary(group, changed) for group in reversed(groups)]
    current = cost(history)
    if current < original:
        info["obsolete_saved"] = original - current
    if current <= limit:
        return
    task = json.loads(history[1]["content"])
    notes = task.get("workspace_summary", [])
    removed = 0
    target = limit * 4 // 5
    while groups and current > target:
        if len(groups) == 1 and current <= hard:
            break
        current -= cost(groups.pop(0))
        notes.extend(summaries.pop())
        removed += 1
    if not removed:
        return
    notes = notes[-24:]
    while notes and cost(notes) > min(800, max(0, hard - current - 96)):
        notes.pop(0)
    if not groups:
        task["context_hint"] = "Last batch exceeded context. Retry a single smaller read."
    task["workspace_summary"] = notes
    task["previously_changed"] = sorted(set(task.get("previously_changed", [])) | changed)
    history[1] = {**history[1], "content": json.dumps(task, ensure_ascii=False)}
    history[2:] = [item for group in groups for item in group]
    info["removed_groups"] = removed
    info["saved"] = max(0, original - cost(history))
