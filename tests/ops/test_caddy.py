"""Tests der Caddy-Konfiguration, des TLS-Freigabe-Endpunkts und des Syncs."""

import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client

from apps.domains.hosts import HostKind, classify_host
from apps.domains.models import Domain
from apps.ops import caddy
from apps.ops.caddy import RenderOptions, render_caddyfile


@pytest.fixture
def domains(db: None) -> tuple[Domain, Domain]:
    return (
        Domain.objects.create(hostname="a.example.de", loglynx_enabled=True),
        Domain.objects.create(hostname="b.example.de"),
    )


def test_render_contains_domain_roots_by_uuid(domains: tuple[Domain, Domain]) -> None:
    a, b = domains
    text = render_caddyfile()
    assert f"/domains/{a.uuid}/live" in text
    assert f"/domains/{b.uuid}/live" in text
    assert "a.example.de {" in text
    assert "admin.example.net {" in text
    assert "api.example.net {" in text
    assert "*.preview.example.net {" in text
    assert "ask http://127.0.0.1:8000/internal/tls/ask" in text
    assert f"header_up X-StaticHub-Domain {a.uuid}" in text


def test_access_log_only_for_enabled_domains(domains: tuple[Domain, Domain]) -> None:
    text = render_caddyfile()
    a_block = text.split("a.example.de {")[1].split("\n}\n")[0]
    b_block = text.split("b.example.de {")[1].split("\n}\n")[0]
    assert "wrap json" in a_block
    assert "request>headers>Cookie delete" in a_block
    assert "request>headers>Authorization delete" in a_block
    assert "resp_headers>Set-Cookie delete" in a_block
    assert "log {" not in b_block
    assert text.count("wrap json") == 1
    # Plattform- und Preview-Hosts loggen nie
    admin_block = text.split("admin.example.net {")[1].split("\n}\n")[0]
    assert "log" not in admin_block


def test_internal_paths_blocked_on_public_hosts(db: None) -> None:
    text = render_caddyfile()
    assert text.count("@internal path /internal /internal/*") == 2


@pytest.mark.parametrize("nodes", [False, True])
def test_certificate_is_not_requested_while_switched_off(
    domains: tuple[Domain, Domain], settings: Any, nodes: bool
) -> None:
    settings.NODES_ENABLED = nodes
    a, _ = domains
    assert "skip_install_trust" not in render_caddyfile()
    a.certificate_enabled = False
    a.save()
    text = render_caddyfile()
    a_block = text.split("\na.example.de {")[1].split("\n}\n")[0]
    b_block = text.split("\nb.example.de {")[1].split("\n}\n")[0]
    assert "\tskip_install_trust\n" in text
    assert "\ttls internal\n" in a_block
    assert "issuer acme" not in a_block
    assert "tls internal" not in b_block
    assert ("issuer acme" in b_block) is nodes
    assert "tls internal" not in render_caddyfile(RenderOptions(https=False))


def test_http_only_render_for_tests(domains: tuple[Domain, Domain]) -> None:
    text = render_caddyfile(RenderOptions(https=False, http_port=8081))
    assert "http://a.example.de:8081 {" in text
    assert "auto_https off" in text
    assert "on_demand" not in text


def test_hostname_change_does_not_change_root(domains: tuple[Domain, Domain]) -> None:
    a, _ = domains
    before = render_caddyfile()
    a.hostname = "neu.example.de"
    a.save()
    after = render_caddyfile()
    assert f"/domains/{a.uuid}/live" in after
    assert "neu.example.de {" in after
    assert "a.example.de {" in before


# --- TLS-Freigabe ---------------------------------------------------------------


def test_tls_ask(client: Client, domains: tuple[Domain, Domain], settings: Any) -> None:
    settings.INTERNAL_TOKEN = "geheim"
    a, _ = domains
    ok = {"token": "geheim"}
    assert client.get("/internal/tls/ask", {**ok, "domain": "a.example.de"}).status_code == 200
    assert client.get("/internal/tls/ask", {**ok, "domain": "A.Example.DE"}).status_code == 200
    assert client.get("/internal/tls/ask", {**ok, "domain": a.draft_hostname}).status_code == 200
    live = {**ok, "domain": a.live_preview_hostname}
    assert client.get("/internal/tls/ask", live).status_code == 200
    assert client.get("/internal/tls/ask", {**ok, "domain": "admin.example.net"}).status_code == 200
    assert client.get("/internal/tls/ask", {**ok, "domain": "fremd.example.org"}).status_code == 404
    assert (
        client.get(
            "/internal/tls/ask", {**ok, "domain": "d-nope12.preview.example.net"}
        ).status_code
        == 404
    )
    assert client.get("/internal/tls/ask", {**ok, "domain": ""}).status_code == 404


def test_tls_ask_requires_token(
    client: Client, domains: tuple[Domain, Domain], settings: Any
) -> None:
    settings.INTERNAL_TOKEN = "geheim"
    query = {"domain": "a.example.de"}
    assert client.get("/internal/tls/ask", query).status_code == 403
    assert client.get("/internal/tls/ask", {**query, "token": "falsch"}).status_code == 403
    settings.INTERNAL_TOKEN = ""
    assert client.get("/internal/tls/ask", {**query, "token": ""}).status_code == 403


def test_classify_host(domains: tuple[Domain, Domain]) -> None:
    a, _ = domains
    match = classify_host("a.example.de:443")
    assert match is not None
    assert (match.kind, match.domain) == (HostKind.PRODUCTION, a)
    draft = classify_host(a.draft_hostname)
    assert draft is not None
    assert draft.kind == HostKind.DRAFT
    live = classify_host(a.live_preview_hostname)
    assert live is not None
    assert (live.kind, live.domain) == (HostKind.LIVE_PREVIEW, a)
    assert classify_host("l-nope12.preview.example.net") is None
    assert classify_host("l-.preview.example.net") is None
    assert classify_host("review.example.net") is None
    assert classify_host("api.example.net").kind == HostKind.API  # type: ignore[union-attr]
    assert classify_host("a b") is None


# --- Sync -----------------------------------------------------------------------


def test_sync_writes_only_validated_config(
    domains: tuple[Domain, Domain], tmp_path: Path, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.CADDY_CONFIG_PATH = tmp_path / "Caddyfile"
    settings.CADDY_BIN = "caddy"
    calls: list[list[str]] = []
    monkeypatch.setattr(caddy, "_run", calls.append)
    assert caddy.sync() is True
    assert (tmp_path / "Caddyfile").read_text() == render_caddyfile()
    assert [c[1] for c in calls] == ["validate", "reload"]
    assert caddy.sync() is False  # unverändert, kein erneuter Reload
    assert len(calls) == 2


def test_parallel_changes_do_not_restore_an_older_state(
    tmp_path: Path, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.CADDY_CONFIG_PATH = tmp_path / "Caddyfile"
    settings.CADDY_BIN = "caddy"
    state, entered, release = ["alt"], threading.Event(), threading.Event()
    monkeypatch.setattr(caddy, "render_caddyfile", lambda: state[0])

    def slow(_cmd: list[str]) -> None:
        entered.set()
        release.wait(5)

    monkeypatch.setattr(caddy, "_run", slow)
    first = threading.Thread(target=caddy.sync)
    first.start()
    assert entered.wait(5)
    state[0] = "neu"
    second = threading.Thread(target=caddy.sync)
    second.start()
    second.join(0.2)
    assert second.is_alive()
    release.set()
    first.join(5)
    second.join(5)
    assert (tmp_path / "Caddyfile").read_text() == "neu"


def test_reload_uses_admin_address_between_containers(
    domains: tuple[Domain, Domain], tmp_path: Path, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.CADDY_CONFIG_PATH = tmp_path / "Caddyfile"
    settings.CADDY_BIN = "caddy"
    settings.CADDY_ADMIN = "caddy:2019"
    calls: list[list[str]] = []
    monkeypatch.setattr(caddy, "_run", calls.append)
    assert caddy.sync() is True
    reload_cmd = calls[1]
    assert reload_cmd[reload_cmd.index("--address") + 1] == "caddy:2019"
    text = (tmp_path / "Caddyfile").read_text()
    assert "admin 0.0.0.0:2019" in text
    assert "origins caddy:2019 localhost:2019" in text


def test_admin_socket_is_valid_for_real_caddy(
    domains: tuple[Domain, Domain], settings: Any, tmp_path: Path
) -> None:
    settings.CADDY_ADMIN = "unix//run/caddy-admin/admin.sock"
    text = render_caddyfile()
    assert "\tadmin unix//run/caddy-admin/admin.sock|0222\n" in text
    assert ":2019" not in text
    if shutil.which("docker") is None:
        pytest.skip("Docker nicht verfügbar")
    (tmp_path / "Caddyfile").write_text(text)
    command = ["docker", "run", "--rm", "-v", f"{tmp_path}:/c:ro", "caddy:2", "caddy", "validate"]
    command += ["--adapter", "caddyfile", "--config", "/c/Caddyfile"]
    result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=60)
    assert result.returncode == 0, result.stderr


def test_startup_reloads_a_running_caddy_and_tolerates_a_missing_one(
    domains: tuple[Domain, Domain],
    tmp_path: Path,
    settings: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: Any,
) -> None:
    settings.CADDY_CONFIG_PATH = tmp_path / "Caddyfile"
    settings.CADDY_BIN = "caddy"
    calls: list[str] = []

    def run(cmd: list[str]) -> None:
        calls.append(cmd[1])
        if cmd[1] == "reload" and len(calls) == 3:
            raise caddy.CaddyError("connection refused")

    monkeypatch.setattr(caddy, "_run", run)
    with caplog.at_level("INFO"):
        call_command("sync_caddy", "--startup")
    assert "liest die Konfiguration beim Start" in caplog.text
    assert (tmp_path / "Caddyfile").exists()
    # Der offene Stand wird beim nächsten Start nachgeholt, danach ist nichts mehr zu tun.
    assert not caddy.is_applied()
    call_command("sync_caddy", "--startup")
    assert caddy.is_applied()
    assert calls == ["validate", "validate", "reload", "validate", "reload"]
    call_command("sync_caddy", "--startup")
    assert len(calls) == 5


def test_log_visible_address_contains_only_a_derived_token(
    client: Client, domains: tuple[Domain, Domain], settings: Any
) -> None:
    settings.INTERNAL_TOKEN = "geheimes-token"
    text = render_caddyfile()
    ask = next(line for line in text.splitlines() if "/internal/tls/ask" in line)
    token = ask.split("token=")[1]
    assert "geheimes-token" not in text
    assert "INTERNAL_TOKEN" not in ask
    query = {"token": token, "domain": "a.example.de"}
    assert client.get("/internal/tls/ask", query).status_code == 200
    # Für Funktionsaufrufe gilt das abgeleitete Token nicht.
    headers = {"X-StaticHub-Internal": token}
    assert client.get("/internal/functions/api/x", headers=headers).status_code == 403


def test_admin_interface_stays_local_by_default(domains: tuple[Domain, Domain]) -> None:
    assert "admin 0.0.0.0" not in render_caddyfile()


def test_invalid_config_is_never_written(
    domains: tuple[Domain, Domain], tmp_path: Path, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.CADDY_CONFIG_PATH = tmp_path / "Caddyfile"
    settings.CADDY_BIN = "caddy"
    (tmp_path / "Caddyfile").write_text("alt")

    def fail(cmd: list[str]) -> None:
        raise caddy.CaddyError("kaputt")

    monkeypatch.setattr(caddy, "_run", fail)
    with pytest.raises(caddy.CaddyError):
        caddy.sync()
    assert (tmp_path / "Caddyfile").read_text() == "alt"


def test_sync_without_binary_only_writes(
    domains: tuple[Domain, Domain], tmp_path: Path, settings: Any
) -> None:
    settings.CADDY_CONFIG_PATH = tmp_path / "x" / "Caddyfile"
    settings.CADDY_BIN = ""
    assert caddy.sync() is True
    assert (tmp_path / "x" / "Caddyfile").exists()
    with pytest.raises(caddy.CaddyError, match="nicht gesetzt"):
        caddy._caddy_cmd("validate")


def test_sync_command(
    domains: tuple[Domain, Domain],
    tmp_path: Path,
    settings: Any,
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings.CADDY_CONFIG_PATH = tmp_path / "Caddyfile"
    settings.CADDY_BIN = ""
    call_command("sync_caddy", "--print")
    assert "admin.example.net {" in capsys.readouterr().out
    call_command("sync_caddy")
    assert "aktualisiert" in capsys.readouterr().out
    call_command("sync_caddy")
    assert "Keine Änderung" in capsys.readouterr().out
    settings.CADDY_BIN = "caddy"
    settings.CADDY_CONFIG_PATH = tmp_path / "neu"
    with pytest.raises(CommandError):
        call_command("sync_caddy")  # caddy fehlt oder Konfiguration wird abgelehnt


def test_run_reports_missing_binary(settings: Any) -> None:
    with pytest.raises(caddy.CaddyError):
        caddy._run(["/nicht/vorhanden/caddy"])


def test_run_keeps_caddy_keys_out_of_the_home_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Im Produktionsimage ist das Home-Verzeichnis für Django nicht beschreibbar."""
    monkeypatch.setenv("XDG_DATA_HOME", "/nicht/vorhanden")
    seen = tmp_path / "pfad"
    caddy._run(["sh", "-c", f'touch "$XDG_DATA_HOME/key" && echo "$XDG_DATA_HOME" > {seen}'])
    assert not Path(seen.read_text().strip()).exists()


def test_run_reports_failure(tmp_path: Path) -> None:
    with pytest.raises(caddy.CaddyError):
        caddy._run(["false"])


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        (
            '{"level":"info","msg":"using config"}\n{"level":"error","msg":"dial unix: kaputt"}\n',
            "dial unix: kaputt",
        ),
        ("Error: unrecognized directive\n", "Error: unrecognized directive"),
        ("", ""),
        ("[1]", "[1]"),
    ],
)
def test_only_the_reason_is_reported(output: str, expected: str) -> None:
    assert caddy._reason(output) == expected


def test_domain_changes_trigger_sync_only_when_enabled(
    db: None,
    tmp_path: Path,
    settings: Any,
    monkeypatch: pytest.MonkeyPatch,
    django_capture_on_commit_callbacks: Any,
) -> None:
    calls: list[int] = []
    monkeypatch.setattr(caddy, "sync", lambda **_k: calls.append(1))
    settings.CADDY_AUTO_SYNC = False
    with django_capture_on_commit_callbacks(execute=True):
        Domain.objects.create(hostname="x.example.de")
    assert calls == []
    settings.CADDY_AUTO_SYNC = True
    with django_capture_on_commit_callbacks(execute=True):
        d = Domain.objects.create(hostname="y.example.de")
    assert len(calls) == 1
    with django_capture_on_commit_callbacks(execute=True):
        d.delete()
    assert len(calls) == 2


def test_sync_failure_in_signal_is_logged_not_raised(
    db: None,
    settings: Any,
    monkeypatch: pytest.MonkeyPatch,
    django_capture_on_commit_callbacks: Any,
) -> None:
    def boom(**_k: object) -> None:
        raise caddy.CaddyError("x")

    monkeypatch.setattr(caddy, "sync", boom)
    settings.CADDY_AUTO_SYNC = True
    with django_capture_on_commit_callbacks(execute=True):
        Domain.objects.create(hostname="z.example.de")
    assert Domain.objects.filter(hostname="z.example.de").exists()


# --- Echte Validierung mit Caddy (Docker) ---------------------------------------


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker nicht verfügbar")
def test_generated_caddyfile_is_valid_for_real_caddy(
    domains: tuple[Domain, Domain], tmp_path: Path
) -> None:
    domains[0].certificate_enabled = False
    domains[0].save()
    (tmp_path / "Caddyfile").write_text(render_caddyfile())
    result = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-e",
            "STATICHUB_INTERNAL_TOKEN=x",
            "-v",
            f"{tmp_path}:/etc/caddy:ro",
            "caddy:2",
            "caddy",
            "validate",
            "--adapter",
            "caddyfile",
            "--config",
            "/etc/caddy/Caddyfile",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    if "Unable to find image" in result.stderr and result.returncode != 0:
        pytest.skip("Caddy-Image nicht verfügbar")
    assert result.returncode == 0, result.stderr


def test_dynamic_endpoints_are_proxied_with_server_set_headers(db: None) -> None:
    Domain.objects.create(hostname="shop.example.de")
    text = render_caddyfile()
    assert "rewrite * /internal/functions{uri}" in text
    assert "header_up X-StaticHub-Internal {$STATICHUB_INTERNAL_TOKEN}" in text
    assert "header_up X-StaticHub-Domain " in text


@pytest.mark.parametrize(
    "provider", ["cloudflare", "hetzner", "ionos", "digitalocean", "desec", "duckdns"]
)
def test_wildcard_dns_only_for_preview(
    domains: tuple[Domain, Domain], settings: Any, provider: str
) -> None:
    settings.PREVIEW_TLS_MODE = "dns"
    settings.DNS_PROVIDER = provider
    text = render_caddyfile()
    assert "on_demand" not in text
    assert "/internal/tls/ask" not in text
    assert text.count("env.STATICHUB_DNS_TOKEN") == 1
    preview = text.split("*.preview.example.net {")[1].split("\n}")[0]
    assert f"dns {provider} {{env.STATICHUB_DNS_TOKEN}}" in preview
    assert "dns " not in render_caddyfile(RenderOptions(https=False))


@pytest.mark.parametrize(
    ("mode", "provider"), [("dns", ""), ("dns", "hetzner\n}"), ("dns_persist", ""), ("typo", "")]
)
def test_bad_tls_mode_preserves_config(
    db: None, tmp_path: Path, settings: Any, mode: str, provider: str
) -> None:
    settings.PREVIEW_TLS_MODE = mode
    settings.DNS_PROVIDER = provider
    path = tmp_path / "Caddyfile"
    path.write_text("before")
    settings.CADDY_CONFIG_PATH = path
    with pytest.raises(caddy.CaddyError):
        caddy.sync()
    assert path.read_text() == "before"


def test_validate_dns_uses_dummy_token(settings: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    settings.PREVIEW_TLS_MODE = "dns"
    settings.CADDY_BIN = "caddy"
    monkeypatch.setenv("STATICHUB_DNS_TOKEN", "not-for-validation")

    def capture(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert kwargs["env"]["STATICHUB_DNS_TOKEN"] == "0" * 40
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", capture)
    caddy.validate("test")


@pytest.mark.parametrize(
    ("provider", "fields"),
    [
        ("netcup", "customer_number api_key api_password"),
        ("inwx", "username password shared_secret"),
        ("rfc2136", "server key_name key_alg key"),
    ],
)
def test_dns_fields(db: None, settings: Any, provider: str, fields: str) -> None:
    settings.PREVIEW_TLS_MODE = "dns"
    settings.DNS_PROVIDER = provider
    text = render_caddyfile()
    assert text.count(f"dns {provider} {{") == 1
    for field in fields.split():
        assert f"{field} {{env.STATICHUB_DNS_{field.upper()}}}" in text
    assert ("propagation_timeout 20m" in text) == (provider == "netcup")


def test_acmedns_secret_only_on_server(
    db: None, settings: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings.PREVIEW_TLS_MODE = "dns"
    settings.DNS_PROVIDER = "acmedns"
    settings.CADDY_BIN = "caddy"
    target = tmp_path / "Caddyfile"
    settings.CADDY_CONFIG_PATH = target
    calls = []

    def capture(cmd: list[str]) -> None:
        calls.append(cmd[1])
        text = Path(cmd[cmd.index("--config") + 1]).read_text()
        path = text.split("dns acmedns ")[1].splitlines()[0]
        if cmd[1] == "validate":
            assert "example.net" in Path(path).read_text()
        else:
            assert path == "/run/secrets/caddy_dns_token"

    monkeypatch.setattr(caddy, "_run", capture)
    assert caddy.sync()
    assert calls == ["validate", "reload"]
    assert "dns acmedns /run/secrets/caddy_dns_token" in target.read_text()


def test_nodes_change_only_what_they_need(domains: tuple[Domain, Domain], settings: Any) -> None:
    before = render_caddyfile()
    assert ":8090" not in before
    assert "tlsalpn" not in before
    settings.NODES_ENABLED = True
    settings.ACME_DIRECTORY = "https://acme.example.net/dir"
    text = render_caddyfile()
    assert "http://:8090 {" in text
    assert "handle /.well-known/statichub-node {" in text
    assert ".well-known/statichub-node" not in before
    assert "reverse_proxy node-sync:8000" in text
    assert text.count("disable_tlsalpn_challenge") == 2  # nur Produktionsdomains
    assert "acme_ca https://acme.example.net/dir" in text
    assert "tls {" not in render_caddyfile(RenderOptions(https=False))
