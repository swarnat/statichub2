"""Werkzeugaufrufe in Worten, gekürzt und ohne bekannte Schlüsselmuster."""

import json

import pytest
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from apps.editor import steps, trace
from apps.editor.models import EditRun, PromptVersion, Purpose
from tests.editor.browser_coverage import portal_coverage


@pytest.mark.parametrize(
    ("name", "args", "text"),
    [
        ("list_files", {}, "Sieht sich die Dateien in der Website an"),
        ("read_file", {"path": "a.md"}, "Liest a.md"),
        (
            "read_file",
            {"path": "a.md", "start_line": "1", "end_line": "50"},
            "Liest a.md, Zeilen 1 bis 50",
        ),
        ("read_file", {"path": "a.md", "start_line": "9"}, "Liest a.md, ab Zeile 9"),
        ("read_file", {"path": "a.md", "offset": "90"}, "Liest a.md, nächster Abschnitt"),
        ("search_text", {"text": "2025"}, "Sucht „2025“"),
        ("replace_text", {"path": "a.md", "old": "x", "new": "y"}, "Ändert a.md: „x“ → „y“"),
        ("create_file", {"path": "b.md", "content": "geheim"}, "Legt b.md an"),
        ("other", {}, "other"),
    ],
)
def test_describe(name, args, text):
    entry = steps.record(name, args)
    assert steps.describe(entry) == text
    assert "geheim" not in json.dumps(entry)


@pytest.mark.parametrize(
    ("raw", "text"),
    [
        ('{"ok": true}', "Erledigt"),
        ('{"error": "Nein"}', "Nicht ausgeführt: Nein"),
        ('{"content": "a\\n b", "offset": 0}', "a b"),
        ('{"content": ""}', "Leere Datei"),
        ("[]", "Keine Treffer"),
        ('["a.md"]', "1 Eintrag: a.md"),
        (
            '{"items": [{"path": "a.md", "line": 3}], "next_offset": 5}',
            "1 Eintrag: a.md (Zeile 3), …",
        ),
        (json.dumps([str(n) for n in range(9)]), "9 Einträge: 0, 1, 2, 3, 4, 5, 6, 7, …"),
        ('{"url": "/media/a.png", "width": 3}', "/media/a.png"),
        ('{"x": 1}', '{"x": 1}'),
        ("kein JSON", "kein JSON"),
        ("3", "3"),
    ],
)
def test_answer(raw, text):
    assert steps.answer(raw) == text


def test_limits():
    assert len(steps.answer(json.dumps({"content": "a" * 9000}))) == steps.MAX_ANSWER
    entry = steps.record("replace_text", {"path": "a", "old": "b" * 9000, "new": ""})
    assert len(entry["args"]["old"]) == steps.MAX_VALUE


@pytest.fixture
def run(client, site, data):
    # Ein vorheriger Browsertest leert auch die Vorlagen aus den Migrationen.
    for purpose in set(Purpose.values) - set(
        PromptVersion.objects.values_list("purpose", flat=True)
    ):
        PromptVersion.objects.create(purpose=purpose, text="Test")
    client.post(reverse("portal:editor", args=[site.domain.uuid]), {**data, "action": "start"})
    run = EditRun.objects.get()
    first = trace.Trace(run, site.text_profile)
    arguments = {"path": "index.html", "text": "Bearer beispiel"}
    first.calls([{"function": {"name": "search_text", "arguments": json.dumps(arguments)}}])
    first.finish()
    second = trace.Trace(run, site.text_profile)
    second.results(
        [{"role": "tool", "content": json.dumps({"content": "<b>Hallo</b> password=xyz"})}]
    )
    second.finish()
    return run


def test_portal_shows_steps(run, client, site):
    html = client.get(reverse("portal:editor", args=[site.domain.uuid])).content.decode()
    assert "Sucht „" in html
    assert "Antwort: &lt;b&gt;Hallo&lt;/b&gt;" in html
    assert "beispiel" not in html
    assert "xyz" not in html
    assert 'id="editor-trace"' in html


def test_mismatched_answers_are_left_out(run):
    entries = list(trace.available(run))
    entries[1].info["answers"] = ["a", "b"]
    assert trace.steps(entries)[0].steps[0]["answer"] == ""
    assert trace.steps(entries)[1].steps == []


@pytest.mark.browser
def test_open_details_survive_polling(live_server, run, client, site):
    host = "admin.example.net"
    base = f"http://{host}:{live_server.thread.port}"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=[f"--host-resolver-rules=MAP {host} 127.0.0.1"])
        page = browser.new_page()
        page.context.add_cookies(
            [{"name": "sessionid", "value": client.cookies["sessionid"].value, "url": base}]
        )
        with portal_coverage(page, "details", "details.js"):
            page.goto(f"{base}/domains/{site.domain.uuid}/editor/")
            protocol = page.locator("#editor-trace")
            expect(protocol).not_to_have_attribute("open", "")
            # Der Verweis in der Übersicht öffnet das zugeklappte Protokoll.
            page.get_by_role("link", name="KI-Protokoll mit 2 Einträgen").click()
            expect(protocol).to_have_attribute("open", "")
            page.evaluate("document.querySelector('#editor-trace').dataset.old = '1'")
            with page.expect_response(lambda response: "/editor/" in response.url, timeout=9000):
                pass
            expect(page.locator("#editor-trace[data-old]")).to_have_count(0)
            expect(protocol).to_have_attribute("open", "")
            expect(page.locator("#editor-tech")).not_to_have_attribute("open", "")
        browser.close()
