"""Management-Befehl des Review-Workers."""

import signal
import time
from typing import Any

import pytest
from django.core.management import call_command

from apps.reviews.management.commands import run_review_worker


def test_once_exits_when_idle(db: None, capsys: pytest.CaptureFixture[str]) -> None:
    call_command("run_review_worker", "--once")
    assert capsys.readouterr().out == ""


def test_loop_processes_then_idles_and_stops_on_signal(
    db: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    results = iter([True, False])
    sleeps: list[float] = []

    def fake_run() -> bool:
        return next(results)

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        handler = signal_handlers["handler"]
        handler(15, None)  # SIGTERM beendet die Schleife nach dem Durchlauf

    signal_handlers: dict[str, Any] = {}
    monkeypatch.setattr(run_review_worker, "run_next_job", fake_run)
    monkeypatch.setattr(time, "sleep", fake_sleep)
    monkeypatch.setattr(
        signal,
        "signal",
        lambda _signum, handler: signal_handlers.setdefault("handler", handler),
    )
    call_command("run_review_worker", "--interval", "0.5")
    assert "Job abgearbeitet." in capsys.readouterr().out
    assert sleeps == [0.5]
