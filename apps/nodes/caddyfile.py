"""Caddy-Konfiguration eines Knotens. Reine Textausgabe ohne Datenbank."""

from dataclasses import dataclass
from pathlib import Path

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
	admin 0.0.0.0:2019 {{
		origins {layout.admin} localhost:2019
	}}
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
			request_buffers 2MiB
			lb_try_duration 10s
			header_up {CLIENT_HEADER} {{remote_host}}
		}}
	}}
"""


def _https(site: Site, layout: Layout, pem: Path, *, ready: bool) -> str:
    return f"""https://{site.hostname} {{
	tls {pem} {pem}
	encode zstd gzip
	header X-Content-Type-Options nosniff
{_forms(site, layout)}	handle /api/* {{
		rewrite * /node/functions/{site.uuid}{{uri}}
		reverse_proxy {layout.master}:{layout.port} {{
			header_up {NODE_HEADER} {{$STATICHUB_NODE_TOKEN}}
			header_up {CLIENT_HEADER} {{remote_host}}
			header_up {REVISION_HEADER} {{file.{layout.release_root}/domains/{site.uuid}/revision}}
		}}
	}}
{_content(site, layout, ready=ready)}	handle_errors 502 503 504 {{
		header Content-Type application/json
		header Cache-Control no-store
		header Retry-After 60
		respond `{_OFFLINE}` 503
	}}
}}"""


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
