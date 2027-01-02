"""Erzeugt, prüft und aktiviert die Caddy-Konfiguration aus der Datenbank.

Produktionsdomains zeigen auf `domains/<uuid>/live`. Ein normales Deployment
ändert nur diesen Zeiger und braucht deshalb keinen Reload. Die Konfiguration
ändert sich nur, wenn Domains, ihre Schalter für LogLynx und Zertifikat oder
ihr Passwortschutz geändert werden.
"""

import contextlib
import fcntl
import json
import logging
import os

# Ausgeführt werden nur vom Betreiber konfigurierte Befehle, nie Benutzereingaben.
import subprocess  # nosec B404
import tempfile
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.utils.crypto import salted_hmac

from apps.domains.models import Domain
from apps.nodes.caddyfile import HEALTH_PATH

from .logformat import access_log
from .protection import STRIP_CREDENTIALS, basic_auth
from .proxy import BODY_LIMIT, admin_api

logger = logging.getLogger(__name__)
_TIMEOUT = 60


class CaddyError(Exception):
    """Konfiguration ungültig oder Caddy nicht erreichbar."""


@dataclass(frozen=True)
class RenderOptions:
    """Optionen, vor allem für Tests ohne TLS."""

    https: bool = True
    http_port: int | None = None


def _addr(host: str, opts: RenderOptions) -> str:
    if opts.https:
        return host
    # Nur für Tests ohne TLS (`https=False`), die Produktion nutzt immer https.
    return f"http://{host}" + (f":{opts.http_port}" if opts.http_port else "")  # NOSONAR


def ask_token() -> str:
    """Eigenes Token nur für die TLS-Freigabe, denn Caddy schreibt die Adresse ins Fehlerlog."""
    if not settings.INTERNAL_TOKEN:
        return ""
    return salted_hmac(
        "statichub.tls.ask", "", secret=settings.INTERNAL_TOKEN, algorithm="sha256"
    ).hexdigest()


def _to_django(extra: str = "") -> str:
    """Weiterleitung mit gesammeltem Request, siehe `BODY_LIMIT`."""
    return f"""		request_body {{
			max_size {BODY_LIMIT}
		}}
		reverse_proxy {settings.DJANGO_UPSTREAM} {{
			request_buffers {BODY_LIMIT}
{extra}		}}
"""


def _global(opts: RenderOptions) -> str:
    lines = ["{"]
    if opts.https:
        lines.append(f"\temail {settings.ACME_EMAIL}")
        if Domain.objects.filter(certificate_enabled=False).exists():
            # Caddys eigene Stelle gehört nicht in den Zertifikatsspeicher des Containers.
            lines.append("\tskip_install_trust")
        if settings.ACME_DIRECTORY:
            lines.append(f"\tacme_ca {settings.ACME_DIRECTORY}")
        if settings.PREVIEW_TLS_MODE == "on_demand":
            lines += [
                "\ton_demand_tls {",
                f"\t\task http://{settings.DJANGO_UPSTREAM}/internal/tls/ask?token={ask_token()}",
                "\t}",
            ]
        if settings.CADDY_ADMIN:
            lines.append(admin_api(settings.CADDY_ADMIN))
    else:
        lines += ["\tauto_https off", "\tadmin off"]
    lines.append("}")
    return "\n".join(lines)


# Als `handle`, denn Caddy wertet ein einzelnes `respond` erst nach allen `handle`-Blöcken aus.
_NO_INTERNAL = """	@internal path /internal /internal/*
	handle @internal {
		respond 404
	}
"""


def _admin_block(opts: RenderOptions) -> str:
    editor = ""
    if settings.FEATURES.editor:
        # Medien sind größer. Django weist Aufrufe ohne Sitzung vor dem Lesen ab.
        editor = f"""	@upload path /domains/*/editor/*
	handle @upload {{
		request_body {{
			max_size {settings.EDITOR_MEDIA_TOTAL_BYTES + 1024 * 1024}
		}}
		reverse_proxy {settings.DJANGO_UPSTREAM} {{
			request_buffers {BODY_LIMIT}
		}}
	}}
"""
    return f"""{_addr(settings.ADMIN_HOST, opts)} {{
	encode zstd gzip
{_NO_INTERNAL}	handle_path /static/* {{
		root * {settings.CADDY_STATIC_ROOT}
		file_server
	}}
{editor}	handle {{
{_to_django()}	}}
}}"""


def _api_block(opts: RenderOptions) -> str:
    return f"""{_addr(settings.API_HOST, opts)} {{
	@deploy path /api/v1/deployments /api/v1/deployments/*
	handle @deploy {{
		request_body {{
			max_size {settings.UPLOAD_MAX_BYTES}
		}}
		reverse_proxy {settings.DEPLOY_UPSTREAM or settings.DJANGO_UPSTREAM}
	}}
	handle {{
		respond 404
	}}
}}"""


_TOKEN_PROVIDERS = {"cloudflare", "hetzner", "ionos", "digitalocean", "desec", "duckdns"}
_DNS_FIELDS = {
    "netcup": ("customer_number", "api_key", "api_password"),
    "inwx": ("username", "password", "shared_secret"),
    "rfc2136": ("server", "key_name", "key_alg", "key"),
}
_ACME_DNS_FILE = "/run/secrets/caddy_dns_token"


def _dns_directive(provider: str) -> str:
    if provider in _TOKEN_PROVIDERS:
        return f"dns {provider} {{env.STATICHUB_DNS_TOKEN}}"
    if provider == "acmedns":
        return f"dns acmedns {_ACME_DNS_FILE}"
    if provider not in _DNS_FIELDS:
        raise CaddyError("Unbekannter Anbieter in STATICHUB_DNS_PROVIDER.")
    lines = [f"dns {provider} {{"]
    lines.extend(
        f"\t\t\t{field} {{env.STATICHUB_DNS_{field.upper()}}}" for field in _DNS_FIELDS[provider]
    )
    lines.append("\t\t}")
    if provider == "netcup":
        lines.append("\t\tpropagation_timeout 20m")
    return "\n".join(lines)


def _preview_tls() -> str:
    mode = settings.PREVIEW_TLS_MODE
    if mode == "on_demand":
        directive = "on_demand"
    elif mode == "dns":
        directive = _dns_directive(settings.DNS_PROVIDER)
    elif mode == "dns_persist":
        raise CaddyError("dns_persist ist reserviert. Caddy unterstützt dns-persist-01 noch nicht.")
    else:
        raise CaddyError("STATICHUB_PREVIEW_TLS_MODE muss on_demand oder dns sein.")
    return f"\ttls {{\n\t\t{directive}\n\t}}\n"


def _preview_block(opts: RenderOptions) -> str:
    tls = _preview_tls() if opts.https else ""
    addr = _addr("*." + settings.PREVIEW_BASE_DOMAIN, opts)
    return f"""{addr} {{
{tls}	encode zstd gzip
{_NO_INTERNAL}	handle {{
{_to_django()}	}}
}}"""


NODE_PORT = 8090


def _node_block(opts: RenderOptions) -> str:
    """Eingang für Knoten und dieselbe Prüfadresse wie auf ihnen, für DNS mit Health-Check.

    Compose veröffentlicht den Port des Eingangs nur auf der VPN-Adresse.
    """
    # Die Besucheradresse stammt vom Knoten. Django prüft dessen Token vor jeder Verwendung.
    address = f"http://:{NODE_PORT}"  # NOSONAR - verschlüsselt wird durch das VPN
    # Der Health-Check fragt die IP-Adresse ab, deshalb gilt der Block für jeden Host.
    health = "http://" + (f":{opts.http_port}" if opts.http_port else "")  # NOSONAR
    return f"""{address} {{
	handle /node/v1/* {{
		reverse_proxy {settings.NODE_SYNC_UPSTREAM}
	}}
	handle_path /node/functions/* {{
		rewrite * /internal/node-functions{{uri}}
		reverse_proxy {settings.DJANGO_UPSTREAM} {{
			request_buffers {BODY_LIMIT}
			header_up Host {settings.ADMIN_HOST}
			header_up X-Forwarded-Proto https
			header_up X-Forwarded-For {{header.X-StaticHub-Client}}
		}}
	}}
	handle {{
		respond 404
	}}
}}

{health} {{
	handle {HEALTH_PATH} {{
		respond "ok" 200
	}}
	handle {{
		respond 404
	}}
}}"""


def _production_tls(domain: Domain, opts: RenderOptions) -> str:
    """Mit Knoten nur HTTP-01: Diese Anfragen leiten sie weiter, TLS-ALPN endet bei ihnen.

    Ohne Anforderung stellt Caddy selbst ein Zertifikat aus. HTTPS bleibt damit an, denn
    über HTTP würden Formulareingaben unverschlüsselt übertragen.
    """
    if opts.https and not domain.certificate_enabled:
        return "\ttls internal\n"
    if not (opts.https and settings.NODES_ENABLED):
        return ""
    return f"""	tls {{
		issuer acme {{
			email {settings.ACME_EMAIL}
			disable_tlsalpn_challenge
		}}
	}}
"""


def _production_block(domain: Domain, opts: RenderOptions) -> str:
    access = ""
    if domain.access_enabled:
        access = basic_auth(domain.hostname, domain.access_username, domain.access_password_hash)
    functions = """	handle /api/* {
		respond 404
	}
"""
    if settings.FEATURES.functions:
        strip = STRIP_CREDENTIALS if access else ""
        headers = f"""			header_up X-StaticHub-Domain {domain.uuid}{strip}
			header_up X-StaticHub-Internal {{$STATICHUB_INTERNAL_TOKEN}}
			header_up Host {settings.ADMIN_HOST}
"""
        functions = f"""	handle /api/* {{
		rewrite * /internal/functions{{uri}}
{_to_django(headers)}	}}
"""
    log = ""
    if settings.FEATURES.statistics and domain.loglynx_enabled:
        log = access_log(settings.CADDY_ACCESS_LOG)
    return f"""{_addr(domain.hostname, opts)} {{
{_production_tls(domain, opts)}{access}	encode zstd gzip
	root * {settings.CADDY_RELEASE_ROOT}/domains/{domain.uuid}/live
	header X-Content-Type-Options nosniff
	@unpublished {{
		method GET HEAD
		path / /index.html
		not file {{
			root {settings.CADDY_RELEASE_ROOT}/domains/{domain.uuid}
			try_files /live/
		}}
	}}
	handle @unpublished {{
		root * {settings.CADDY_STATIC_ROOT}
		rewrite * /ops/baustelle.html
		header Cache-Control no-store
		header X-Robots-Tag noindex
		file_server
	}}
{functions}	handle {{
		file_server
	}}
{log}}}"""


def render_caddyfile(opts: RenderOptions | None = None) -> str:
    """Erzeugt die vollständige Caddyfile aus den registrierten Domains."""
    opts = opts or RenderOptions()
    blocks = [
        "# Automatisch erzeugt von StaticHub (manage.py sync_caddy). Nicht von Hand ändern.",
        _global(opts),
        _admin_block(opts),
        _api_block(opts),
        _preview_block(opts),
    ]
    if settings.NODES_ENABLED:
        blocks.append(_node_block(opts))
    blocks += [_production_block(d, opts) for d in Domain.objects.order_by("hostname")]
    return "\n\n".join(blocks) + "\n"


def _caddy_cmd(*args: str) -> list[str]:
    if not settings.CADDY_BIN:
        raise CaddyError("STATICHUB_CADDY_BIN ist nicht gesetzt.")
    return [settings.CADDY_BIN, *args]


def _reason(output: str) -> str:
    """Die Fehlermeldung aus der letzten Zeile, sonst das Ende der gesamten Ausgabe."""
    text = output.strip()
    with contextlib.suppress(ValueError, KeyError, TypeError, IndexError):
        text = str(json.loads(text.splitlines()[-1])["msg"])
    return text[-800:]


def _run(cmd: list[str]) -> None:
    env = {**os.environ, "STATICHUB_INTERNAL_TOKEN": settings.INTERNAL_TOKEN or "unset"}
    # validate provisioniert Provider lokal. Nur der Caddy-Server erhält den echten Wert.
    if settings.PREVIEW_TLS_MODE == "dns":
        env["STATICHUB_DNS_TOKEN"] = "0" * 40
        for field in _DNS_FIELDS.get(settings.DNS_PROVIDER, ()):
            env[f"STATICHUB_DNS_{field.upper()}"] = "test"
    try:
        # Mit `tls internal` legt schon `validate` Schlüssel an. Das Home-Verzeichnis ist im
        # Django-Container nicht beschreibbar, und gebraucht werden sie nur im Caddy-Container.
        with tempfile.TemporaryDirectory() as data:
            result = subprocess.run(  # nosec B603  # noqa: S603
                cmd,
                capture_output=True,
                text=True,
                timeout=_TIMEOUT,
                check=False,
                env={**env, "XDG_DATA_HOME": data},
            )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CaddyError(f"Caddy konnte nicht aufgerufen werden: {exc}") from exc
    if result.returncode != 0:
        raise CaddyError(_reason(result.stderr or result.stdout))


def validate(config_text: str) -> None:
    """Prüft die Konfiguration mit `caddy validate`."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "Caddyfile"
        # ACME-DNS liest die JSON-Datei bereits beim Validieren. Das echte Secret
        # existiert nur im Caddy-Container und wird dort beim Reload gelesen.
        if _ACME_DNS_FILE in config_text:
            dummy = Path(tmp) / "acmedns.json"
            dummy.write_text(
                '{"username":"test","password":"test","subdomain":"test","server_url":"https://example.net"}'
            )
            config_text = config_text.replace(_ACME_DNS_FILE, str(dummy))
        path.write_text(config_text)
        _run(_caddy_cmd("validate", "--adapter", "caddyfile", "--config", str(path)))


def write_atomic(config_text: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".new")
    tmp.write_text(config_text)
    tmp.replace(target)


def _pending(target: Path) -> Path:
    return target.with_suffix(".pending")


def is_applied() -> bool:
    """Hat Caddy den aktuellen Stand der Datenbank übernommen?"""
    target = Path(settings.CADDY_CONFIG_PATH)
    return (
        target.exists()
        and not _pending(target).exists()
        and target.read_text() == render_caddyfile()
    )


def sync(*, reload: bool = True) -> bool:
    """Rendert, prüft und aktiviert die Konfiguration.

    Eine ungültige Konfiguration wird nie geschrieben, der laufende Stand bleibt.
    Liefert `True`, wenn sich die Datei geändert hat. Ein fehlgeschlagener Reload bleibt
    vermerkt, damit der nächste Aufruf ihn auch ohne Änderung wiederholt.
    """
    target = Path(settings.CADDY_CONFIG_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Gleichzeitige Änderungen nacheinander, sonst überschreibt ein älterer Stand den neueren.
    with target.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _sync(target, reload=reload)


def _sync(target: Path, *, reload: bool) -> bool:
    text = render_caddyfile()
    pending = _pending(target)
    changed = not target.exists() or target.read_text() != text
    if not changed and not (reload and pending.exists()):
        return False
    if settings.CADDY_BIN:
        validate(text)
    if settings.CADDY_BIN:
        pending.touch()
    write_atomic(text, target)
    if reload and settings.CADDY_BIN:
        address = ["--address", settings.CADDY_ADMIN] if settings.CADDY_ADMIN else []
        _run(_caddy_cmd("reload", "--adapter", "caddyfile", "--config", str(target), *address))
        pending.unlink(missing_ok=True)
    return changed
