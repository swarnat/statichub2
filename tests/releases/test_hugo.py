"""Hugo-Projekte: echter Bau, getrennte Warteschlange, Daten, täglicher Bau und Aufbewahrung."""

import hashlib
import inspect
import io
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from django.core.management import call_command
from django.test import Client
from django.utils import timezone
from PIL import Image

from apps.domains.models import DeployToken, Domain
from apps.editor import git
from apps.functions import ssrf
from apps.releases import (
    churchtools,
    hugo,
    hugo_binary,
    hugo_service,
    jobs,
    originals,
    refresh,
    services,
    storage,
)
from apps.releases.archive import Limits
from apps.releases.errors import ReleaseError
from apps.releases.management.commands import run_hugo_worker
from apps.releases.models import DataSchedule, DataSource, DeploymentJob, Revision
from apps.releases.provenance import original_matches
from config.features import Features

from .helpers import SITE, make_tar, make_zip
from .hugo_helpers import BINARY, PROJECT, hugo_server

EVENTS = {
    "type": "http.v1",
    "url": "https://gemeinde.example.org/api",
    "interval": "1h",
    "fields": ["title"],
}
WITH_SOURCE = PROJECT | {
    "statichub.hugo.json": b'{"version": 1, "sources": {"termine": "quellen/termine.json"}}',
    "quellen/termine.json": json.dumps(EVENTS).encode(),
}
# Ein Beitrag mit Ablaufdatum: Er verschwindet durch Zeitablauf, nicht durch neue Daten.
EXPIRING = PROJECT | {
    "content/alt.md": b"---\ntitle: Abgelaufen\nexpiryDate: 2026-01-01\n---\nVorbei",
}


@pytest.fixture(autouse=True)
def _service(tmp_path: Path, settings: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    settings.FEATURES = Features(True, True, True, True, hugo=True)
    settings.HUGO_BUILD_SOCKET = str(tmp_path / "build.sock")
    monkeypatch.setattr(hugo_service, "BINARY", str(BINARY))
    with hugo_server(Path(settings.HUGO_BUILD_SOCKET)):
        yield


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Mock:
    mock = Mock(return_value=ssrf.FetchResult(200, b'[{"title": "Gottesdienst"}]'))
    monkeypatch.setattr(ssrf, "fetch", mock)
    return mock


def upload(token: DeployToken, files: dict[str, bytes]) -> Revision:
    return services.accept_upload(
        token, io.BytesIO(make_zip(files)), services.UploadMeta()
    ).revision


def queue(token: DeployToken, files: dict[str, bytes]) -> DeploymentJob:
    return jobs.enqueue(token, io.BytesIO(make_tar(files)), services.UploadMeta(), None)


def page(domain: Domain, name: str = "index.html") -> str:
    return (storage.live_path(domain.uuid) / name).read_text()


def approved(token: DeployToken, files: dict[str, bytes] = WITH_SOURCE) -> Revision:
    with pytest.raises(ReleaseError, match="freigeben"):
        upload(token, files)
    DataSource.objects.update(approved=True)
    return upload(token, files)


def at_night(domain: Domain) -> None:
    DataSchedule.objects.filter(domain=domain).update(rebuild_at=timezone.now())


def test_upload_publishes_only_the_output(token: Any, domain: Domain) -> None:
    revision = upload(token[0], PROJECT)
    live = storage.live_path(domain.uuid)
    files = [p for p in live.resolve().rglob("*") if p.is_file()]
    assert "Willkommen" in page(domain)
    # Auffällige Namen verschwinden beim Veröffentlichen nicht stillschweigend.
    assert "auffaelligem" in page(domain, "token-key/index.html")
    assert (live / ".well-known/security.txt").is_file()
    for name in ("hugo.yaml", "statichub.hugo.json", "data/termine.json", "alt.html", ".github"):
        assert not (live / name).exists()
    assert revision.file_count == len(files)
    assert revision.renderer_version == hugo.version()
    assert original_matches(revision)
    assert hugo.built(revision)
    # Ein normaler Upload beendet den täglichen Bau wieder.
    assert DataSchedule.objects.get().rebuild_at
    upload(token[0], SITE)
    assert DataSchedule.objects.get().rebuild_at is None


def test_hugo_waits_in_its_own_queue(token: Any, domain: Domain) -> None:
    other, _ = DeployToken.issue(Domain.objects.create(hostname="andere.example.org"), "ci")
    first = queue(token[0], PROJECT)
    newer = queue(token[0], SITE)
    quick = queue(other, SITE)
    assert jobs.run_next()
    first.refresh_from_db()
    assert (first.state, first.queue) == ("queued", "hugo")
    # Die andere Domain kommt sofort dran, der spätere Upload derselben Domain nicht.
    assert jobs.run_next()
    assert not jobs.run_next()
    quick.refresh_from_db()
    newer.refresh_from_db()
    assert (quick.state, newer.state) == ("completed", "queued")
    assert run_hugo_worker.step()
    first.refresh_from_db()
    assert first.state == "completed", first.result
    assert jobs.run_next()
    assert "Start" in page(domain)
    assert not run_hugo_worker.step()


def test_disabling_the_profile_does_not_block_the_domain(
    token: Any, domain: Domain, settings: Any
) -> None:
    job = queue(token[0], PROJECT)
    assert jobs.run_next()
    queue(token[0], SITE)
    settings.FEATURES = Features(True, True, True, True)
    assert jobs.run_next()
    job.refresh_from_db()
    assert job.state == "failed"
    assert jobs.run_next()
    assert storage.read_live_pointer(domain.uuid)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"statichub.templates.json": b"{}"}, "schließen sich aus"),
        ({"statichub.hugo.json": b'{"version": 2}'}, "Manifest"),
        ({"statichub.hugo.json": b'{"version": 1, "extra": 1}'}, "Manifest"),
        ({"statichub.hugo.json": b'{"version": 1, "sources": []}'}, "Manifest"),
        ({"statichub.hugo.json": b'{"version": 1, "sources": {"a-b": "x.json"}}'}, "Manifest"),
        ({"statichub.hugo.json": b'{"version": 1, "sources": {"a": "../x.json"}}'}, "Manifest"),
        ({"statichub.hugo.json": b'{"version": 1, "sources": {"a": ".x.json"}}'}, "Manifest"),
        ({"statichub.hugo.json": b'{"version": 1, "sources": {"a": "hugo.yaml"}}'}, "Manifest"),
        ({"statichub.hugo.json": b'{"version": 1, "sources": {"a": "fehlt.json"}}'}, "Manifest"),
        ({"layouts/index.html": b'{{ partial "fehlt.html" . }}'}, 'partial "fehlt.html" not found'),
    ],
)
def test_broken_projects_keep_the_live_site(
    token: Any, domain: Domain, change: dict[str, bytes], message: str
) -> None:
    live = upload(token[0], SITE)
    with pytest.raises(ReleaseError, match=message):
        upload(token[0], PROJECT | change)
    assert storage.read_live_pointer(domain.uuid) == live.uuid


def test_missing_config_profile_or_service(token: Any, settings: Any, tmp_path: Path) -> None:
    without = {k: v for k, v in PROJECT.items() if k != "hugo.yaml"}
    with pytest.raises(ReleaseError, match="Konfiguration fehlt"):
        upload(token[0], without)
    settings.HUGO_BUILD_SOCKET = str(tmp_path / "fehlt.sock")
    with pytest.raises(ReleaseError, match="nicht erreichbar"):
        upload(token[0], PROJECT)
    settings.FEATURES = Features(True, True, True, False, hugo=True)
    with pytest.raises(ReleaseError, match="Datenquellen sind"):
        upload(token[0], WITH_SOURCE)
    settings.FEATURES = Features(True, True, True, True)
    job = queue(token[0], PROJECT)
    assert jobs.run_next()
    job.refresh_from_db()
    assert job.state == "failed"
    assert "Profil hugo" in job.result["message"]


@pytest.mark.parametrize(
    ("script", "message"),
    [
        ("exec /bin/sleep 20", "300 Sekunden"),
        ("kill -9 $$", "zu wenig Speicher"),
        ("exit 0", "keine HTML-Seite"),
        ('/bin/mkdir "$3"; /bin/ln -s /etc "$3/x"', "nicht erlaubte"),
        ('/bin/mkdir "$3"; echo zu viel > "$3/index.html"', "300 MiB"),
    ],
)
def test_build_failures_are_specific(
    token: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    script: str,
    message: str,
) -> None:
    binary = tmp_path / "fake-hugo"
    binary.write_text(f"#!/bin/sh\n{script}\n")
    binary.chmod(0o700)
    monkeypatch.setattr(hugo_service, "BINARY", str(binary))
    monkeypatch.setattr(hugo_service, "BUILD_TIMEOUT", 1)
    if "viel" in script:
        check = hugo_service.check_output

        def tight(site: Path) -> None:
            monkeypatch.setattr(hugo_service, "LIMITS", Limits(1, 1, 1))
            check(site)

        monkeypatch.setattr(hugo_service, "check_output", tight)
    with pytest.raises(ReleaseError, match=message):
        upload(token[0], PROJECT)


def test_limits_and_versions(token: Any, settings: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(hugo_service, "LIMITS", Limits(3, 10_000, 10_000))
        with pytest.raises(ReleaseError, match="überschreitet 300 MiB"):
            upload(token[0], PROJECT)
    with monkeypatch.context() as patch:
        patch.setattr(hugo, "VERSION", "0.0.1")
        with pytest.raises(ReleaseError, match="Images angleichen"):
            upload(token[0], PROJECT)
    # Kein Strom, abgebrochene Verbindung: Der Dienst meldet den Fehler und läuft weiter.
    with pytest.raises(ReleaseError):
        hugo.run(Path(settings.RELEASE_ROOT) / "leer", Path(settings.RELEASE_ROOT) / "ziel")
    monkeypatch.setattr(hugo, "configured_limits", lambda: Limits(1, 1, 1))
    with pytest.raises(ReleaseError, match="Deployment-Limit"):
        upload(token[0], PROJECT)


def test_data_source_rebuilds_without_ci(
    token: Any, domain: Domain, api: Mock, admin_client: Client
) -> None:
    live = approved(token[0])
    assert "Gottesdienst" in page(domain)
    assert "Beispieltermin" not in page(domain)
    assert original_matches(live)
    DataSource.objects.update(next_run=timezone.now())
    # Der Deployment-Worker lässt Hugo-Projekte liegen.
    assert not refresh.run_due()
    assert run_hugo_worker.step()
    assert domain.revisions.count() == 1
    api.return_value = ssrf.FetchResult(200, b'[{"title": "Gebetsabend"}]')
    DataSource.objects.update(next_run=timezone.now())
    assert run_hugo_worker.step()
    domain.refresh_from_db()
    assert domain.live_revision is not None
    assert domain.live_revision.refreshed_from == live
    assert original_matches(domain.live_revision)
    assert "Gebetsabend" in page(domain)
    html = admin_client.get(f"/domains/{domain.uuid}/sources/").content.decode()
    assert "jede Nacht neu" in html
    # Ein fehlgeschlagener Abruf lässt die Website stehen.
    api.return_value = ssrf.FetchResult(500, b"geheim")
    DataSource.objects.update(next_run=timezone.now())
    assert run_hugo_worker.step()
    assert "Gebetsabend" in page(domain)
    source = DataSource.objects.get()
    assert source.failures == 1
    assert "geheim" not in str(source.history)


def test_paused_source_and_failed_first_fetch(token: Any, domain: Domain, api: Mock) -> None:
    api.return_value = ssrf.FetchResult(503, b"")
    with pytest.raises(ReleaseError, match="freigeben"):
        upload(token[0], WITH_SOURCE)
    DataSource.objects.update(approved=True)
    with pytest.raises(ReleaseError, match="503"):
        upload(token[0], WITH_SOURCE)
    assert DataSource.objects.get().failures == 1
    DataSource.objects.update(paused=True)
    with pytest.raises(ReleaseError, match="ohne Daten"):
        upload(token[0], WITH_SOURCE)
    DataSource.objects.update(values=[{"title": "Gespeichert"}])
    upload(token[0], WITH_SOURCE)
    assert "Gespeichert" in page(domain)


def test_image_fields_of_other_sources_are_plain_data(
    token: Any, domain: Domain, api: Mock
) -> None:
    fields = EVENTS | {"fields": ["title", "image"]}
    rows = [
        {"title": "Mit Bild", "image": "https://gemeinde.example.org/bild.jpg"},
        {"title": "Pfad", "image": "churchtools/../../../hugo.yaml"},
        {"title": "Gleicher Name", "image": f"churchtools/{'a' * 32}.webp"},
    ]
    api.return_value = ssrf.FetchResult(200, json.dumps(rows).encode())
    approved(token[0], WITH_SOURCE | {"quellen/termine.json": json.dumps(fields).encode()})
    assert "Mit Bild" in page(domain)


def test_data_folder_conflict(token: Any, api: Mock) -> None:
    files = {k: v for k, v in WITH_SOURCE.items() if not k.startswith("data/")} | {"data": b"x"}
    with pytest.raises(ReleaseError, match="freigeben"):
        upload(token[0], files)
    DataSource.objects.update(approved=True)
    with pytest.raises(ReleaseError, match="lässt sich nicht schreiben"):
        upload(token[0], files)


def _expired_site(token: DeployToken, domain: Domain) -> Revision:
    """Live-Stand, der noch einen inzwischen abgelaufenen Beitrag zeigt."""
    upload(
        token, EXPIRING | {"content/alt.md": EXPIRING["content/alt.md"].replace(b"2026", b"2200")}
    )
    live = Revision.objects.get()
    assert "Vorbei" in page(domain, "alt/index.html")
    return live


def test_nightly_build_removes_expired_content(
    token: Any, domain: Domain, monkeypatch: pytest.MonkeyPatch
) -> None:
    live = _expired_site(token[0], domain)
    at_night(domain)
    assert run_hugo_worker.step()
    assert domain.revisions.count() == 1  # dieselbe Ausgabe, keine Revision
    schedule = DataSchedule.objects.get()
    assert schedule.lease_until is None
    assert schedule.rebuild_at
    assert schedule.rebuild_at > timezone.now()
    # Die Uhr lässt sich im echten Hugo mit --clock stellen.
    monkeypatch.setattr(
        hugo_service, "ARGS", ["--gc", "--clock", "2250-01-01T00:00:00Z", "--destination"]
    )
    monkeypatch.setattr(hugo, "version", lambda: live.renderer_version)
    at_night(domain)
    assert run_hugo_worker.step()
    domain.refresh_from_db()
    assert domain.live_revision is not None
    assert domain.live_revision.refreshed_from == live
    assert not (storage.live_path(domain.uuid) / "alt/index.html").exists()
    assert not refresh.run_night()


def test_nightly_build_respects_drafts(
    token: Any, domain: Domain, monkeypatch: pytest.MonkeyPatch
) -> None:
    live = _expired_site(token[0], domain)
    Domain.objects.update(mode=Domain.Mode.APPROVAL)
    rebuild = Mock(side_effect=refresh.rebuild)
    monkeypatch.setattr(refresh, "rebuild", rebuild)
    monkeypatch.setattr(
        hugo_service, "ARGS", ["--gc", "--clock", "2250-01-01T00:00:00Z", "--destination"]
    )
    monkeypatch.setattr(hugo, "version", lambda: live.renderer_version)
    at_night(domain)
    assert refresh.run_night()
    domain.refresh_from_db()
    assert domain.live_revision == live
    assert domain.draft_revision is not None
    assert domain.draft_revision.refreshed_from == live
    at_night(domain)
    assert refresh.run_night()
    assert rebuild.call_count == 1
    assert domain.revisions.count() == 2


def test_nightly_failure_is_visible_and_retried(
    token: Any, domain: Domain, settings: Any, admin_client: Client, tmp_path: Path
) -> None:
    live = upload(token[0], PROJECT)
    socket = settings.HUGO_BUILD_SOCKET
    settings.HUGO_BUILD_SOCKET = str(tmp_path / "fehlt.sock")
    at_night(domain)
    assert refresh.run_night()
    schedule = DataSchedule.objects.get()
    assert "nicht erreichbar" in schedule.rebuild_error
    assert schedule.rebuild_at
    assert schedule.rebuild_at < timezone.now() + timedelta(hours=2)
    assert storage.read_live_pointer(domain.uuid) == live.uuid
    url = f"/domains/{domain.uuid}/"
    assert "tägliche Neubau ist fehlgeschlagen" in admin_client.get(url).content.decode()
    settings.HUGO_BUILD_SOCKET = socket
    at_night(domain)
    assert refresh.run_night()
    assert "fehlgeschlagen" not in admin_client.get(url).content.decode()
    settings.FEATURES = Features(True, True, True, True)
    assert "abgeschaltet" in admin_client.get(url).content.decode()
    assert "abgeschaltet" in admin_client.get(url + "sources/").content.decode()


def test_nightly_build_survives_a_killed_worker(
    token: Any, domain: Domain, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload(token[0], PROJECT)
    at_night(domain)
    with monkeypatch.context() as patch:
        patch.setattr(refresh, "rebuild", Mock(side_effect=KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            refresh.run_night()
    assert not refresh.run_night()
    DataSchedule.objects.update(lease_until=timezone.now())
    assert refresh.run_night()
    assert not refresh.run_night()


def test_rollback_pauses_the_nightly_build(token: Any, domain: Domain, api: Mock) -> None:
    first = approved(token[0])
    upload(token[0], WITH_SOURCE | {"static/neu.txt": b"neu"})
    services.rollback_revision_as_operator(domain, first)
    at_night(domain)
    assert not refresh.run_night()
    DataSchedule.objects.update(paused=False)
    assert refresh.run_night()


def test_upload_during_the_nightly_build_wins(
    token: Any, domain: Domain, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload(token[0], PROJECT)
    original = refresh.rebuild

    def slow(*args: Any) -> Any:
        artifact = original(*args)
        upload(token[0], SITE)
        return artifact

    monkeypatch.setattr(refresh, "rebuild", slow)
    at_night(domain)
    assert refresh.run_night()
    assert domain.revisions.count() == 2
    assert DataSchedule.objects.get().rebuild_at is None


def test_second_upload_does_not_wait_for_the_old_lease(
    token: Any, domain: Domain, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload(token[0], PROJECT)
    original = refresh.rebuild

    def slow(*args: Any) -> Any:
        artifact = original(*args)
        upload(token[0], PROJECT | {"static/neu.txt": b"neu"})
        return artifact

    monkeypatch.setattr(refresh, "rebuild", slow)
    at_night(domain)
    assert refresh.run_night()
    assert domain.revisions.count() == 2
    schedule = DataSchedule.objects.get()
    assert schedule.lease_until is None
    assert schedule.rebuild_at


def test_image_cache_survives_data_changes(token: Any, domain: Domain, release_root: Path) -> None:
    picture = io.BytesIO()
    Image.new("RGB", (64, 64), "green").save(picture, "PNG")
    files = PROJECT | {
        "assets/bild.png": picture.getvalue(),
        "layouts/index.html": b'{{ with resources.Get "bild.png" }}'
        b'<img src="{{ (.Resize "32x webp").RelPermalink }}">{{ end }}',
    }
    upload(token[0], files)
    stored = release_root / "hugo-cache" / f"{domain.uuid.hex}.tar"
    assert b"_gen/images/bild" in stored.read_bytes()
    before = stored.stat().st_mtime_ns
    at_night(domain)
    assert refresh.run_night()
    # Der Bau fand das fertige Bild im Cache und brauchte keinen neuen.
    assert stored.stat().st_mtime_ns == before
    assert domain.revisions.count() == 1


def test_old_originals_are_removed_but_the_site_stays_valid(
    token: Any,
    domain: Domain,
    monkeypatch: pytest.MonkeyPatch,
    django_capture_on_commit_callbacks: Any,
) -> None:
    monkeypatch.setattr(originals, "KEEP", 1)
    with django_capture_on_commit_callbacks(execute=True):
        revisions = [
            upload(token[0], PROJECT | {"static/v.txt": str(n).encode()}) for n in range(3)
        ]
    folder = originals.folder(domain.uuid)
    assert [(folder / r.archive_sha256).exists() for r in revisions] == [False, False, True]
    assert originals.removed(domain.uuid, revisions[0].archive_sha256)
    assert all(original_matches(r) for r in revisions)
    call_command("scope_artifacts")
    services.rollback_revision_as_operator(domain, revisions[0])
    call_command("scope_artifacts")
    at_night(domain)
    assert refresh.run_night()
    assert "erneut hochladen" in DataSchedule.objects.get().rebuild_error
    # Ein erneuter Upload hebt den Vermerk auf. Ohne Vermerk ist ein fehlendes Archiv ein Fehler.
    upload(token[0], PROJECT | {"static/v.txt": b"0"})
    assert not originals.removed(domain.uuid, revisions[0].archive_sha256)
    (folder / revisions[0].archive_sha256).unlink()
    assert not original_matches(revisions[0])


def test_update_keeps_refreshes_running(
    token: Any, domain: Domain, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload(token[0], PROJECT)
    monkeypatch.setattr(hugo, "VERSION", "9.9.9")
    at_night(domain)
    assert refresh.run_night()
    assert "erneut hochladen" in DataSchedule.objects.get().rebuild_error


def test_steps_are_raised_with_every_change() -> None:
    """Ändert sich eine dieser Funktionen, kann sich die Ausgabe ändern: `hugo.STEPS` erhöhen.

    Ist die Ausgabe nachweislich gleich, genügt es, den Wert hier zu erneuern.
    """
    parts = (
        hugo.included,
        hugo.write_data,
        hugo._data_files,
        hugo.write_images,
        churchtools.files,
        hugo.restore_cache,
        hugo_service.build,
    )
    source = "".join(inspect.getsource(part) for part in parts)
    assert (hugo.STEPS, hashlib.sha256(source.encode()).hexdigest()[:12]) == (1, "277b7db9d2e9")


def test_version_matches_the_installed_hugo() -> None:
    script = Path("deploy/install-hugo.sh").read_text()
    assert set(re.findall(r"v(\d+\.\d+\.\d+)/", script)) == {hugo_binary.VERSION}


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (datetime(2027, 1, 1, 22, 0, tzinfo=UTC), datetime(2027, 1, 1, 23, 10, tzinfo=UTC)),
        (datetime(2027, 1, 1, 23, 30, tzinfo=UTC), datetime(2027, 1, 2, 23, 10, tzinfo=UTC)),
        (datetime(2027, 6, 1, 12, 0, tzinfo=UTC), datetime(2027, 6, 1, 22, 10, tzinfo=UTC)),
        (datetime(2027, 3, 27, 12, 0, tzinfo=UTC), datetime(2027, 3, 27, 23, 10, tzinfo=UTC)),
    ],
)
def test_next_night_in_berlin(now: datetime, expected: datetime) -> None:
    assert hugo.next_night(now) == expected


def test_editor_recognises_the_manifest() -> None:
    blobs = {"statichub.hugo.json": "1", "seiten/index.html": "2"}
    assert git._project("f" * 40, blobs, {"/": "seiten/index.html"}, {}, "").kind == "hugo"


def test_crashed_worker_resumes(token: Any, domain: Domain) -> None:
    job = queue(token[0], PROJECT)
    assert jobs.run_next()
    DeploymentJob.objects.filter(pk=job.pk).update(state="running")
    assert jobs.run_next(hugo.QUEUE)
    job.refresh_from_db()
    assert job.state == "completed"


def test_documented_example_builds(token: Any, domain: Domain) -> None:
    root = Path("examples/hugo-site")
    files = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    revision = upload(token[0], files)
    assert original_matches(revision)
    assert hugo.built(revision)
    assert not (storage.live_path(domain.uuid) / ".statichub").exists()
    assert "beim Upload" in page(domain)
    assert "Ablaufdatum" in page(domain, "aktion/index.html")


def test_private_hugo_output(tmp_path: Path) -> None:
    site = tmp_path / "site"
    (site / ".statichub").mkdir(parents=True)
    (site / ".statichub/hugo.json").write_text("{}")
    with pytest.raises(ReleaseError, match="Geschützter"):
        hugo._result(site)
