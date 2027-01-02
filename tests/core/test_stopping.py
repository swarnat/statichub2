"""Worker beenden sich geordnet."""

import os
import signal
from collections.abc import Iterator

import pytest
from django.core.management import call_command

from apps.releases import storage
from apps.releases.management.commands import run_deployment_worker, run_hugo_worker


@pytest.fixture(autouse=True)
def handlers() -> Iterator[None]:
    kinds = (signal.SIGTERM, signal.SIGINT)
    before = [signal.getsignal(kind) for kind in kinds]
    yield
    for kind, handler in zip(kinds, before, strict=True):
        signal.signal(kind, handler)


@pytest.mark.parametrize(
    ("command", "module", "step"),
    [
        ("run_deployment_worker", run_deployment_worker, "run_next"),
        ("run_hugo_worker", run_hugo_worker, "step"),
    ],
)
def test_running_job_finishes_before_the_worker_stops(
    db: None, monkeypatch: pytest.MonkeyPatch, command: str, module: object, step: str
) -> None:
    done: list[str] = []

    def job() -> bool:
        os.kill(os.getpid(), signal.SIGTERM)
        done.append("fertig")
        return True

    monkeypatch.setattr(module, step, job)
    monkeypatch.setattr(run_deployment_worker, "run_due", lambda: False)
    monkeypatch.setattr(storage, "purge_staging", lambda: 0)
    call_command(command)
    assert done == ["fertig"]
