"""Die Beispiel-Umgebungsdateien dürfen nur Variablen nennen, die die Einstellungen auch lesen."""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ["deploy/env.example", ".env.example"]


# Werte, die nur Docker Compose liest (Datenbank und Auswahl der Dienste).
COMPOSE_ONLY = {"POSTGRES_PASSWORD", "STATICHUB_DB_PASSWORD", "COMPOSE_PROFILES"}


def _declared(path: Path) -> set[str]:
    return set(re.findall(r"^([A-Z][A-Z0-9_]+)=", path.read_text(), flags=re.MULTILINE))


@pytest.mark.parametrize("example", EXAMPLES)
def test_example_variables_are_read_by_settings(example: str) -> None:
    settings_text = (ROOT / "config/settings/base.py").read_text()
    settings_text += (ROOT / "config/platform_hosts.py").read_text()
    unknown = {
        name
        for name in _declared(ROOT / example) - COMPOSE_ONLY
        if f'"{name}"' not in settings_text
    }
    assert not unknown, f"{example} nennt Variablen, die keine Einstellung liest: {sorted(unknown)}"


def test_dockerignore_excludes_env_files_in_every_directory() -> None:
    """`deploy/.env` enthält alle Geheimnisse und darf nie in das (veröffentlichte) Image gelangen."""
    lines = (ROOT / ".dockerignore").read_text().splitlines()
    assert "**/.env" in lines


def test_profiles_and_shared_storage() -> None:
    standard, slim = (
        yaml.safe_load((ROOT / "deploy" / name).read_text())
        for name in ("compose.yaml", "compose.slim.yaml")
    )
    assert standard["name"] == slim["name"] == "statichub-prod"
    for stack in (standard, slim):
        env = stack["services"]["django"]["environment"]
        assert env["STATICHUB_PROFILES"].startswith("${COMPOSE_PROFILES")
    for service in ("django", "postgres", "caddy"):
        assert set(slim["services"][service]["volumes"]) <= set(
            standard["services"][service]["volumes"]
        )
    for name in ("postgres", "caddy", "loglynx"):
        assert slim["services"][name] == standard["services"][name]
