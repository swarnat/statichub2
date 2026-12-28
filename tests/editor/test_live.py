"""Optionaler Test mit echter Text-Inferenz. Ausschließlich synthetische Quellen."""

from unittest.mock import Mock

import pytest
from django.urls import reverse
from environs import Env

from apps.editor import agent, review, worker
from apps.editor.git import Inventory
from apps.editor.models import EditReview, EditRun
from apps.editor.workspace import Workspace

env = Env()
ENDPOINT = env.str("STATICHUB_TEST_EDITOR_ENDPOINT", default="")
MODEL = env.str("STATICHUB_TEST_EDITOR_MODEL", default="")
pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(
        not ENDPOINT or not MODEL, reason="Kein Test-Endpunkt und Modell konfiguriert"
    ),
]

CAFE = {
    "index.html": '<!doctype html><html lang="de"><title>Café Ufer</title><h1>Café Ufer</h1><a href="/contact/">Kontakt</a><footer>© 2025 Café Ufer</footer></html>',
    "contact/index.html": '<!doctype html><html lang="de"><title>Kontakt</title><h1>Kontakt</h1><p>Samstag: 10:00 bis 14:00 Uhr</p><footer>© 2025 Café Ufer</footer></html>',
}


def test_cafe_footer(site, data, settings, monkeypatch, client, socket_path, browser_socket):
    settings.EDITOR_ENDPOINTS = [ENDPOINT]
    profile = site.text_profile
    profile.endpoint = ENDPOINT
    profile.model = MODEL
    profile.save()
    assert not profile.ciphertext
    inventory = Inventory(site.probe.commit, {}, site.probe.pages)
    reader = Mock()
    reader.checkout.return_value = (inventory, Workspace(CAFE, writable=frozenset()), {})
    for module in (agent, review):
        monkeypatch.setattr(module, "GitReader", Mock(return_value=reader))

    url = reverse("portal:editor", args=[site.domain.uuid])
    client.post(
        url,
        {
            **data,
            "action": "start",
            "scope": "site",
            "instruction": "Ändere ausschließlich die Jahreszahl 2025 im Copyright im Footer aller Seiten auf 2026. Behalte das restliche HTML bytegenau bei.",
        },
    )
    assert worker.run_next_job()
    run = EditRun.objects.get()
    assert run.state == EditRun.State.READY, run.error
    assert run.suggestions.get().changes == {
        name: html.replace("2025", "2026") for name, html in CAFE.items()
    }
    assert worker.run_next_job()
    report = EditReview.objects.get()
    assert report.finished
    assert not report.error
    assert report.pages == 2
    assert report.shots.filter(issues=[], pixels__gt=0).count() == 4
