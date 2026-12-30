"""Netzwerkfreier Harness. Der Worker vermittelt alle externen Aktionen."""

import json
from collections.abc import Callable
from typing import Any

from .reading import MIN_BUDGET, Reader, directory, matches, page
from .workspace import ReadOnlyError, Workspace, source_path

Json = dict[str, Any]
Gateway = Callable[[Json], Json]
Action = tuple[str, dict[str, str]]
MAX_CALLS_PER_REPLY = 8
WRITES = {"replace_text", "replace_file", "create_file"}
READ_ONLY = {"read_file", "list_files", "search_text", "list_media"}
MAX_TURNS = 1000
MAX_MESSAGE = 8000
MAX_ARGUMENT = 5 * 1024 * 1024
OPTIONAL = {
    "list_files": ("directory", "offset"),
    "read_file": ("start_line", "end_line", "offset"),
    "search_text": ("path", "offset"),
    "list_media": ("offset",),
}
NUMBERS = {"offset", "start_line", "end_line"}
TOOLS = {
    "list_files": ("List source paths below directory. Paginate with next_offset.", ()),
    "read_file": (
        (
            "Read a bounded UTF-8 excerpt. Lines are 1-based inclusive. Resume with "
            "next_offset (character offset). SHA-256 after complete sequential read."
        ),
        ("path",),
    ),
    "search_text": (
        (
            "Find exact text with paths, line numbers and snippets. Optional file path. "
            "Paginate with next_offset."
        ),
        ("text",),
    ),
    "replace_text": (
        "After reading, replace one unique occurrence in an authorized file.",
        ("path", "old", "new"),
    ),
    "replace_file": (
        "Replace a previously read file only with its current hash.",
        ("path", "expected_sha256", "content"),
    ),
    "create_file": ("Create a new source file in the authorized scope.", ("path", "content")),
    "list_media": ("List draft media metadata. Paginate with next_offset.", ()),
    "generate_image": (
        "Generate one image. Use an English prompt and a descriptive filename stem.",
        ("prompt", "filename"),
    ),
    "ask_user": (
        "Pause for clarification. Ask one concrete question in German Markdown.",
        ("question",),
    ),
    "request_scope_extension": (
        "Ask in German Markdown for permission to edit one additional source file.",
        ("path", "question"),
    ),
    "finish": (
        "Return a German Markdown summary of completed edits for human review.",
        ("summary",),
    ),
}


READ_ONLY_PATH = (
    "This file is read-only and permission cannot be granted. Override a Hugo theme file by "
    "creating the same path without the themes/<name>/ prefix, for example in layouts/."
)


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
                    "properties": {
                        k: (
                            {"type": "integer", "minimum": 0 if k == "offset" else 1}
                            if k in NUMBERS
                            else {"type": "string"}
                        )
                        for k in (*keys, *OPTIONAL.get(name, ()))
                    },
                    "required": list(keys),
                    "additionalProperties": False,
                },
            },
        }
        for name, (description, keys) in TOOLS.items()
        if images or name != "generate_image"
    ]


def _argument(key: str, value: object) -> str:
    if key in NUMBERS:
        if type(value) is int and int(key != "offset") <= value <= MAX_ARGUMENT:
            return str(value)
    elif isinstance(value, str) and len(value) <= MAX_ARGUMENT and "\x00" not in value:
        return value
    raise HarnessError("Unzulässiger Werkzeugparameter.")


def parse_call(call: Json, *, images: bool) -> tuple[str, dict[str, str]]:
    function = call["function"]
    name = function["name"]
    args = json.loads(function["arguments"])
    if (
        name not in TOOLS
        or (name == "generate_image" and not images)
        or not isinstance(args, dict)
        or not set(TOOLS[name][1]) <= args.keys()
        or args.keys() - set(TOOLS[name][1]) - set(OPTIONAL.get(name, ()))
    ):
        raise HarnessError("Unzulässiger Werkzeugaufruf.")
    return name, {key: _argument(key, value) for key, value in args.items()}


def restore(
    sources: dict[str, str],
    allowed: list[str] | None,
    changes: dict[str, str],
    kind: str = "",
    references: dict[str, str] | None = None,
) -> Workspace:
    """Prüft auch gespeicherte oder vom Runner gelieferte Änderungen erneut."""
    workspace = Workspace(
        sources,
        writable=None if allowed is None else frozenset(allowed),
        kind=kind,
        references=references,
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
            job["sources"],
            job["allowed"],
            job["changes"],
            job.get("project_type", ""),
            job.get("references"),
        )
        self.reader = Reader(self.workspace, job.get("read_lines", 200))
        self.budget = job.get("tool_tokens", 4000)
        self.job = job
        self.gateway = gateway
        self.media = job["media"]
        self.history: list[Json] = [
            {"role": "system", "content": job["instructions"]},
            {"role": "user", "content": json.dumps(job["task"], ensure_ascii=False)},
            *job.get("history", []),
        ]
        for path, (digest, offset) in job.get("seen", {}).items():
            item = self.workspace.peek(path)
            if item.sha256 == digest and 0 <= offset <= len(item.content):
                self.workspace.read_file(path)
                self.reader.seen[path] = (digest, offset)

    def _pause(self) -> Json:
        task = json.loads(self.history[1]["content"])
        return {
            "kind": "result",
            "action": "pause",
            "changes": self.workspace.changes(),
            "history": self.history[2:],
            "summary": task.get("workspace_summary", []),
            "seen": self.reader.seen,
        }

    def _invoke(self, name: str, args: dict[str, str]) -> object:
        if name == "list_media":
            return page(self.media, args.get("offset", "0"), self.budget)
        if name == "generate_image":
            generated = self.gateway({"kind": "image", "args": args})
            if "url" in generated:
                self.media.append(generated)
            return generated
        if name == "read_file":
            return self.reader.read(budget=self.budget, **args)
        if name == "list_files":
            return page(
                directory(self.workspace, args.get("directory", "")),
                args.get("offset", "0"),
                self.budget,
            )
        if name == "search_text":
            return page(
                matches(self.workspace, args["text"], args.get("path", "")),
                args.get("offset", "0"),
                self.budget,
            )
        actions: dict[str, Callable[..., object]] = {
            "create_file": self.workspace.create_file,
            "replace_text": self.workspace.replace_text,
            "replace_file": self.reader.whole_file,
        }
        result = actions[name](**args)
        return {"ok": True} if result is None else result

    def _stops(self, name: str, args: dict[str, str]) -> bool:
        if name == "request_scope_extension":
            # Eine Freigabe für schreibgeschützte Dateien kann niemand erteilen.
            return not self.workspace.is_reference(args["path"])
        return name in {"ask_user", "finish"}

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
        except ReadOnlyError:
            return {"error": READ_ONLY_PATH}
        except PermissionError:
            return {"error": "Outside authorized scope. Request permission first."}
        except (KeyError, ValueError, FileExistsError):
            return {"error": "Invalid path, content or match. Read the file again before editing."}

    def _outputs(self, actions: list[Action]) -> list[object]:
        if actions[0][0] == "request_scope_extension" and len(actions) == 1:
            return [{"error": READ_ONLY_PATH}]
        if len(actions) == 1 or all(name in READ_ONLY for name, _ in actions):
            return [self._output(*action) for action in actions]
        paths = {args["path"] for name, args in actions if name in WRITES}
        if len(paths) != len(actions):
            return [{"error": "No calls executed. Retry one function per response."}] * len(actions)

        try:
            with self.workspace.atomic():
                return [self._invoke(*action) for action in actions]
        except ReadOnlyError:
            error = "Batch rolled back. " + READ_ONLY_PATH
        except PermissionError:
            error = "Batch rolled back. Outside authorized scope. Request permission first."
        except (KeyError, ValueError, FileExistsError):
            error = "Batch rolled back. Read the files again and retry one edit at a time."
        return [{"error": error}] * len(actions)

    def run(self) -> Json:
        for _ in range(MAX_TURNS):
            reply = self.gateway({"kind": "text", "messages": self.history})
            if reply.get("pause_now"):
                return self._pause()
            calls = reply["calls"]
            if "history" in reply:
                self.history = reply["history"]
            self.budget = max(
                MIN_BUDGET,
                min(self.job.get("tool_tokens", 4000), reply.get("available", 32000) // len(calls)),
            )
            actions = [parse_call(call, images=self.job["images"]) for call in calls]
            if len(actions) == 1 and self._stops(*actions[0]):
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
            if reply.get("pause_after"):
                return self._pause()
        return self._pause()
