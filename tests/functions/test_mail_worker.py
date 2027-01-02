"""Zustellung im Hintergrund: eindeutige Fehler, Wiederholung und unklarer Ausgang."""

import smtplib
import uuid
from datetime import timedelta
from typing import Any, ClassVar
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.domains.models import Domain
from apps.functions import mailer, services
from apps.functions.errors import BlockedTargetError
from apps.functions.models import MailJob
from apps.functions.snapshot import runtime_problems
from apps.functions.worker import claim_next, recover_stale_jobs, run_next_job

from .conftest import GOOD, call, deploy, mail_endpoint


class FakeSMTP:
    """Steuerbare SMTP-Attrappe. `plan` legt fest, wo ein Fehler auftritt."""

    plan: ClassVar[dict[str, Any]] = {}
    sent: ClassVar[list[bytes]] = []
    log: ClassVar[list[str]] = []

    def __init__(self, host: str, port: int, timeout: float = 0) -> None:
        self.log.append(f"connect {host}:{port}")
        if self.plan.get("connect"):
            raise ConnectionRefusedError

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *_a: object) -> None:
        if self.plan.get("quit"):
            raise smtplib.SMTPResponseException(421, b"bye")

    def ehlo_or_helo_if_needed(self) -> None:
        return

    def starttls(self, context: object = None) -> tuple[int, bytes]:
        self.log.append("starttls")
        if self.plan.get("starttls"):
            raise smtplib.SMTPNotSupportedError("kein STARTTLS")
        return 220, b"go"

    def ehlo(self) -> tuple[int, bytes]:
        self.log.append("ehlo")
        return 250, b"ok"

    def mail(self, sender: str) -> tuple[int, bytes]:
        self.log.append(f"mail {sender}")
        return self.plan.get("mail", 250), b"ok"

    def rcpt(self, recipient: str) -> tuple[int, bytes]:
        self.log.append(f"rcpt {recipient}")
        return self.plan.get("rcpt", 250), b"x"

    def data(self, payload: bytes) -> tuple[int, bytes]:
        error = self.plan.get("data")
        if isinstance(error, Exception):
            raise error
        self.sent.append(payload)
        return self.plan.get("data_code", 250), b"queued"


@pytest.fixture
def smtp(monkeypatch: pytest.MonkeyPatch) -> type[FakeSMTP]:
    FakeSMTP.plan = {}
    FakeSMTP.sent = []
    FakeSMTP.log = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    return FakeSMTP


@pytest.fixture
def queued(domain: Domain, admin_user: Any) -> MailJob:
    mail_endpoint(admin_user, domain)
    deploy(domain)
    assert call(domain=domain, data=GOOD).status_code == 202
    return MailJob.objects.get()


def test_successful_delivery_builds_a_safe_message(queued: MailJob, smtp: type[FakeSMTP]) -> None:
    assert run_next_job()
    queued.refresh_from_db()
    assert queued.status == "sent"
    assert queued.attempts == 1
    assert queued.finished_at is not None
    raw = smtp.sent[0].decode()
    assert "To: info@shop.example.de" in raw
    assert "From: noreply@shop.example.de" in raw
    assert "Reply-To: ada@example.org" in raw
    assert "Subject: Kontaktformular" in raw
    assert "message: Hallo" in raw
    assert "evil" not in raw
    assert run_next_job() is False


@pytest.mark.parametrize("sign", ["\x0b", "\x0c", "\x1c", "\t", "\x85"])
def test_control_characters_in_an_address_are_rejected(
    domain: Domain, admin_user: Any, sign: str
) -> None:
    mail_endpoint(admin_user, domain)
    deploy(domain)
    data = {**GOOD, "email": f'"a{sign}b"@example.org'}
    assert call(domain=domain, data=data).status_code == 422
    assert not MailJob.objects.exists()


def test_invalid_stored_message_does_not_stop_the_worker(
    queued: MailJob, smtp: type[FakeSMTP]
) -> None:
    queued.message["reply_to"] = '"a\x0bb"@example.org'
    queued.save()
    assert run_next_job()
    queued.refresh_from_db()
    assert queued.status == "failed"
    assert smtp.log == []


def test_unexpected_error_ends_only_this_job(
    queued: MailJob, smtp: type[FakeSMTP], caplog: Any
) -> None:
    smtp.plan = {"data": RuntimeError("geheime Eingabe")}
    assert run_next_job()
    queued.refresh_from_db()
    assert queued.status == "unknown"
    assert "RuntimeError" in caplog.text
    assert "geheime" not in caplog.text
    assert run_next_job() is False


def test_definite_failure_is_final_and_not_retried(queued: MailJob, smtp: type[FakeSMTP]) -> None:
    smtp.plan = {"rcpt": 550}
    run_next_job()
    queued.refresh_from_db()
    assert queued.status == "failed"
    assert "abgelehnt" in queued.error
    assert run_next_job() is False
    assert smtp.sent == []


def test_temporary_failure_is_retried_then_fails(
    queued: MailJob, smtp: type[FakeSMTP], settings: Any
) -> None:
    settings.FUNCTIONS_MAIL_MAX_ATTEMPTS = 3
    smtp.plan = {"connect": True}
    for expected in ("queued", "queued", "failed"):
        run_next_job()
        queued.refresh_from_db()
        assert queued.status == expected
    assert queued.attempts == 3
    assert "Keine Verbindung" in queued.error
    smtp.plan = {}
    assert run_next_job() is False  # keine Wiederholung nach dem endgültigen Fehler


def test_retry_succeeds_when_the_server_comes_back(queued: MailJob, smtp: type[FakeSMTP]) -> None:
    smtp.plan = {"rcpt": 451}
    run_next_job()
    queued.refresh_from_db()
    assert queued.status == "queued"
    smtp.plan = {}
    run_next_job()
    queued.refresh_from_db()
    assert (queued.status, queued.attempts) == ("sent", 2)
    assert len(smtp.sent) == 1


def test_connection_loss_during_data_is_unknown_and_never_resent(
    queued: MailJob, smtp: type[FakeSMTP]
) -> None:
    smtp.plan = {"data": smtplib.SMTPServerDisconnected("weg")}
    run_next_job()
    queued.refresh_from_db()
    assert queued.status == "unknown"
    assert "abgebrochen" in queued.error
    smtp.plan = {}
    assert run_next_job() is False
    assert smtp.sent == []


def test_data_rejections_and_odd_replies(queued: MailJob, smtp: type[FakeSMTP]) -> None:
    smtp.plan = {"data": smtplib.SMTPDataError(554, b"nein")}
    run_next_job()
    queued.refresh_from_db()
    assert queued.status == "failed"
    queued.status = "queued"
    queued.attempts = 0
    queued.save()
    smtp.plan = {"data": smtplib.SMTPDataError(451, b"spaeter")}
    run_next_job()
    queued.refresh_from_db()
    assert queued.status == "queued"
    smtp.plan = {"data_code": 252}
    run_next_job()
    queued.refresh_from_db()
    assert queued.status == "unknown"


def test_smtp_exceptions_before_data_are_retryable(
    queued: MailJob, smtp: type[FakeSMTP], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(self: FakeSMTP, recipient: str) -> tuple[int, bytes]:
        raise smtplib.SMTPServerDisconnected("weg")

    monkeypatch.setattr(FakeSMTP, "rcpt", broken)
    run_next_job()
    queued.refresh_from_db()
    assert queued.status == "queued"

    def refused(self: FakeSMTP, recipient: str) -> tuple[int, bytes]:
        raise smtplib.SMTPRecipientsRefused({recipient: (550, b"x")})

    monkeypatch.setattr(FakeSMTP, "rcpt", refused)
    run_next_job()
    queued.refresh_from_db()
    assert queued.status == "queued"  # SMTPException ohne Code: vorübergehend behandelt


def test_response_exception_with_permanent_code(
    queued: MailJob, smtp: type[FakeSMTP], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(self: FakeSMTP, sender: str) -> tuple[int, bytes]:
        raise smtplib.SMTPSenderRefused(553, b"nein", sender)

    monkeypatch.setattr(FakeSMTP, "mail", refuse)
    run_next_job()
    queued.refresh_from_db()
    assert queued.status == "failed"


def test_stale_running_job_becomes_unknown_not_resent(
    queued: MailJob, smtp: type[FakeSMTP]
) -> None:
    claimed = claim_next()
    assert claimed is not None
    assert claim_next() is None
    assert recover_stale_jobs() == 0
    MailJob.objects.filter(pk=queued.pk).update(heartbeat_at=timezone.now() - timedelta(hours=1))
    assert recover_stale_jobs() == 1
    queued.refresh_from_db()
    assert queued.status == "unknown"
    assert "unklar" in queued.error
    assert run_next_job() is False
    assert smtp.sent == []


def test_command_once(
    queued: MailJob, smtp: type[FakeSMTP], capsys: pytest.CaptureFixture[str]
) -> None:
    call_command("run_function_worker", "--once")
    assert "Job abgearbeitet." in capsys.readouterr().out
    queued.refresh_from_db()
    assert queued.status == "sent"
    call_command("run_function_worker", "--once")


def test_command_loop_stops_on_signal(db: None, monkeypatch: pytest.MonkeyPatch) -> None:
    import signal  # noqa: PLC0415
    import time  # noqa: PLC0415

    from apps.functions.management.commands import run_function_worker  # noqa: PLC0415

    handlers: dict[str, Any] = {}
    monkeypatch.setattr(run_function_worker, "run_next_job", lambda: False)
    monkeypatch.setattr(signal, "signal", lambda _n, h: handlers.setdefault("h", h))
    monkeypatch.setattr(time, "sleep", lambda _s: handlers["h"](15, None))
    call_command("run_function_worker", "--interval", "0.1")


def test_purge_removes_old_logs_and_finished_jobs_but_keeps_open_ones(
    queued: MailJob, capsys: pytest.CaptureFixture[str]
) -> None:
    from apps.functions import retention  # noqa: PLC0415
    from apps.functions.models import FunctionExecution  # noqa: PLC0415

    old = timezone.now() - timedelta(days=40)
    base = {"domain": queued.domain, "path": "/api/contact", "message": {"body": "personenbezogen"}}
    jobs = {
        status: MailJob.objects.create(
            execution_id=uuid.uuid4(), environment="production", status=status, **base
        )
        for status in ("sent", "failed", "simulated", "queued", "running", "unknown")
    }
    MailJob.objects.update(created_at=old)
    FunctionExecution.objects.update(created_at=old)
    fresh = MailJob.objects.create(
        execution_id=uuid.uuid4(), environment="production", status="sent", **base
    )
    result = retention.purge(30)
    assert result["mail_jobs"] == 3
    assert result["executions"] >= 1
    remaining = set(MailJob.objects.values_list("status", flat=True))
    assert remaining == {"queued", "running", "unknown", "sent"}
    assert MailJob.objects.filter(pk=fresh.pk).exists()
    assert not MailJob.objects.filter(pk=jobs["sent"].pk).exists()
    call_command("purge_function_logs", "--days", "30")
    assert "gelöscht" in capsys.readouterr().out
    with pytest.raises(CommandError, match="mindestens 1"):
        call_command("purge_function_logs", "--days", "0")


def test_starttls_is_used_when_enabled_and_failure_is_retried(
    queued: MailJob, smtp: type[FakeSMTP], settings: Any
) -> None:
    settings.FUNCTIONS_SMTP_STARTTLS = True
    assert run_next_job() is True
    assert smtp.log.index("starttls") < smtp.log.index(
        next(x for x in smtp.log if x.startswith("mail "))
    )
    assert smtp.log.count("ehlo") == 1
    queued.refresh_from_db()
    assert queued.status == MailJob.Status.SENT


def test_starttls_unsupported_never_sends_in_clear_text(
    queued: MailJob, smtp: type[FakeSMTP], settings: Any
) -> None:
    settings.FUNCTIONS_SMTP_STARTTLS = True
    smtp.plan = {"starttls": True}
    run_next_job()
    queued.refresh_from_db()
    assert queued.status != MailJob.Status.SENT
    assert smtp.sent == []
    assert not any(x.startswith("mail ") for x in smtp.log)


def test_starttls_stays_off_by_default(queued: MailJob, smtp: type[FakeSMTP]) -> None:
    run_next_job()
    assert "starttls" not in smtp.log


@pytest.mark.parametrize("port", [587, 465])
def test_provider_delivery(
    domain: Domain,
    admin_user: Any,
    monkeypatch: pytest.MonkeyPatch,
    smtp: type[FakeSMTP],
    port: int,
) -> None:
    mail_endpoint(admin_user, domain)
    connection = {
        "host": "smtp.example.org",
        "port": port,
        "username": "account",
        "password": "private-value",
    }
    services.save_provider(admin_user, domain, "shop", connection)
    provider = domain.smtp_providers.get()
    domain.delivery_profiles.update(provider=provider)
    snapshot = deploy(domain).config_snapshot
    assert "private-value" not in str(snapshot)
    assert not runtime_problems(domain, snapshot)
    assert call(domain=domain, data=GOOD).status_code == 202
    job = MailJob.objects.get()
    assert job.message["provider"] == provider.pk
    assert "private-value" not in str(job.message)

    class AuthSMTP(FakeSMTP):
        def login(self, username: str, password: str) -> None:
            assert (username, password) == ("account", "private-value")
            self.log.append("login")

    monkeypatch.setattr(mailer, "ProviderSMTP", AuthSMTP)
    assert run_next_job()
    assert smtp.sent
    assert smtp.log[0] == f"connect smtp.example.org:{port}"
    assert smtp.log[1 : smtp.log.index("login")] == (["starttls", "ehlo"] if port == 587 else [])
    domain.smtp_providers.update(enabled=False)
    assert runtime_problems(domain, snapshot)
    assert mailer.deliver(job.message, "test", domain.pk).state == mailer.FAILED
    domain.smtp_providers.update(enabled=True)
    other = Domain.objects.create(hostname="another.example.org")
    assert mailer.deliver(job.message, "test", other.pk).state == mailer.FAILED
    domain.smtp_providers.update(ciphertext="broken")
    assert mailer.deliver(job.message, "test", domain.pk).state == mailer.FAILED
    assert len(smtp.sent) == 1


def test_provider_socket(settings: Any) -> None:
    settings.FUNCTIONS_HTTP_ALLOW_PRIVATE = True
    client = mailer.ProviderSMTP()
    with pytest.raises(BlockedTargetError):
        client._get_socket("127.0.0.1", 587, 5)
    with (
        patch.object(mailer, "resolve_public", return_value="1.1.1.1"),
        patch("socket.create_connection") as connect,
        patch.object(mailer, "strict_context") as tls,
    ):
        assert client._get_socket("smtp.example.org", 587, 5) is connect.return_value
        connect.assert_called_once_with(("1.1.1.1", 587), 5)
        client._get_socket("smtp.example.org", 465, 5)
        tls.return_value.wrap_socket.assert_called_once_with(
            connect.return_value, server_hostname="smtp.example.org"
        )


def test_sender_rejected(queued: MailJob, smtp: type[FakeSMTP]) -> None:
    smtp.plan = {"mail": 550}
    run_next_job()
    queued.refresh_from_db()
    assert queued.status == "failed"
    assert "Absender" in queued.error
    assert not smtp.sent


def test_quit_error_after_data_does_not_repeat_delivery(
    queued: MailJob, smtp: type[FakeSMTP]
) -> None:
    smtp.plan = {"quit": True}
    run_next_job()
    queued.refresh_from_db()
    assert queued.status == "sent"
    assert not run_next_job()
