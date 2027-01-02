"""Caddy-Konfiguration eines Knotens. Reine Textausgabe ohne Datenbank."""

from dataclasses import dataclass
from pathlib import Path

from apps.ops.logformat import access_log
from apps.ops.protection import STRIP_CREDENTIALS, basic_auth
from apps.ops.proxy import BODY_LIMIT, admin_api

from .accesslog import CURRENT
from .protocol import CLIENT_HEADER, NODE_HEADER, REVISION_HEADER, Site

HEALTH_PATH = "/.well-known/statichub-node"
_OFFLINE = '{"error":"unavailable","message":"Der Dienst ist vorübergehend nicht erreichbar."}'


@dataclass(frozen=True)
class Layout:
    """Pfade und Adressen aus Sicht des Caddy-Containers auf dem Knoten."""

    release_root: Path
    static_root: Path
    master: str
    port: int
    acme_port: int
    admin: str
    # Formulardienst des Knotens. Leer: POST geht wie GET direkt an den Master.
    forms: str = ""
    # Verzeichnis des Access-Logs. Leer: Zugriffe werden nicht aufgezeichnet.
    logs: str = ""


def _acme(layout: Layout) -> str:
    return f"""	handle /.well-known/acme-challenge/* {{
		reverse_proxy {layout.master}:{layout.acme_port}
	}}
"""


def _global(layout: Layout) -> str:
    # Knoten bestellen nie selbst Zertifikate, sie übernehmen die des Masters. Die ACME-Prüfung
    # gilt für jeden Host, denn sie kann vor dem Abgleich einer neuen Domain eintreffen.
    return f"""{{
	auto_https off
{admin_api(layout.admin)}
}}

http:// {{
{_acme(layout)}	handle {HEALTH_PATH} {{
		respond "ok" 200
	}}
	handle {{
		respond 404
	}}
}}"""


def _content(site: Site, layout: Layout, *, ready: bool) -> str:
    if site.revision and not ready:
        return """	handle {
		header Cache-Control no-store
		header Retry-After 30
		respond "Diese Website wird gerade bereitgestellt." 503
	}
"""
    if not site.revision:
        return f"""	@start {{
		method GET HEAD
		path / /index.html
	}}
	handle @start {{
		root * {layout.static_root}
		rewrite * /baustelle.html
		header Cache-Control no-store
		header X-Robots-Tag noindex
		file_server
	}}
	handle {{
		respond 404
	}}
"""
    return f"""	handle {{
		root * {layout.release_root}/domains/{site.uuid}/live
		file_server
	}}
"""


def _http(site: Site, layout: Layout) -> str:
    # Port 80 dient nur der ACME-Prüfung und der Weiterleitung.
    address = f"http://{site.hostname}"  # NOSONAR
    return f"""{address} {{
{_acme(layout)}	handle {{
		redir https://{{host}}{{uri}} 308
	}}
}}"""


def _forms(site: Site, layout: Layout) -> str:
    """Caddy sammelt den Aufruf zuerst, damit langsame Besucher den Dienst nicht belegen.

    Startet der Dienst gerade neu, wartet Caddy bis zu zehn Sekunden auf ihn.
    """
    if not layout.forms:
        return ""
    return f"""	@forms {{
		method POST
		path /api/*
	}}
	handle @forms {{
		rewrite * /{site.uuid}{{uri}}
		reverse_proxy {layout.forms} {{
			request_buffers {BODY_LIMIT}
			lb_try_duration 10s
			header_up {CLIENT_HEADER} {{remote_host}}{_strip(site)}
		}}
	}}
"""


# Der Agent liest das Log unter anderer Kennung und braucht es unkomprimiert.
_LOG_OPTIONS = (
    "mode 0644",
    "roll_size 50MiB",
    "roll_interval 24h",
    "roll_uncompressed",
    "roll_keep 14",
    "roll_keep_for 14d",
)


def _log(site: Site, layout: Layout) -> str:
    if not (layout.logs and site.statistics):
        return ""
    return access_log(f"{layout.logs}/{CURRENT}", _LOG_OPTIONS)


def _strip(site: Site) -> str:
    return STRIP_CREDENTIALS if site.password_hash else ""


def _access(site: Site) -> str:
    if not site.password_hash:
        return ""
    return basic_auth(site.hostname, site.username, site.password_hash)


def _https(site: Site, layout: Layout, pem: Path, *, ready: bool) -> str:
    revision = f"{layout.release_root}/domains/{site.uuid}/revision"
    return f"""https://{site.hostname} {{
	tls {pem} {pem}
{_access(site)}	encode zstd gzip
	header X-Content-Type-Options nosniff
{_forms(site, layout)}	handle /api/* {{
		rewrite * /node/functions/{site.uuid}{{uri}}
		reverse_proxy {layout.master}:{layout.port} {{
			header_up {NODE_HEADER} {{$STATICHUB_NODE_TOKEN}}
			header_up {CLIENT_HEADER} {{remote_host}}
			header_up {REVISION_HEADER} {{file.{revision}}}{_strip(site)}
		}}
	}}
{_content(site, layout, ready=ready)}	handle_errors 502 503 504 {{
		header Content-Type application/json
		header Cache-Control no-store
		header Retry-After 60
		respond `{_OFFLINE}` 503
	}}
{_log(site, layout)}}}"""


def render(
    sites: list[Site], layout: Layout, certificates: dict[str, Path], ready: set[str]
) -> str:
    """`certificates` ordnet Hostnamen PEM-Dateien zu, `ready` enthält geladene Websites."""
    blocks = [
        "# Automatisch erzeugt vom StaticHub-Knoten. Nicht von Hand ändern.",
        _global(layout),
    ]
    for site in sites:
        blocks.append(_http(site, layout))
        pem = certificates.get(site.hostname)
        if pem:
            blocks.append(_https(site, layout, pem, ready=site.uuid in ready))
    return "\n\n".join(blocks) + "\n"
