"""Fehler müssen im Docker-Log stehen, Eingaben und Secrets nicht."""

import logging
import subprocess
import sys
from typing import Any

import pytest
from django.http import HttpRequest
from django.test import Client

from apps.functions.errors import FunctionError
from apps.releases.errors import ReleaseError
from config.errorlog import describe, log_failure


def failure(cause: Exception, outer: Exception) -> Exception:
    try:
        try:
            raise cause  # noqa: TRY301 - verschachtelte Ausnahme ist der Testfall
        except Exception:
            raise outer from None
    except Exception as exc:
        return exc


def test_describe_names_hidden_cause_and_place() -> None:
    text = describe(
        failure(ConnectionRefusedError(111, "Connection refused"), ReleaseError("Weg\nda"))
    )
    assert "ReleaseError: Weg da (test_errorlog.py:" in text
    assert "<- ConnectionRefusedError: Connection refused" in text


def test_describe_hides_foreign_messages() -> None:
    text = describe(failure(ValueError("geheim-123"), FunctionError("Secret fehlt")))
    assert "geheim-123" not in text
    assert "ValueError" in text
    command = ["tool", "geheim-123"]
    assert describe(subprocess.TimeoutExpired(command, 120)) == "TimeoutExpired: Zeitlimit 120 s"
    assert (
        describe(subprocess.CalledProcessError(-9, command)) == "CalledProcessError: Exit-Code -9"
    )


def test_log_failure(caplog: pytest.LogCaptureFixture) -> None:
    log_failure(logging.getLogger("apps.test"), ReleaseError("Kaputt"), "Auftrag %s", 7)
    assert caplog.messages == ["Auftrag 7: ReleaseError: Kaputt"]
    assert caplog.records[0].levelname == "ERROR"


def test_server_errors_reach_stderr(
    client: Client, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(_request: HttpRequest) -> Any:
        raise RuntimeError("Testfehler")

    monkeypatch.setattr(
        "django.contrib.auth.views.LoginView.dispatch", lambda *_a, **_k: broken(_a[1])
    )
    client.raise_request_exception = False
    assert client.get("/login/").status_code == 500
    assert "Internal Server Error: /login/" in caplog.text
    assert "Testfehler" in caplog.text


@pytest.mark.parametrize("name", ["apps.editor.worker", "django.request", "django.security"])
def test_errors_use_console_without_debug(name: str) -> None:
    """Eigener Prozess: pytest ersetzt sonst die Log-Handler."""
    code = (
        "import django, logging; django.setup(); from django.conf import settings; "
        f"assert not settings.DEBUG; logging.getLogger({name!r}).error('Meldung')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stderr.count(f"ERROR {name}: Meldung") == 1
