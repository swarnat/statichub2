"""Gemeinsame Test-Website für Editor und Medien."""

import socketserver
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from unittest.mock import Mock

import pytest
from django.contrib.auth.models import User
from django.utils import timezone

from apps.domains.models import Domain, DomainMembership
from apps.editor import access, hugo, runner
from apps.editor.models import InferenceProfile, RepositoryCheck, SourceRepository
from apps.reviews import isolated
from apps.reviews.render import PlaywrightRenderer


@pytest.fixture
def site(db, client):
    user = User.objects.create_user("editor")
    domain = Domain.objects.create(hostname="test.example.org")
    DomainMembership.objects.create(domain=domain, user=user, can_edit_source=True)
    profile = InferenceProfile.objects.create(
        name="local", model="test", endpoint="https://test.example.org"
    )
    repo = SourceRepository.objects.create(
        domain=domain, text_profile=profile, provider="gitlab", project="example/site", enabled=True
    )
    client.force_login(user)
    return repo


@pytest.fixture
def data(site):
    job = RepositoryCheck.objects.create(
        repository=site,
        finished=timezone.now(),
        commit="f" * 40,
        pages={"/": "index.html", "/contact/": "contact/index.html"},
    )
    return {
        "scope": "page",
        "path": "/contact/",
        "instruction": "Öffnungszeiten ergänzen",
        "inventory": job.pk,
    }


@pytest.fixture(autouse=True)
def token_rights(monkeypatch):
    """Die Rechteprüfung fragt den Git-Anbieter. Eigene Tests stehen in test_access.py."""
    check = Mock(return_value=(True, access.OK))
    monkeypatch.setattr("apps.editor.worker.access", Mock(check=check))
    return check


@contextmanager
def _socket_server(path, handler):
    with socketserver.UnixStreamServer(path, handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield path
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def socket_path(tmp_path, settings):
    settings.EDITOR_SOCKET = str(tmp_path / "editor.sock")
    with _socket_server(settings.EDITOR_SOCKET, runner.Handler) as address:
        yield address


@pytest.fixture
def browser_socket(tmp_path, settings, monkeypatch):
    settings.RENDER_SOCKET = str(tmp_path / "render.sock")
    monkeypatch.setattr(
        isolated, "PlaywrightRenderer", lambda roots, **_kwargs: PlaywrightRenderer(roots)
    )
    with _socket_server(settings.RENDER_SOCKET, isolated.Handler) as address:
        yield address


@pytest.fixture
def hugo_socket(tmp_path, settings, monkeypatch):

    settings.HUGO_SOCKET = str(tmp_path / "hugo.sock")
    monkeypatch.setattr(hugo, "BINARY", str(Path(".venv/bin/hugo").resolve()))
    with _socket_server(settings.HUGO_SOCKET, hugo.Handler) as address:
        yield address
