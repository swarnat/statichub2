"""Den Compose-Startbefehl mit synthetischen Zugangsdaten ohne Docker testen."""

import subprocess
from pathlib import Path

import pytest
import yaml


def _start(tmp_path: Path, provider: str, data: str) -> subprocess.CompletedProcess[str]:
    secret = tmp_path / "token"
    secret.write_text(data)
    compose = yaml.safe_load(Path("deploy/compose.dns.yaml").read_text())
    script = compose["services"]["caddy"]["command"][0].replace("$$", "$")
    script = script.replace("/run/secrets/caddy_dns_token", '"$TEST_FILE"')
    script = script.split("exec /modules/caddy run")[0] + "env"
    return subprocess.run(
        ["/bin/sh", "-ec", script],
        env={"PROVIDER": provider, "TEST_FILE": str(secret)},
        text=True,
        capture_output=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("provider", "data", "expected"),
    [
        ("netcup", "123\nabc\np $()=\\#\n", "API_PASSWORD=p $()=\\#"),
        ("inwx", "user\npass", "SHARED_SECRET="),
        ("inwx", "user\npass\noptional", "SHARED_SECRET=optional"),
        ("rfc2136", "ns:53\nkey\nhmac-sha256\nYWJjZA==", "KEY=YWJjZA=="),
        ("cloudflare", "0" * 35, "TOKEN=" + "0" * 35),
        ("cloudflare", "cfut_" + "0" * 256, "TOKEN=cfut_" + "0" * 256),
        ("ionos", "prefix.value", "TOKEN=prefix.value"),
    ],
)
def test_literal_fields(tmp_path: Path, provider: str, data: str, expected: str) -> None:
    result = _start(tmp_path, provider, data)
    assert result.returncode == 0
    assert f"STATICHUB_DNS_{expected}" in result.stdout.splitlines()


@pytest.mark.parametrize(
    ("provider", "data"),
    [
        ("inwx", "user\n"),
        ("netcup", "123\n\nprivate"),
        ("rfc2136", "ns:53\nkey\nhmac-sha256"),
        ("cloudflare", "0" * 34),
        ("cloudflare", "cfat_" + "0" * 257),
        ("ionos", "private"),
        ("desec", "private\nextra"),
        ("acmedns", ""),
    ],
)
def test_invalid_fields_fail_closed(tmp_path: Path, provider: str, data: str) -> None:
    result = _start(tmp_path, provider, data)
    assert result.returncode != 0
    assert "private" not in result.stderr
    assert not result.stdout
