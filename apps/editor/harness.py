"""Netzwerkfreier Harness. Der Worker vermittelt alle externen Aktionen."""

import json
from collections.abc import Callable
from typing import Any

from .workspace import Workspace, source_path

Json = dict[str, Any]
Gateway = Callable[[Json], Json]
Action = tuple[str, dict[str, str]]
MAX_CALLS_PER_REPLY = 8
WRITES = {"replace_text", "replace_file", "create_file"}
READ_ONLY = {"read_file", "list_files", "search_text", "list_media"}
MAX_TURNS = 100
MAX_MESSAGE = 8000
MAX_ARGUMENT = 5 * 1024 * 1024
TOOLS = {
    "list_files": ("List available source file paths.", ()),
    "read_file": ("Read a UTF-8 source file and its current SHA-256.", ("path",)),
    "search_text": ("Find paths containing an exact nonempty string.", ("text",)),
    "replace_text": (
        "After reading, replace one unique occurrence in an authorized file.",
        ("path", "old", "new"),
    ),
    "replace_file": (
        "Replace a previously read file only with its current hash.",
        ("path", "expected_sha256", "content"),
    ),
    "create_file": ("Create a new source file in the authorized scope.", ("path", "content")),
    "list_media": ("List URL paths and metadata of private draft media.", ()),
    "generate_image": (
        "Generate one image. Use an English prompt and a descriptive filename stem.",
        ("prompt", "filename"),
    ),
    "ask_user": ("Pause for clarification. Ask one concrete question in German.", ("question",)),
    "request_scope_extension": (
        "Ask in German for permission to edit one additional source file.",
        ("path", "question"),
    ),
    "finish": ("Return a German summary of completed edits for human review.", ("summary",)),
}


class HarnessError(Exception):
    """Nur feste Meldungen zwischen Worker und Harness."""


def tools(*, images: bool) -> list[Json]:
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": {k: {"type": "string"} for k in keys},
                    "required": list(keys),
                    "additionalProperties": False,
                },
            },
        }
        for name, (description, keys) in TOOLS.items()
        if images or name != "generate_image"
    ]


def parse_call(call: Json, *, images: bool) -> tuple[str, dict[str, str]]:
    function = call["function"]
    name = function["name"]
    args = json.loads(function["arguments"])
    if (
        name not in TOOLS
        or (name == "generate_image" and not images)
        or not isinstance(args, dict)
        or set(args) != set(TOOLS[name][1])
        or any(
            not isinstance(value, str) or len(value) > MAX_ARGUMENT or "\x00" in value
            for value in args.values()
        )
    ):
        raise HarnessError("Unzulässiger Werkzeugaufruf.")
    return name, args


def restore(
    sources: dict[str, str], allowed: list[str] | None, changes: dict[str, str], kind: str = ""
) -> Workspace:
    """Prüft auch gespeicherte oder vom Runner gelieferte Änderungen erneut."""
    workspace = Workspace(
        sources, writable=None if allowed is None else frozenset(allowed), kind=kind
    )
    for path, content in changes.items():
        if path in sources:
            workspace.replace_file(path, workspace.read_file(path).sha256, content)
        else:
            workspace.create_file(path, content)
    return workspace


class Harness:
    def __init__(self, job: Json, gateway: Gateway) -> None:
        self.workspace = restore(
            job["sources"], job["allowed"], job["changes"], job.get("project_type", "")
        )
        self.job = job
        self.gateway = gateway
        self.media = job["media"]
        self.history: list[Json] = [
            {"role": "system", "content": job["instructions"]},
            {"role": "user", "content": json.dumps(job["task"], ensure_ascii=False)},
        ]

    def _invoke(self, name: str, args: dict[str, str]) -> object:
        if name == "list_media":
            return self.media
        if name == "generate_image":
            generated = self.gateway({"kind": "image", "args": args})
            if "url" in generated:
                self.media.append(generated)
            return generated
        if name == "read_file":
            item = self.workspace.read_file(args["path"])
            return {"content": item.content, "sha256": item.sha256}
        actions: dict[str, Callable[..., object]] = {
            "list_files": self.workspace.list_files,
            "search_text": self.workspace.search_text,
            "create_file": self.workspace.create_file,
            "replace_text": self.workspace.replace_text,
            "replace_file": self.workspace.replace_file,
        }
        result = actions[name](**args)
        return {"ok": True} if result is None else result

    def _stop(self, name: str, args: dict[str, str]) -> Json:
        message = args.get("summary", args.get("question", "")).strip()
        if not message or len(message) > MAX_MESSAGE:
            raise HarnessError("Ungültige Rückfrage oder Zusammenfassung.")
        path = args.get("path", "")
        if name == "request_scope_extension":
            source_path(path, self.workspace.kind)
        changes = self.workspace.changes()
        if name == "finish" and not changes:
            raise HarnessError("Kein geänderter Quelltext im Vorschlag.")
        return {
            "kind": "result",
            "action": name,
            "message": message,
            "path": path,
            "changes": changes,
        }

    def _output(self, name: str, args: dict[str, str]) -> object:
        try:
            return self._invoke(name, args)
        except PermissionError:
            return {"error": "Outside authorized scope. Request permission first."}
        except (KeyError, ValueError, FileExistsError):
            return {"error": "Invalid path, content or match. Read the file again before editing."}

    def _outputs(self, actions: list[Action]) -> list[object]:
        if len(actions) == 1 or all(name in READ_ONLY for name, _ in actions):
            return [self._output(*action) for action in actions]
        paths = {args["path"] for name, args in actions if name in WRITES}
        if len(paths) != len(actions):
            return [{"error": "No calls executed. Retry one function per response."}] * len(actions)

        try:
            with self.workspace.atomic():
                return [self._invoke(*action) for action in actions]
        except PermissionError:
            error = "Batch rolled back. Outside authorized scope. Request permission first."
        except (KeyError, ValueError, FileExistsError):
            error = "Batch rolled back. Read the files again and retry one edit at a time."
        return [{"error": error}] * len(actions)

    def run(self) -> Json:
        for _ in range(MAX_TURNS):
            reply = self.gateway({"kind": "text", "messages": self.history})
            calls = reply["calls"]
            actions = [parse_call(call, images=self.job["images"]) for call in calls]
            if len(actions) == 1 and actions[0][0] in {
                "ask_user",
                "request_scope_extension",
                "finish",
            }:
                return self._stop(*actions[0])
            self.history.append({"role": "assistant", "content": None, "tool_calls": calls})
            for call, output in zip(calls, self._outputs(actions), strict=True):
                self.history.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": json.dumps(output, ensure_ascii=False),
                    }
                )
        raise HarnessError("Maximale Zahl der Werkzeugaufrufe erreicht.")
