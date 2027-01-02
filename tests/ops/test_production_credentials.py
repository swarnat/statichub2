"""Start mit Platzhaltern verhindern, ohne Zugangsdaten auszugeben."""

import os
import secrets
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured

from config.production_credentials import validate_credentials

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def credentials(settings: Any) -> Any:
    settings.SECRET_KEY = secrets.token_hex(32)
    settings.INTERNAL_TOKEN = secrets.token_hex(32)
    settings.SECRETS_KEY = Fernet.generate_key().decode()
    return settings


@pytest.mark.usefixtures("credentials")
def test_valid_credentials() -> None:
    validate_credentials()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SECRET_KEY", "change-me"),
        ("SECRET_KEY", "abcd" * 16),
        ("SECRET_KEY", "django-insecure-" + "abcdef" * 10),
        ("INTERNAL_TOKEN", " "),
        ("INTERNAL_TOKEN", "change-me"),
        ("SECRETS_KEY", "change-me"),
    ],
)
def test_invalid_credentials(credentials: Any, name: str, value: str) -> None:
    setattr(credentials, name, value)
    with pytest.raises(ImproperlyConfigured, match=name) as error:
        validate_credentials()
    assert value.strip() == "" or value not in str(error.value)


def test_separate_credentials(credentials: Any) -> None:
    credentials.INTERNAL_TOKEN = credentials.SECRET_KEY
    with pytest.raises(ImproperlyConfigured, match="verschieden"):
        validate_credentials()


@pytest.mark.parametrize(("admin", "app"), [("change-me", "app"), ("admin", ""), ("same", "same")])
def test_database_refuses_defaults(admin: str, app: str) -> None:
    stack = yaml.safe_load((ROOT / "deploy/compose.yaml").read_text())
    script = stack["services"]["postgres"]["entrypoint"][-1]
    guard = script.split("cat >", 1)[0].replace("$$", "$")
    result = subprocess.run(
        ["bash", "-ec", guard],
        env={**os.environ, "POSTGRES_PASSWORD": admin, "STATICHUB_DB_PASSWORD": app},
        capture_output=True,
        check=False,
    )
    assert result.returncode == 1
    assert b"Platzhalter" in result.stderr or b"verschiedene" in result.stderr


def test_development_ports_are_local() -> None:
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    for service in services.values():
        for port in service["ports"]:
            assert port.startswith("127.0.0.1:")
