"""Die Beispiel-Umgebungsdateien dürfen nur Variablen nennen, die die Einstellungen auch lesen."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ["deploy/env.example", ".env.example"]


# Werte, die nur Docker Compose liest (Datenbank-Container und Passwort in der DATABASE_URL).
COMPOSE_ONLY = {"POSTGRES_PASSWORD", "STATICHUB_DB_PASSWORD"}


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
