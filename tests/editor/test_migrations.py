"""Datenmigration beim Wegfall der Dateifreigabe."""

from importlib import import_module

import pytest
from django.apps import apps
from django.db import connection
from django.urls import reverse

from apps.editor.models import EditRun, PromptVersion

migration = import_module("apps.editor.migrations.0024_keine_dateifreigabe")


def current(purpose: str) -> str:
    return PromptVersion.objects.filter(purpose=purpose).latest("pk").text


def update() -> None:
    with connection.schema_editor() as editor:
        migration.update(apps, editor)


@pytest.mark.django_db
def test_default_prompts_no_longer_ask_for_permission():
    assert "ask before" not in current("system")
    assert "Ask before" not in current("create_page")
    # Eigene Fassungen bleiben unverändert.
    PromptVersion.objects.filter(purpose="system").delete()
    PromptVersion.objects.create(purpose="system", text="Eigene Vorlage")
    update()
    assert current("system") == "Eigene Vorlage"


def test_open_requests_become_questions(client, site, data):
    client.post(reverse("portal:editor", args=[site.domain.uuid]), {**data, "action": "start"})
    EditRun.objects.update(state="scope")
    update()
    assert EditRun.objects.get().state == "question"
