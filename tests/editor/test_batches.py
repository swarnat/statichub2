"""Mehrere Werkzeugaufrufe einer Modellantwort, wie bei lokalen Chat-Completions-Servern."""

import json
from unittest.mock import Mock

import pytest

from apps.editor.harness import MAX_CALLS_PER_REPLY, Harness, HarnessError, Json
from apps.editor.text_api import _validated_calls


def tool(key: str, name: str, **args: str) -> Json:
    return {
        "id": key,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def read(path: str) -> Json:
    return tool("read-" + path, "read_file", path=path)


def edit(path: str, old: str = "2025") -> Json:
    return tool("edit-" + path, "replace_text", path=path, old=old, new="2026")


def simulate(*groups: list[Json], allowed: list[str] | None = None) -> tuple[Json, list[Json]]:
    gateway = Mock(
        side_effect=[{"calls": _validated_calls(group, images=True)} for group in groups]
    )
    job = {
        "sources": {"a.html": "A 2025", "b.html": "B 2025"},
        "allowed": allowed,
        "changes": {},
        "instructions": "Update the footer.",
        "task": {},
        "media": [],
        "images": True,
    }
    harness = Harness(job, gateway)
    result = harness.run()
    assert all(c.args[0]["kind"] == "text" for c in gateway.call_args_list)
    return result, harness.history


FINISH = tool("done", "finish", summary="Fertig.")
ASK = tool("ask", "ask_user", question="Wie weiter?")


def test_multiple_reads_and_writes_keep_call_ids():
    result, messages = simulate(
        [read("a.html"), read("b.html")], [edit("a.html"), edit("b.html")], [FINISH]
    )
    assert result["changes"] == {"a.html": "A 2026", "b.html": "B 2026"}
    assert [m["role"] for m in messages[2:]] == ["assistant", "tool", "tool"] * 2
    assert [m["tool_call_id"] for m in messages if m["role"] == "tool"] == [
        "read-a.html",
        "read-b.html",
        "edit-a.html",
        "edit-b.html",
    ]
    assert json.loads(messages[3]["content"])["content"] == "A 2025"
    assert json.loads(messages[4]["content"])["content"] == "B 2025"


@pytest.mark.parametrize(("allowed", "old"), [(None, "missing"), (["a.html"], "2025")])
def test_failed_batch_restores_changes_and_read_hashes(allowed, old):
    result, messages = simulate(
        [read("a.html"), read("b.html")],
        [edit("a.html"), edit("b.html", old)],
        [edit("a.html")],
        [FINISH],
        allowed=allowed,
    )
    assert all("rolled back" in message["content"] for message in messages[6:8])
    assert json.loads(messages[-1]["content"]) == {"ok": True}
    assert result["changes"] == {"a.html": "A 2026"}


@pytest.mark.parametrize(
    "second",
    [
        read("b.html"),
        FINISH,
        ASK,
        tool("change", "replace_file", path="a.html", expected_sha256="hash", content="bad"),
        tool("img", "generate_image", prompt="A beach", filename="beach"),
        tool("extend", "request_scope_extension", path="b.html", question="Erlauben?"),
    ],
)
def test_mixed_or_overlapping_batch_is_rejected_as_a_whole(second):
    result, messages = simulate([read("a.html")], [edit("a.html"), second], [ASK])
    assert result["changes"] == {}
    assert all("No calls executed" in message["content"] for message in messages[-2:])


@pytest.mark.parametrize(
    "calls",
    [
        [],
        [read("a.html"), read("a.html")],
        [read(str(i)) for i in range(MAX_CALLS_PER_REPLY + 1)],
        [read("a.html"), tool("bad", "not_a_tool")],
    ],
)
def test_invalid_batch(calls):
    with pytest.raises(HarnessError):
        _validated_calls(calls, images=False)
