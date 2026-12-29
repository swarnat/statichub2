"""Fenster für große Dateien und Verdichtung vollständiger Werkzeuggruppen."""

import json

import pytest

from apps.editor import budget, reading, text_api, trace
from apps.editor.harness import HarnessError, parse_call
from apps.editor.models import EditRun
from apps.editor.workspace import Workspace


def test_source_windows():
    path = "contact.html"
    content = "Anfang\n" + "ö" * 2800 + "\nFooter"
    workspace = Workspace({path: content}, writable=None)
    reader = reading.Reader(workspace, 1)
    assert reader.read(path, 256, start_line="3")["content"] == "Footer"
    digest = workspace.peek(path).sha256
    with pytest.raises(ValueError, match="vollständig"):
        reader.whole_file(path, digest, "oops")
    offset = 0
    pieces = []
    while True:
        part = reader.read(path, 256, offset=str(offset))
        assert budget.cost(part) <= 256
        pieces.append(part["content"])
        if "next_offset" not in part:
            break
        assert part["next_offset"] > offset
        offset = part["next_offset"]
    assert "".join(pieces) == content
    assert part["sha256"] == digest
    reader.whole_file(path, digest, "neu")
    assert workspace.changes() == {path: "neu"}
    with pytest.raises(ValueError, match="wenig"):
        reader.read(path, 100)
    with pytest.raises(ValueError, match="Zeilennummer"):
        reader.read(path, 256, start_line="0")
    with pytest.raises(ValueError, match="Ausschnitt"):
        reader.read(path, 256, offset="3000")


def test_pages_and_search():
    paths = {f"pages/{n}.html": "1\nKontakt\nKontakt" for n in range(68)}
    w = Workspace({**paths, "other.html": "Hallo"}, writable=None)
    first = reading.page(reading.directory(w, "pages"), "0", 4000)
    assert isinstance(first, dict)
    assert first["next_offset"] == 60
    assert first["items"] + reading.page(reading.directory(w, "pages/"), "60", 4000) == sorted(
        paths
    )
    assert "error" in reading.page(["x" * 5000], "0", 256)
    hits = list(reading.matches(w, "Kontakt", "pages/2.html"))
    assert [h["line"] for h in hits] == [2, 3]
    assert hits[0]["offset"] == 2
    assert "Kontakt" in hits[0]["snippet"]
    assert len(list(reading.matches(w, "Kontakt"))) == 136
    with pytest.raises(ValueError, match="Leere"):
        list(reading.matches(w, ""))


@pytest.mark.parametrize("offset", [-1, False, "12", None])
def test_bad_offset(offset):
    call = {"function": {"name": "list_files", "arguments": json.dumps({"offset": offset})}}
    with pytest.raises(HarnessError):
        parse_call(call, images=False)


def test_atomic_compaction():
    history: list[budget.Json] = [
        {"role": "system", "content": "instructions"},
        {"role": "user", "content": json.dumps({"dialog": ["Keep me"], "writable": ["one.html"]})},
    ]

    def append(*names: str) -> None:
        calls = [{"function": {"name": name, "arguments": '{"path":"one.html"}'}} for name in names]
        history.append({"role": "assistant", "tool_calls": calls})
        for name in names:
            result = (
                {"url": "/media/out.jpg"} if name == "generate_image" else {"content": "x" * 10000}
            )
            history.append({"role": "tool", "content": json.dumps(result)})

    append("generate_image")
    append("read_file", "search_text")
    append("replace_text")
    append("list_files")
    info: budget.Json = {}
    budget.compact(history, 3600, 5000, info)
    assert info["removed_groups"] == 3
    assert info["obsolete_saved"] > 0
    assert info["saved"] > 0
    assert [item["role"] for item in history] == ["system", "user", "assistant", "tool"]
    task = json.loads(history[1]["content"])
    assert task["previously_changed"] == task["writable"] == ["one.html"]
    assert task["dialog"] == ["Keep me"]
    assert task["workspace_summary"][0]["url"] == "/media/out.jpg"
    budget.compact(history, 10, 20, info)
    assert len(history) == 2
    assert json.loads(history[1]["content"])["dialog"] == ["Keep me"]
    history.append({"role": "invalid"})
    with pytest.raises(ValueError, match="Werkzeughistorie"):
        budget.compact(history, 10, 20, info)


def test_without_compaction(site, monkeypatch):
    profile = site.text_profile
    profile.auto_compact = False
    history = [{"role": "system", "content": "instructions"}, {"role": "user", "content": "{}"}]
    monkeypatch.setattr(
        "apps.editor.text_api.request",
        lambda *_: (
            b'{"choices":[{"message":{"tool_calls":[{"id":"done","type":"function","function":{"name":"list_files","arguments":"{}"}}]}}],"usage":{"total_tokens":6000,"prompt_tokens":5900}}'
        ),
    )
    log = trace.Trace(EditRun(), profile)
    text_api.complete(profile, history, images=False, trace=log)
    assert log.factor > budget.DEFAULT_FACTOR
    assert log.info["fixed"] == log.info["estimate"]
    assert log.info["reference_count"] == 0
    assert "removed_groups" not in log.info
