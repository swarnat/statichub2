"""Die Beispiel-Umgebungsdateien dürfen nur Variablen nennen, die die Einstellungen auch lesen."""

import re
from pathlib import Path

import pytest
import yaml

from apps.ops.caddy import NODE_PORT
from apps.stats import geoip as geo_module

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
    for stack in (standard, slim):
        geoip, loglynx = stack["services"]["geoip"], stack["services"]["loglynx"]
        assert geoip["command"][2] == geo_module.__name__
        assert str(geo_module.TARGET) == loglynx["environment"]["GEOIP_COUNTRY_DB"]
        assert geoip["image"] == stack["services"]["django"]["image"]


def test_node_stacks_match_the_code() -> None:
    base = yaml.safe_load((ROOT / "deploy/compose.yaml").read_text())
    slim = yaml.safe_load((ROOT / "deploy/compose.slim.yaml").read_text())
    extra = yaml.safe_load((ROOT / "deploy/compose.nodes.yaml").read_text())
    node = yaml.safe_load((ROOT / "deploy/compose.node.yaml").read_text())
    sync = extra["services"]["node-sync"]
    for volume in sync["volumes"]:
        name, _, mode = volume.split(":")
        assert mode == "ro"
        assert name in base["volumes"]
        assert name in slim["volumes"]
    # Ohne VPN-Adresse startet nichts, der Eingang darf nie auf allen Adressen liegen.
    (port,) = extra["services"]["caddy"]["ports"]
    assert port.startswith("${STATICHUB_NODE_BIND:?")
    assert port.endswith(f":{NODE_PORT}")
    # Der Knoten bekommt weder Datenbank noch Plattform-Secrets.
    assert "env_file" not in node["services"]["agent"]
    assert set(node["services"]["agent"]["environment"]) == {
        "HOME",
        "STATICHUB_MASTER",
        "STATICHUB_NODE_TOKEN",
        "STATICHUB_FORMS_UPSTREAM",
    }
    # Der Agent liest das Access-Log nur, sein Lesestand liegt im eigenen Volume.
    assert "node-logs:/logs:ro" in node["services"]["agent"]["volumes"]
    assert "node-logs:/logs" in node["services"]["caddy"]["volumes"]
    paths = extra["services"]["loglynx"]["environment"]["CADDY_LOG_PATH"].split(",")
    for stack in (base, slim):
        assert stack["services"]["loglynx"]["environment"]["CADDY_LOG_PATH"] == paths[0]
        assert stack["services"]["loglynx"]["environment"]["BATCH_SIZE"] == "10000"
    assert paths[1] == str(Path(paths[0]).with_name("nodes.log"))
    # Der Formulardienst verarbeitet Eingaben von Besuchern und sieht keine Zertifikate.
    forms = node["services"]["forms"]
    assert forms["volumes"] == ["node-queue:/queue"]
    assert "ports" not in forms
    assert "--workers=1" in forms["command"]
