"""Die Anmeldung bremst das Durchprobieren von Passwörtern."""

from datetime import timedelta
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, RequestFactory
from django.utils import timezone

from apps.core import login
from apps.core.models import LoginAttempt

PAGES = ["/login/", "/admin/login/"]
PASSWORD = "richtig-langes-passwort"
HOME, OTHER = "93.184.216.34", "93.184.216.35"


@pytest.fixture(autouse=True)
def admin(db: None) -> None:
    get_user_model().objects.create_superuser("chefin", password=PASSWORD)


def attempt(page: str, password: str, *, name: str = "chefin", ip: str = HOME) -> Any:
    data = {"username": name, "password": password}
    return Client().post(page, data, headers={"X-Forwarded-For": ip})


@pytest.mark.parametrize("page", PAGES)
def test_correct_password_is_refused_after_too_many_failures(page: str) -> None:
    for _ in range(login.MAX_PER_ACCOUNT):
        assert "Zu viele" not in attempt(page, "falsch").content.decode()
    blocked = attempt(page, PASSWORD)
    assert blocked.status_code == 200
    assert "Zu viele Fehlversuche" in blocked.content.decode()
    # Die andere Anmeldeseite ist kein Umweg, auch nicht mit anderer Schreibweise.
    other = next(p for p in PAGES if p != page)
    assert attempt(other, PASSWORD).status_code == 200
    assert "Zu viele" in attempt(page, "falsch", name="CHEFIN").content.decode()


def test_other_address_is_not_locked_out_by_an_attacker() -> None:
    for _ in range(login.MAX_PER_ACCOUNT + 1):
        attempt("/login/", "falsch")
    assert attempt("/login/", PASSWORD, ip=OTHER).status_code == 302


def test_forged_forwarding_entry_does_not_reset_the_limit() -> None:
    for number in range(login.MAX_PER_ACCOUNT):
        attempt("/login/", "falsch", ip=f"8.8.8.{number}, {HOME}")
    assert attempt("/login/", PASSWORD).status_code == 200


def test_success_resets_and_window_expires() -> None:
    for _ in range(login.MAX_PER_ACCOUNT - 1):
        attempt("/login/", "falsch")
    assert attempt("/login/", PASSWORD).status_code == 302
    assert not LoginAttempt.objects.exists()
    for _ in range(login.MAX_PER_ACCOUNT + 1):
        attempt("/login/", "falsch")
    assert attempt("/login/", PASSWORD).status_code == 200
    LoginAttempt.objects.update(created_at=timezone.now() - login.WINDOW - timedelta(seconds=1))
    assert attempt("/login/", PASSWORD).status_code == 302


def test_many_accounts_from_one_public_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(login, "MAX_PER_CLIENT", 3)
    for number in range(3):
        attempt("/login/", "falsch", name=f"name{number}")
    assert attempt("/login/", PASSWORD).status_code == 200
    assert attempt("/login/", PASSWORD, ip=OTHER).status_code == 302
    # Hinter einer internen Adresse können alle Besucher stecken, dort zählt nur das Konto.
    for number in range(4):
        attempt("/login/", "falsch", name=f"name{number}", ip="172.18.0.1")
    assert attempt("/login/", PASSWORD, ip="172.18.0.1").status_code == 302


def test_nothing_readable_is_stored_and_command_unlocks(capsys: Any) -> None:
    for _ in range(login.MAX_PER_ACCOUNT + 1):
        attempt("/login/", "falsch")
    row = LoginAttempt.objects.values_list("account", "client").first()
    assert row is not None
    assert "chefin" not in "".join(row)
    assert HOME not in "".join(row)
    call_command("unlock_logins")
    assert "10 Fehlversuche" in capsys.readouterr().out
    assert attempt("/login/", PASSWORD).status_code == 302


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("2606:4700:1:2:aaaa::1", ("2606:4700:1:2::/64", True)),
        ("::ffff:93.184.216.34", (HOME, True)),
        ("10.0.0.5", ("10.0.0.5", False)),
        ("unsinn", ("", False)),
    ],
)
def test_client_network(address: str, expected: tuple[str, bool]) -> None:
    request = RequestFactory().get("/", headers={"X-Forwarded-For": address})
    assert login.client_network(request) == expected


def test_client_network_without_request() -> None:
    assert login.client_network(None) == ("", False)
