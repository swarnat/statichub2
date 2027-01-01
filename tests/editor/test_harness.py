"""Echte Unix-Socket-Kommunikation mit simulierten Git- und Modellantworten."""

import base64
import json
import subprocess
import sys
import time
from datetime import timedelta
from io import BytesIO
from unittest.mock import Mock

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection as db_connection
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.domains.models import DomainMembership
from apps.editor import agent, publish, review, runner, text_api, worker
from apps.editor.git import FinalError, GitError, Inventory, OutdatedError
from apps.editor.harness import HarnessError, Json, parse_call
from apps.editor.models import (
    EditDraft,
    EditReview,
    EditRun,
    EditSuggestion,
    ImageGenerationProfile,
    PromptVersion,
    Publication,
    Purpose,
    RepositoryCheck,
)
from apps.editor.workspace import Workspace
from apps.functions.crypto import encrypt, generate_key
from apps.releases import templates
from apps.releases.errors import InvalidArchiveError
from apps.reviews import isolated
from apps.reviews.browser_slot import BROWSER_LOCK
from apps.reviews.compare import parse_structure


def call(name: str, **args: str | int) -> Json:
    return {
        "id": "step",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


@pytest.fixture
def setup_run(site, socket_path, settings, monkeypatch):
    settings.EDITOR_ENDPOINTS = [site.text_profile.endpoint]
    settings.SECRETS_KEY = generate_key()
    site.text_profile.ciphertext = encrypt("text-key")
    site.text_profile.save()
    source = {"index.html": "Private home", "contact/index.html": "Hello", "style.css": "before"}
    inventory = Inventory("f" * 40, {}, site.probe.pages)

    reader = Mock()
    reader.checkout.return_value = (inventory, Workspace(source, writable=frozenset()), {})
    monkeypatch.setattr("apps.editor.agent.GitReader", Mock(return_value=reader))
    monkeypatch.setattr("apps.editor.review.GitReader", Mock(return_value=reader))
    calls = []
    connection = Mock()
    responses: list[Json] = []

    def record(method, path, body, headers):
        assert method == "POST"
        assert path == "/chat/completions"
        assert headers["Authorization"] == "Bearer text-key"
        calls.append(json.loads(body))

    connection.request.side_effect = record

    def respond():
        response = Mock(status=200)
        response.read.return_value = json.dumps(
            {
                "choices": [{"message": {"tool_calls": [responses.pop(0)]}}],
                "usage": {"total_tokens": 12},
            }
        ).encode()
        return response

    connection.getresponse.side_effect = respond
    monkeypatch.setattr("http.client.HTTPSConnection", Mock(return_value=connection))
    return calls, responses, inventory


@pytest.fixture
def url(site, data):
    return reverse("portal:editor", args=[site.domain.uuid])


def start(client: Client, url: str, data: Json) -> EditRun:
    res = client.post(url, {**data, "action": "start"}, HTTP_HX_REQUEST="true")
    assert "Bearbeitung eingereiht" in res.content.decode()
    return EditRun.objects.get()


def test_dialog_edits_any_file_and_followup(url, setup_run, client, data):
    calls, responses, _ = setup_run
    run = start(client, url, data)
    assert not calls
    assert run.busy
    assert "Bearbeitung beenden" in client.post(url, data).content.decode()
    responses.extend(
        [
            call("read_file", path="contact/index.html"),
            call("ask_user", question="Wann schließen wir?"),
        ]
    )
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "question"
    assert "Wann schließen wir?" in client.get(url).content.decode()
    assert "Private home" not in json.dumps(calls)
    assert "Hello" in json.dumps(calls[-1])
    assert "text-key" not in json.dumps(calls)
    assert calls[0]["parallel_tool_calls"] is True
    assert "generate_image" not in [tool["function"]["name"] for tool in calls[0]["tools"]]
    PromptVersion.objects.create(purpose=Purpose.SYSTEM, text="NEW VERSION")
    stale = {"turn": str(run.turn), "action": "answer", "answer": "Um 14 Uhr."}
    assert client.post(url, stale).status_code == 302
    assert "veraltet" in client.post(url, stale, follow=True).content.decode()
    responses.extend(
        [
            call("read_file", path="contact/index.html"),
            call("replace_text", path="contact/index.html", old="Hello", new="<b>14 Uhr</b>"),
            call("read_file", path="style.css"),
            call("replace_text", path="style.css", old="before", new="after"),
            call("finish", summary="Fertig."),
        ]
    )
    assert worker.run_next_job()
    run.refresh_from_db()
    assert "14 Uhr" in calls[-1]["messages"][1]["content"]
    assert "NEW VERSION" not in calls[-1]["messages"][0]["content"]
    assert "Never ask for permission to edit" in calls[-1]["messages"][0]["content"]
    assert "request_scope_extension" not in json.dumps(calls)
    assert run.state == "ready"
    assert run.tokens == 12 * len(calls)
    proposal = run.suggestions.latest("id")
    assert "Vorschlag" in str(proposal)
    assert proposal.changes == {"contact/index.html": "<b>14 Uhr</b>", "style.css": "after"}
    html = client.get(url).content.decode()
    assert "&lt;b&gt;14 Uhr&lt;/b&gt;" in html
    assert "<b>14 Uhr</b>" not in html
    client.post(url, {"turn": run.turn, "action": "answer", "answer": "Bitte doch um 15 Uhr."})
    responses.extend(
        [
            call("read_file", path="contact/index.html"),
            call("replace_text", path="contact/index.html", old="14 Uhr", new="15 Uhr"),
            call("finish", summary="Geändert."),
        ]
    )
    assert worker.run_next_job()
    run.refresh_from_db()
    assert "15 Uhr" in run.suggestions.latest("id").diff
    assert "14 Uhr" in proposal.diff
    assert client.post(url, {"turn": run.turn, "action": "reset"}).status_code == 302
    assert not EditSuggestion.objects.exists()
    assert data["instruction"] in client.get(url).content.decode()


def test_answers_are_markdown(url, setup_run, client, data):
    calls, responses, _ = setup_run
    run = start(client, url, data)
    responses.append(call("ask_user", question="**Fett** <script>x</script>"))
    assert worker.run_next_job()
    assert "Format them as Markdown" in calls[0]["messages"][0]["content"]
    run.refresh_from_db()
    run.dialog = [*run.dialog, {"role": "user", "content": "**roh**"}]
    run.save(update_fields=["dialog"])
    html = client.get(url).content.decode()
    assert "<strong>Fett</strong> &lt;script&gt;" in html
    assert "**roh**" in html


def test_new_page_and_image(url, setup_run, client, data, site, monkeypatch):
    calls, responses, _ = setup_run
    site.image_profile = ImageGenerationProfile.objects.create(
        name="images", model="test", endpoint="https://images.example.org"
    )
    site.images_per_month = 1
    site.save()
    generated = Mock(
        return_value=Mock(path="/media/team.webp", width=100, height=100, mime="image/webp")
    )
    monkeypatch.setattr(agent, "generate_image", generated)
    run = start(
        client,
        url,
        {**data, "scope": "new", "path": "/team/", "title": "Team", "allow_images": "on"},
    )
    responses.extend(
        [
            call("list_files"),
            call("generate_image", prompt="A friendly team", filename="team"),
            call("list_media"),
            call("create_file", path="team/index.html", content='<img src="/media/team.webp">'),
            call("finish", summary="Neue Seite"),
        ]
    )
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "ready"
    assert run.target == "team/index.html"
    assert generated.call_args.kwargs["prompt"] == "A friendly team"
    assert "/media/team.webp" in calls[-2]["messages"][-1]["content"]
    assert "team/index.html" in run.suggestions.get().diff


@pytest.mark.parametrize("reason", ["rights", "branch", "profile", "unknown", "timeout", "limit"])
def test_failed_job(reason, url, setup_run, client, data, site, monkeypatch):
    calls, responses, _ = setup_run
    if reason == "limit":
        site.text_profile.max_calls = 1
        site.text_profile.save()
    run = start(client, url, data)
    if reason == "rights":
        DomainMembership.objects.update(can_edit_source=False)
    elif reason == "branch":
        monkeypatch.setattr(
            agent,
            "GitReader",
            Mock(
                return_value=Mock(
                    checkout=Mock(return_value=(Inventory("a" * 40, {}, {}), None, {}))
                )
            ),
        )
    elif reason == "profile":
        site.text_profile.model = "changed"
        site.text_profile.save()
    elif reason == "unknown":
        responses.append(call("run_shell", command="ignored"))
    elif reason == "timeout":
        monkeypatch.setattr(runner, "execute", Mock(side_effect=TimeoutError))
    else:
        responses.append(call("list_files"))
    assert worker.run_next_job()
    run.refresh_from_db()
    if reason == "limit":
        assert run.state == "paused"
        assert not run.error
    else:
        assert run.state == "failed"
        assert run.error
    assert not run.suggestions.exists()
    assert len(calls) == int(reason in {"unknown", "limit"})


def test_recovery_without_scope_requests(url, setup_run, client, data):
    run = start(client, url, data)
    for action in ("approve", "decline"):
        client.post(url, {"turn": run.turn, "action": action})
    run.refresh_from_db()
    assert run.dialog == []
    assert agent._claim_run()
    EditRun.objects.update(heartbeat=timezone.now() - timedelta(minutes=30))
    assert not worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "failed"


def test_runner_limits(monkeypatch):
    with pytest.raises(HarnessError, match="abgebrochen"):
        runner.receive(BytesIO(b""))
    with pytest.raises(HarnessError, match="Ungültige"):
        runner.receive(BytesIO(b"[]\n"))
    monkeypatch.setattr(runner, "MAX_BYTES", 1)
    with pytest.raises(HarnessError, match="groß"):
        runner.send(BytesIO(), {"too": "large"})


@pytest.mark.parametrize(
    "action",
    [
        call("read_file", path="../../page", unexpected="x"),
        call("generate_image", prompt="A beach", filename="x"),
        call("list_media", path="x"),
    ],
)
def test_bad_calls(action):
    with pytest.raises(HarnessError, match="Unzulässiger"):
        parse_call(action, images=False)


@pytest.fixture
def proposal(url, setup_run, client, data):
    _, responses, _ = setup_run
    start(client, url, data)
    responses.extend(
        [
            call("read_file", path="contact/index.html"),
            call(
                "replace_text",
                path="contact/index.html",
                old="Hello",
                new='<p>Geändert</p><a href="/none.pdf">PDF</a><img src="/missing.png"><script>throw Error("kaputt")</script>',
            ),
            call("finish", summary="Erledigt"),
        ]
    )
    assert worker.run_next_job()
    assert "Browserprüfung ausstehend" in client.get(url).content.decode()
    return EditReview.objects.get()


@pytest.mark.browser
def test_editor_browser(proposal, site, url, client, browser_socket):
    assert worker.run_next_job()
    proposal.refresh_from_db()
    assert not proposal.error
    assert proposal.pages == 2
    assert proposal.shots.count() == 2
    html = client.get(url).content.decode()
    for message in [
        "JavaScript:",
        "HTTP 404 /missing.png",
        "Link fehlt: /none.pdf",
        "Desktop",
        "Mobil",
    ]:
        assert message in html
    shot = proposal.shots.first()
    assert shot.pixels
    assert not shot.unexpected
    for kind in ["before", "difference", "after"]:
        link = reverse("portal:editor_shot", args=[site.domain.uuid, shot.pk, kind])
        response = client.get(link)
        assert response.content.startswith(b"\x89PNG")
        assert "no-store" in response["Cache-Control"]
    assert client.get(link.replace("after", "review")).status_code == 404
    DomainMembership.objects.update(can_edit_source=False)
    assert client.get(link).status_code == 403


def test_retry_review(proposal, client, url, settings):
    settings.REVIEW_MAX_PAGES = 1
    assert worker.run_next_job()
    proposal.refresh_from_db()
    assert "Seitenlimit" in proposal.error
    assert "Prüfung wiederholen" in client.get(url).content.decode()
    client.post(url, {"turn": proposal.suggestion.turn, "action": "retry_review"})
    proposal.refresh_from_db()
    assert not proposal.finished
    assert not proposal.error
    settings.REVIEW_MAX_PAGES = 5
    settings.RENDER_SOCKET = "/unused/not-running"
    assert worker.run_next_job()
    proposal.refresh_from_db()
    assert "Browser nicht erreichbar" in proposal.error


def test_reject_unsafe_sites(tmp_path):
    keys = ["a" * 32, "b" * 32]
    with pytest.raises(ValueError, match="Vergleichskennung"):
        isolated.receive_sites(BytesIO(), tmp_path, ["..", "x"])
    for name, size, exc in [
        ("../out", 1, InvalidArchiveError),
        ("bad", -1, ValueError),
        ("empty", 2, ValueError),
    ]:
        stream = BytesIO(json.dumps([keys[0], name, size]).encode() + b"\n")
        with pytest.raises(exc):
            isolated.receive_sites(stream, tmp_path, keys)


def test_invalid_text_api(site, settings, monkeypatch):
    profile = site.text_profile
    settings.EDITOR_ENDPOINTS = []
    with pytest.raises(HarnessError, match="Textprofil"):
        text_api.complete(profile, [], images=False)
    settings.EDITOR_ENDPOINTS = [profile.endpoint]
    conn = Mock()
    monkeypatch.setattr("http.client.HTTPSConnection", Mock(return_value=conn))
    response = conn.getresponse.return_value
    response.status = 429
    with pytest.raises(HarnessError, match="HTTP 429"):
        text_api.complete(profile, [], images=False)
    response.status = 200
    response.read.return_value = b"not json"
    with pytest.raises(HarnessError, match="gültigen"):
        text_api.complete(profile, [], images=False)
    conn.request.side_effect = TimeoutError()
    with pytest.raises(HarnessError, match="Zeitlimit"):
        text_api.complete(profile, [], images=False)
    profile.max_context = 1
    with pytest.raises(HarnessError, match="Kontextlimit"):
        text_api.complete(profile, [], images=False)


@pytest.fixture
def reviewed(proposal, monkeypatch):
    proposal.pages = 2
    proposal.finished = timezone.now()
    proposal.digest = review.digest(review.changes(proposal))
    proposal.save()
    shot = proposal.shots.create(url="/", device="mobile", unexpected=True, after=b"png")
    writer = Mock()
    writer.prepare.return_value = ("b" * 40, 77)
    writer.merge.return_value = "c" * 40
    monkeypatch.setattr(publish, "Publisher", Mock(return_value=writer))
    return proposal, shot, writer


def test_publish_portal(reviewed, client, url):
    proposal, shot, writer = reviewed
    draft = proposal.suggestion.run.draft
    draft.references.create(
        original_name="mock.jpg", mime="image/jpeg", size=1, payload=b"x", finished=timezone.now()
    )
    post = {"action": "publish", "turn": proposal.suggestion.turn}
    assert client.post(url, post).status_code == 403
    DomainMembership.objects.update(can_publish_source=True)
    assert "Auswirkungen" in client.post(url, post, follow=True).content.decode()
    post["unexpected"] = "yes"
    shot.issues = ["HTTP 404"]
    shot.save()
    assert "ohne neue Fehler" in client.post(url, post, follow=True).content.decode()
    shot.issues = []
    shot.save()
    assert "Änderungen übernehmen" in client.get(url).content.decode()
    assert "jetzt übernommen" in client.post(url, post, follow=True).content.decode()
    client.post(url, post)
    client.post(url, {**post, "action": "reset"})
    assert Publication.objects.count() == 1
    assert worker.run_next_job()
    writer.prepare.assert_called_once()
    writer.merge.assert_not_called()
    html = client.get(url).content.decode()
    assert "geht von allein weiter" in html
    assert "PR/MR #77" in html
    assert "Zielbranch" not in html
    # Ohne weiteren Klick, sobald der Anbieter den Vorschlag annimmt.
    assert not worker.run_next_job()
    writer.merge.side_effect = GitError("Prüfungen laufen")
    due()
    assert worker.run_next_job()
    job = Publication.objects.get()
    assert job.waiting
    assert job.error == "Prüfungen laufen"
    writer.merge.side_effect = None
    due()
    assert worker.run_next_job()
    job.refresh_from_db()
    assert job.merged == "c" * 40
    assert not draft.references.exists()
    # Der neue Stand wird ohne Zutun eines Admins eingelesen.
    check = RepositoryCheck.objects.get()
    assert (check.commit, check.finished) == ("", None)
    html = client.get(url).content.decode()
    assert "Neue Bearbeitung starten" in html
    assert "Website wird jetzt neu erstellt" in html
    client.post(url, post)
    assert writer.merge.call_count == 2
    client.post(url, {**post, "action": "reset"})
    assert Publication.objects.get().review is None
    assert not EditDraft.objects.exists()


def due() -> None:
    Publication.objects.update(next_try=timezone.now())


@pytest.fixture
def submitted(reviewed, client, url):
    """Eingereichter Vorschlag, der auf die Prüfungen beim Anbieter wartet."""
    DomainMembership.objects.update(can_publish_source=True)
    post = {"action": "publish", "turn": reviewed[0].suggestion.turn, "unexpected": "yes"}
    client.post(url, post)
    assert worker.run_next_job()
    due()
    return post, reviewed[2]


def test_blocked_merge_gives_up_and_can_be_retried(submitted, client, url, caplog):
    post, writer = submitted
    writer.merge.side_effect = GitError("Prüfungen laufen")
    assert worker.run_next_job()
    assert "Prüfungen laufen" in caplog.text
    caplog.clear()
    Publication.objects.update(next_try=timezone.now(), until=timezone.now() + timedelta(hours=9))
    assert worker.run_next_job()
    assert "Prüfungen laufen" not in caplog.text
    later = timezone.now() + timedelta(minutes=4)
    assert Publication.objects.filter(next_try__gt=later).exists()
    Publication.objects.update(next_try=timezone.now(), until=timezone.now())
    assert worker.run_next_job()
    job = Publication.objects.get()
    assert job.state == "open"
    assert not job.waiting
    assert "Admin informieren" in job.error
    assert "Erneut versuchen" in client.get(url).content.decode()
    writer.merge.side_effect = None
    client.post(url, {**post, "action": "merge"})
    assert worker.run_next_job()
    assert Publication.objects.get().state == "merged"


@pytest.mark.parametrize("failure", [OutdatedError("Neuer Stand"), FinalError("Geschlossen")])
def test_final_failure_stops_waiting(submitted, client, url, failure):
    _, writer = submitted
    writer.merge.side_effect = failure
    assert worker.run_next_job()
    job = Publication.objects.get()
    assert job.state == "failed"
    assert not job.next_try
    outdated = isinstance(failure, OutdatedError)
    assert RepositoryCheck.objects.filter(commit="").exists() is outdated
    html = client.get(url).content.decode()
    assert str(failure) in html
    assert "Erneut versuchen" not in html


def test_waiting_publication_can_be_cancelled(submitted, client, url):
    post, writer = submitted
    assert "Übernahme abbrechen" in client.get(url).content.decode()
    client.post(url, {**post, "action": "reset"})
    assert Publication.objects.get().state == "failed"
    assert not worker.run_next_job()
    writer.merge.assert_not_called()


def test_interrupted_merge_continues(submitted):
    _, writer = submitted
    Publication.objects.update(
        state="running", next_try=None, started=timezone.now() - timedelta(minutes=11)
    )
    assert worker.run_next_job()
    writer.merge.assert_called_once()
    assert Publication.objects.get().state == "merged"


def test_failed_submission_uses_new_branch(reviewed, client, url):
    proposal, _, writer = reviewed
    DomainMembership.objects.update(can_publish_source=True)
    post = {"action": "publish", "turn": proposal.suggestion.turn, "unexpected": "yes"}
    writer.prepare.side_effect = GitError("Nicht erreichbar")
    client.post(url, post)
    assert worker.run_next_job()
    first = Publication.objects.get()
    assert first.state == "failed"
    assert "Erneut versuchen" in client.get(url).content.decode()
    client.post(url, {**post, "action": "merge"})
    assert Publication.objects.get().state == "failed"
    writer.prepare.side_effect = None
    client.post(url, post)
    assert worker.run_next_job()
    second = Publication.objects.get()
    assert second.state == "open"
    assert second.branch == first.branch + "-2"


def test_outdated_proposal_explains_restart(reviewed, client, url):
    """Eine andere Person hat inzwischen etwas übernommen."""
    DomainMembership.objects.update(can_publish_source=True)
    RepositoryCheck.objects.update(commit="d" * 40)
    post = {"action": "publish", "turn": reviewed[0].suggestion.turn, "unexpected": "yes"}
    assert "an anderer Stelle geändert" in client.post(url, post, follow=True).content.decode()
    assert not Publication.objects.exists()
    # Der neuere Stand ist schon eingelesen und bleibt stehen.
    assert RepositoryCheck.objects.get().commit == "d" * 40


def test_missing_token_rights_stop_before_git(reviewed, client, url):
    proposal = reviewed[0]
    DomainMembership.objects.update(can_publish_source=True)
    RepositoryCheck.objects.update(can_write=False)
    html = client.get(url).content.decode()
    assert "noch keine Änderungen übernehmen" in html
    assert 'value="publish"' not in html
    post = {"action": "publish", "turn": proposal.suggestion.turn, "unexpected": "yes"}
    assert "noch keine Änderungen" in client.post(url, post, follow=True).content.decode()
    assert not Publication.objects.exists()


@pytest.mark.parametrize("reason", ["rights", "changes", "git"])
def test_publish_guard(reviewed, client, url, reason):
    proposal, _, writer = reviewed
    DomainMembership.objects.update(can_publish_source=True)
    client.post(url, {"action": "publish", "turn": proposal.suggestion.turn, "unexpected": "yes"})
    if reason == "rights":
        DomainMembership.objects.update(can_publish_source=False)
    elif reason == "changes":
        EditSuggestion.objects.update(changes={"index.html": "changed"})
    else:
        writer.prepare.side_effect = GitError("Konflikt")
    assert worker.run_next_job()
    assert Publication.objects.get().state == "failed"
    if reason != "git":
        writer.prepare.assert_not_called()
    assert not worker.run_next_job()


def test_runner_process_without_environment(tmp_path):
    path = tmp_path / "service.sock"
    command = [
        sys.executable,
        "-c",
        (
            "import sys;from pathlib import Path;from apps.editor.runner import serve;"
            "serve(Path(sys.argv[1]))"
        ),
        str(path),
    ]
    with subprocess.Popen(command, env={}) as process:
        try:
            for _ in range(100):
                if path.exists():
                    break
                time.sleep(0.03)
            for name in ("alpha.html", "beta.html"):
                gateway = Mock(
                    side_effect=[
                        {"calls": [call("list_files")]},
                        {"calls": [call("ask_user", question="Wann?")]},
                    ]
                )
                job: Json = {
                    "sources": {name: "Title"},
                    "changes": {},
                    "instructions": "Edit this file",
                    "task": {},
                    "media": [],
                    "images": False,
                }
                assert runner.execute(str(path), job, gateway)["message"] == "Wann?"
                assert json.loads(gateway.call_args.args[0]["messages"][-1]["content"]) == [name]
        finally:
            process.terminate()


def test_followup_with_upload(reviewed, client, url, setup_run):
    proposal, shot, _ = reviewed
    calls, responses, _ = setup_run
    shot.issues = ["Link fehlt: /alt.pdf"]
    shot.save()
    post = {
        "action": "answer",
        "turn": proposal.suggestion.turn,
        "answer": "Bitte das Bild einbauen",
    }
    client.post(url, {**post, "media": SimpleUploadedFile("bad.txt", b"text")})
    run = EditRun.objects.get()
    assert run.turn == proposal.suggestion.turn
    buf = BytesIO()
    Image.new("RGB", (5, 5)).save(buf, "PNG")
    client.post(url, {**post, "media": SimpleUploadedFile("bild.png", buf.getvalue())})
    responses.append(call("ask_user", question="An welcher Stelle?"))
    assert worker.run_next_job()
    assert worker.run_next_job()
    task = json.loads(calls[-1]["messages"][1]["content"])
    assert task["media"][0]["url"].startswith("/media/bild-")
    assert task["previous_browser_findings"][0]["issues"] == shot.issues


def test_publication_includes_checked_media(reviewed, client, url):
    proposal, _, writer = reviewed
    run = proposal.suggestion.run
    item = run.draft.media.create(
        path="/media/a.pdf",
        original_name="a.pdf",
        mime="application/pdf",
        size=3,
        payload=b"pdf",
        finished=timezone.now(),
    )
    proposal.digest = review.digest(review.changes(proposal))
    proposal.save()
    DomainMembership.objects.update(can_publish_source=True)
    client.post(url, {"action": "publish", "turn": run.turn, "unexpected": "yes"})
    assert worker.run_next_job()
    files = writer.prepare.call_args.args[0]
    assert set(files) == {"media/a.pdf", "contact/index.html"}
    assert files["media/a.pdf"] == b"pdf"
    item.payload = b"other"
    item.save()
    due()
    assert worker.run_next_job()
    writer.merge.assert_not_called()
    assert "aktuell" in Publication.objects.get().error


def test_revalidate_runner_writes(url, setup_run, client, data, monkeypatch):
    run = start(client, url, data)
    result = {
        "changes": {".github/workflows/ci.yml": "Gesperrt"},
        "action": "finish",
        "message": "OK",
    }
    monkeypatch.setattr(runner, "execute", Mock(return_value=result))
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "failed"
    assert not run.suggestions.exists()


def test_reject_unsolicited_image(url, setup_run, client, data):
    run = start(client, url, data)
    assert agent._claim_run()
    gateway = agent.Gateway(run, images=True)
    with pytest.raises(HarnessError, match="nicht autorisiert"):
        gateway({"kind": "image", "args": {"prompt": "Photo", "filename": "x"}})


@pytest.mark.parametrize(
    ("base", "missing"),
    [
        ('<base href="/">', set()),
        ('<base href="../"><base href="other/">', set()),
        ('<base href="https://external.example/">', set()),
        ('<base href=""><base href="/">', {"Link fehlt: /contact/about/"}),
        ("", {"Link fehlt: /contact/about/"}),
    ],
)
def test_review_document_base(base, missing):
    page = parse_structure(base + '<a href="about/">About</a>')
    assert review.missing("/contact/", page, {"about/index.html": b"About"}) == missing


def test_busy_browser_leaves_editor_review_queued(proposal):
    other = db_connection.copy()
    try:
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [BROWSER_LOCK])
            assert cursor.fetchone()[0]
        assert not review.run_next_review()
        proposal.refresh_from_db()
        assert proposal.started is None
        assert proposal.finished is None
    finally:
        other.close()


@pytest.mark.browser
@pytest.mark.parametrize("failure", ["", "baseline", "proposal", "binary", "empty"])
def test_template_browser(url, setup_run, client, data, site, browser_socket, monkeypatch, failure):
    header = "_includes/header.html"
    source = {
        templates.MANIFEST: '{"version":1,"pages":{"index.html":{},"contact/index.html":{}}}',
        "_data/site.json": '{"title":"A & B"}',
        "_pages/index.html": '{{include "_includes/header.html"}}',
        "_pages/contact/index.html": '{{include "_includes/header.html"}}',
        header: "{{.Site.bad}}" if failure == "baseline" else "<h1>{{.Site.title}}</h1>",
    }
    if failure == "empty":
        monkeypatch.setattr(templates, "_run", lambda _staging: None)
    if failure == "binary":
        monkeypatch.setattr(templates, "BINARY", templates.BINARY.with_name("missing"))
    _, responses, _ = setup_run
    pages = {"/": "_pages/index.html", "/contact/": "_pages/contact/index.html"}
    site.probe.pages = pages
    site.probe.save()
    reader = Mock()
    for module in ("agent", "review"):
        monkeypatch.setattr(f"apps.editor.{module}.GitReader", Mock(return_value=reader))
    reader.checkout.return_value = (
        Inventory("f" * 40, dict.fromkeys(source, "x"), pages),
        Workspace(source, writable=frozenset()),
        {"public/style.css": b"x{}", "credentials.json": b"private"},
    )
    run = start(client, url, data)
    assert run.target == pages["/contact/"]
    replacement = "{{.Site.bad}}" if failure == "proposal" else "<h1>Neu {{.Site.title}}</h1>"
    responses.extend(
        [
            call("read_file", path=header),
            call("replace_text", path=header, old=source[header], new=replacement),
            call("finish", summary="Fertig"),
        ]
    )
    assert worker.run_next_job()
    proposal = EditReview.objects.get()
    if not failure:
        base, after = review.sites(proposal)
        assert set(base) == set(after) == {"index.html", "contact/index.html", "style.css"}
        for path in ("index.html", "contact/index.html"):
            assert base[path] == b"<h1>A &amp; B</h1>"
            assert after[path] == b"<h1>Neu A &amp; B</h1>"
    assert worker.run_next_job()
    proposal.refresh_from_db()
    if failure:
        assert proposal.error
        assert not proposal.digest
        assert not proposal.shots.exists()
    else:
        assert not proposal.error
        assert proposal.shots.count() == 4
        assert proposal.shots.filter(unexpected=True, url="/").exists()
        assert review.changes(proposal) == {header: b"<h1>Neu {{.Site.title}}</h1>"}
        assert proposal.digest == review.digest(review.changes(proposal))


def test_new_template_page_stops_before_inference(url, setup_run, client, data, monkeypatch):
    calls, _, inventory = setup_run
    reader = Mock()
    reader.checkout.return_value = (
        inventory,
        Workspace({templates.MANIFEST: "{}"}, writable=frozenset()),
        {},
    )
    monkeypatch.setattr("apps.editor.agent.GitReader", Mock(return_value=reader))
    run = start(client, url, {**data, "scope": "new", "path": "/team/", "title": "Team"})
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "failed"
    assert "_pages" in run.error
    assert not calls


def test_private_references_in_dialog(site, url, setup_run, client, data):
    calls, responses, _ = setup_run
    site.text_profile.supports_vision = True
    site.text_profile.save()
    assert 'name="references"' in client.get(url).content.decode()
    picture = BytesIO()
    exif = Image.Exif()
    exif[270] = "private metadata"
    Image.effect_noise((2000, 400), 90).save(picture, "PNG", exif=exif)
    run = start(
        client, url, {**data, "references": SimpleUploadedFile("secret.png", picture.getvalue())}
    )
    assert not agent.run_next_edit()
    responses.append(call("ask_user", question="Auch mobil?"))
    assert worker.run_next_job()
    assert not calls
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "question"
    assert "secret.png" in client.get(url).content.decode()
    content = calls[0]["messages"][1]["content"]
    assert json.loads(content[0]["text"])["media"] == []
    assert content[1]["type"] == "image_url"
    uri = content[1]["image_url"]["url"]
    assert uri.startswith("data:image/jpeg;base64,")
    with Image.open(BytesIO(base64.b64decode(uri.split(",")[1]))) as image:
        assert image.size == (1536, 307)
        assert not image.getexif()
    assert "secret.png" not in json.dumps(calls)
    assert not run.draft.media.exists()
    post = {"turn": run.turn, "action": "answer", "answer": "Ja, wie Bild 2."}
    assert (
        client.post(
            url, {**post, "references": SimpleUploadedFile("mobile.png", picture.getvalue())}
        ).status_code
        == 302
    )
    responses.extend(
        [
            call("read_file", path="contact/index.html"),
            call("replace_text", path="contact/index.html", old="Hello", new="Hallo"),
            call("finish", summary="Erledigt."),
        ]
    )
    assert worker.run_next_job()
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "ready"
    assert "base64" not in json.dumps(run.dialog)
    for request in calls[1:]:
        assert request["messages"][1]["content"][1:] == [content[1], content[1]]
    assert review.changes(EditReview.objects.get()) == {"contact/index.html": b"Hallo"}


def test_only_gateway_can_attach_references(site):
    with pytest.raises(HarnessError, match="Nachrichtenformat"):
        text_api.complete(site.text_profile, [{"role": "user", "content": []}], images=False)
    with pytest.raises(HarnessError, match="Referenzbilder"):
        text_api.complete(site.text_profile, [], images=False, references=["private"])
    site.text_profile.supports_vision = True
    with pytest.raises(HarnessError, match="Bearbeitungsauftrag"):
        text_api.complete(site.text_profile, [], images=False, references=["private"])


def test_retry_context_with_saved_proposal(site, url, setup_run, client, data, monkeypatch):
    calls, responses, _ = setup_run
    run = start(client, url, data)
    responses.extend(
        [
            call("read_file", path="contact/index.html"),
            call("replace_text", path="contact/index.html", old="Hello", new="Hallo"),
            call("ask_user", question="Welche Uhrzeit?"),
        ]
    )
    assert worker.run_next_job()
    run.refresh_from_db()
    previous = run.suggestions.get()
    answer = {"action": "answer", "turn": run.turn, "answer": "10 Uhr"}
    assert client.post(url, answer).status_code == 302
    with monkeypatch.context() as limit:
        limit.setattr(text_api, "MAX_INPUT", 1)
        assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "failed"
    assert "Kontextlimit" in run.error
    assert run.traces.latest("pk").info["sent"] is False
    assert run.calls == len(calls)
    assert run.turn_calls == 0
    assert "Erneut versuchen" in client.get(url).content.decode()
    retry = {"action": "retry", "turn": run.turn}
    site.text_profile.max_context *= 2
    site.text_profile.model = "larger"
    site.text_profile.save()
    result = client.post(url, retry, HTTP_HX_REQUEST="true").content.decode()
    assert "Erneut versuchen" not in result
    assert "erneut eingereiht" in result
    assert "veraltet" in client.post(url, retry, follow=True).content.decode()
    queued = EditRun.objects.get()
    assert queued.state == "queued"
    assert not queued.error
    assert queued.heartbeat is None
    assert queued.dialog == run.dialog
    assert queued.calls == run.calls
    assert queued.turn_calls == 0
    assert queued.tokens == run.tokens
    assert queued.prompts == run.prompts
    assert queued.turn != run.turn
    assert queued.suggestions.get() == previous
    responses.extend(
        [
            call("read_file", path="contact/index.html"),
            call("replace_text", path="contact/index.html", old="Hallo", new="Hallo 10 Uhr"),
            call("finish", summary="Erledigt."),
        ]
    )
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "ready"
    assert calls[-1]["model"] == "larger"
    assert "10 Uhr" in calls[-1]["messages"][1]["content"]
    assert run.suggestions.latest("pk").changes == {"contact/index.html": "Hallo 10 Uhr"}


@pytest.mark.parametrize(
    ("reason", "message"),
    [
        ("queued", "Nur fehlgeschlagene"),
        ("endpoint", "Projektkonfiguration"),
        ("git", "Git-Stand"),
        ("limit", "Aufruflimit"),
    ],
)
def test_retry_guards(reason, message, site, url, client, data):
    run = start(client, url, data)
    if reason != "queued":
        EditRun.objects.update(state=EditRun.State.FAILED)
    if reason == "endpoint":
        site.text_profile.endpoint = "https://different.example.org"
        site.text_profile.save()
    if reason == "git":
        site.probe.delete()
    if reason == "limit":
        EditRun.objects.update(calls=site.text_profile.max_session_calls)
    retry = {"action": "retry", "turn": run.turn}
    assert message in client.post(url, retry, follow=True).content.decode()
    assert EditRun.objects.get().turn == run.turn


def test_retry_first_request_with_upload(site, url, setup_run, client, data):
    _, responses, _ = setup_run
    picture = BytesIO()
    Image.new("RGB", (10, 10)).save(picture, "PNG")
    run = start(client, url, {**data, "media": SimpleUploadedFile("test.png", picture.getvalue())})
    responses.append(call("unknown"))
    assert worker.run_next_job()
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "failed"
    post = {"action": "retry", "turn": run.turn}
    DomainMembership.objects.update(can_edit_source=False)
    assert client.post(url, post).status_code == 403
    DomainMembership.objects.update(can_edit_source=True)
    assert client.post(url, post).status_code == 302
    responses.append(call("ask_user", question="Welche Farbe?"))
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "question"
    assert run.draft.media.get().original_name == "test.png"
    assert len(run.dialog) == 1


def test_debug_protocol(site, url, setup_run, client, admin_client, data, settings):
    _, responses, _ = setup_run
    site.text_profile.trace_mode = "debug"
    site.text_profile.save()
    data["instruction"] = "Bitte <script> ändern. Bearer sensitiveValue"
    run = start(client, url, data)
    responses.extend(
        [call("read_file", path="contact/index.html"), call("ask_user", question="Wann?")]
    )
    assert worker.run_next_job()
    first, last = run.traces.order_by("pk")
    assert str(first) == "KI-Aufruf 1"
    assert first.info["tools"] == ["read_file"]
    assert last.info["result_bytes"][0] > 0
    assert "sensitiveValue" not in first.encrypted
    link = reverse("portal:editor_trace", args=[site.domain.uuid, run.pk])
    entry = reverse("portal:editor_trace_entry", args=[site.domain.uuid, run.pk, last.pk])
    assert "KI-Protokoll" in client.get(url).content.decode()
    download = client.get(link)
    assert "no-store" in download["Cache-Control"]
    assert len(download.json()) == 2
    assert "details" not in download.json()[0]
    # Der Autor sieht gekürzte Antworten, die vollständige Anfrage nur ein Superuser.
    visible = client.get(entry).json()
    assert visible["answers"] == ["Hello"]
    assert "details" not in visible
    assert "Hello" in admin_client.get(entry, HTTP_HX_REQUEST="true").content.decode()
    dump = admin_client.get(link)
    assert "Hello" in dump.content.decode()
    assert "sensitiveValue" not in dump.content.decode()
    assert "text-key" not in dump.content.decode()
    assert dump.json()[0]["details"]["request"]["tools"]
    assert dump.json()[1]["details"]["response"]["tool_calls"]
    settings.SECRETS_KEY = generate_key()
    assert "Entschlüsselung" in admin_client.get(entry).json()["details"]
    DomainMembership.objects.update(can_edit_source=False)
    assert client.get(link).status_code == 403
    run.traces.update(expires=timezone.now())
    assert admin_client.get(entry).status_code == 404
    assert not worker.run_next_job()
    assert not run.traces.exists()


def test_protocol_guard(site, url, client, setup_run, data):
    _, responses, _ = setup_run
    run = start(client, url, data)
    responses.append(call("unknown"))
    assert worker.run_next_job()
    record = run.traces.get()
    assert not record.encrypted
    assert record.info["error"]
    other = User.objects.create_user("other")
    DomainMembership.objects.create(domain=site.domain, user=other, can_edit_source=True)
    client.force_login(other)
    link = reverse("portal:editor_trace", args=[site.domain.uuid, run.pk])
    assert client.get(link).status_code == 404


def test_compact_large_html(site, url, setup_run, client, data, monkeypatch):
    calls, responses, _ = setup_run
    site.text_profile.max_context = 12000
    site.text_profile.max_output = 1500
    site.text_profile.compact_percent = 35
    site.text_profile.read_lines = 10
    site.text_profile.save()
    path = "contact/index.html"
    body = "<section>Restaurant und Hotel</section>\n" * 5000 + "<footer>Alt</footer>"
    reader = Mock()
    monkeypatch.setattr("apps.editor.agent.GitReader", Mock(return_value=reader))
    reader.checkout.return_value = (
        setup_run[2],
        Workspace({path: body}, writable=None),
        {},
    )
    run = start(client, url, data)
    responses.extend(
        [
            call("list_files", directory="contact"),
            call("search_text", text="footer", path=path),
            call("read_file", path=path, start_line=5001, end_line=5001),
            call("replace_text", path=path, old="Alt", new="Neu"),
            *[call("read_file", path=path, start_line=i) for i in range(1, 151, 10)],
            call("finish", summary="Fertig."),
        ]
    )
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "ready", run.error
    assert run.suggestions.get().changes[path] == body.replace("Alt", "Neu")
    assert "5001" in calls[2]["messages"][-1]["content"]
    assert "Restaurant" not in calls[3]["messages"][-1]["content"]
    assert "<footer>Alt</footer>" in calls[3]["messages"][-1]["content"]
    assert "Kontext komprimiert" in client.get(url).content.decode()
    assert run.traces.filter(info__has_key="removed_groups").exists()
    assert all(t.info["estimate"] <= 10500 for t in run.traces.all())
    assert data["instruction"] in calls[-1]["messages"][1]["content"]


@pytest.mark.parametrize("finalize", [True, False])
def test_checkpoint_resume_or_review(url, setup_run, site, client, data, finalize):
    calls, responses, _ = setup_run
    site.text_profile.max_calls = 1
    site.text_profile.max_session_calls = 2
    site.text_profile.save()
    path = "contact/index.html"
    run = start(client, url, data)
    responses.extend(
        [
            call("read_file", path=path),
            call("replace_text", path=path, old="Hello", new="Zwischenstand"),
        ]
    )
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "paused"
    assert run.checkpoint.files == 0
    assert "Hello" not in run.checkpoint.encrypted
    assert not worker.run_next_job()
    assert (
        "Noch keine Änderungen"
        in client.post(url, {"turn": run.turn, "action": "finalize"}, follow=True).content.decode()
    )
    post = {"action": "resume", "turn": run.turn}
    assert "erneut eingereiht" in client.post(url, post, HTTP_HX_REQUEST="true").content.decode()
    assert "veraltet" in client.post(url, post, follow=True).content.decode()
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "paused"
    assert run.calls == 2
    assert run.turn_calls == 1
    assert run.checkpoint.files == 1
    assert "Zwischenstand" not in run.checkpoint.encrypted
    assert not EditReview.objects.exists()
    assert len(calls) == 2
    assert "Hello" in calls[1]["messages"][-1]["content"]
    html = client.get(url).content.decode()
    assert "1 Datei geändert" in html
    assert "2 von 2" in html
    assert 'value="resume"' not in html
    assert (
        "Aufruflimit der Sitzung"
        in client.post(url, {"action": "resume", "turn": run.turn}, follow=True).content.decode()
    )
    if finalize:
        assert client.post(url, {"action": "finalize", "turn": run.turn}).status_code == 302
    else:
        site.text_profile.max_session_calls = 0
        site.text_profile.save()
        assert "unbegrenzt" in client.get(url).content.decode()
        assert client.post(url, {"action": "resume", "turn": run.turn}).status_code == 302
        responses.append(call("finish", summary="Fertig."))
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "ready", run.error
    assert len(calls) == (2 if finalize else 3)
    assert run.calls == len(calls)
    assert run.tokens == 12 * run.calls
    assert not hasattr(run, "checkpoint")
    assert EditReview.objects.get().suggestion.changes == {path: "Zwischenstand"}


def test_checkpoint_after_image(url, setup_run, site, client, data, monkeypatch):
    calls, responses, _ = setup_run
    site.text_profile.max_calls = 1
    site.text_profile.save()
    site.image_profile = ImageGenerationProfile.objects.create(
        name="images", model="test", endpoint="https://images.example.org"
    )
    site.images_per_month = 1
    site.save()
    generated = Mock(
        return_value=Mock(path="/media/team.webp", width=100, height=100, mime="image/webp")
    )
    monkeypatch.setattr(agent, "generate_image", generated)
    run = start(client, url, {**data, "allow_images": "on"})
    responses.extend(
        [
            call("generate_image", prompt="Team picture", filename="team"),
            call("ask_user", question="Wohin?"),
        ]
    )
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "paused"
    assert client.post(url, {"turn": run.turn, "action": "resume"}).status_code == 302
    assert worker.run_next_job()
    assert "/media/team.webp" in calls[-1]["messages"][-1]["content"]
    generated.assert_called_once()
    run.refresh_from_db()
    assert run.state == "question"
    responses.append(call("ask_user", question="Welche Größe?"))
    client.post(url, {"turn": run.turn, "action": "answer", "answer": "In den Footer."})
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.turn_calls == 1
    assert run.calls == 3


def test_checkpoint_rechecks_git_and_rights(url, setup_run, site, client, data, settings):
    _, responses, _ = setup_run
    site.text_profile.max_calls = 1
    site.text_profile.save()
    run = start(client, url, data)
    responses.append(call("list_files"))
    assert worker.run_next_job()
    post = {"action": "resume", "turn": run.turn}
    DomainMembership.objects.update(can_edit_source=False)
    assert client.post(url, post).status_code == 403
    DomainMembership.objects.update(can_edit_source=True)
    site.probe.commit = "a" * 40
    site.probe.save()
    assert "Git-Stand" in client.post(url, post, follow=True).content.decode()
    site.probe.commit = run.draft.commit
    site.probe.save()
    client.post(url, post)
    settings.SECRETS_KEY = generate_key()
    assert worker.run_next_job()
    run.refresh_from_db()
    assert "Secret-Schlüssel" in run.error
    assert run.checkpoint


def test_retry_existing_limit_and_pause_if_session_reduced(url, site, setup_run, client, data):
    calls, _, _ = setup_run
    site.text_profile.max_calls = 20
    site.text_profile.save()
    run = start(client, url, data)
    EditRun.objects.update(state=EditRun.State.FAILED, calls=20, turn_calls=20)
    client.post(url, {"turn": run.turn, "action": "retry"})
    run.refresh_from_db()
    assert run.state == "queued"
    assert run.turn_calls == 0
    assert run.calls == 20
    site.text_profile.max_session_calls = 20
    site.text_profile.save()
    assert worker.run_next_job()
    run.refresh_from_db()
    assert run.state == "paused"
    assert not calls
    assert client.post(url, {"turn": run.turn, "action": "reset"}).status_code == 302
    assert not EditRun.objects.exists()


def test_limit_warning_and_resume_guard(url, site, client, data):
    run = start(client, url, data)
    EditRun.objects.update(calls=80, turn_calls=80)
    html = client.get(url).content.decode()
    assert "80 %" in html
    assert "80 von 100" in html
    assert "80 von 500" in html
    assert (
        "Kein pausierter"
        in client.post(url, {"turn": run.turn, "action": "resume"}, follow=True).content.decode()
    )
