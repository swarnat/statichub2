"""Rendert Revisionen reproduzierbar mit Playwright.

Die Revisionen werden von einem eigenen kleinen Review-Server auf dem Loopback
ausgeliefert (`<revisions-uuid>.localhost`). Der Browser erreicht weder Caddy noch
Django, erzeugt also keine Besucherstatistik und sieht keine Admin-Sitzung, keine
Secrets und keine internen Dienste. Externe Hosts sind gesperrt, außer sie stehen
in `STATICHUB_REVIEW_ALLOWED_HOSTS`.
"""

import contextlib
import threading
import time
import uuid
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import TracebackType
from typing import Any, Protocol
from urllib.parse import unquote, urlsplit

from django.conf import settings
from django.utils.http import url_has_allowed_host_and_scheme

from apps.releases.serve import content_type, resolve_revision_path

DEVICES: dict[str, dict[str, Any]] = {
    "desktop": {"viewport": {"width": 1280, "height": 800}, "is_mobile": False, "has_touch": False},
    "mobile": {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True},
}
_CONTEXT_OPTIONS: dict[str, Any] = {
    "locale": "de-DE",
    "timezone_id": "Europe/Berlin",
    "color_scheme": "light",
    "reduced_motion": "reduce",
    "device_scale_factor": 1,
    "service_workers": "block",
    "java_script_enabled": True,
}
_STABILIZE_CSS = (
    "*,*::before,*::after{animation:none!important;transition:none!important;"
    "caret-color:transparent!important;scroll-behavior:auto!important}"
)
# Scrollt einen Schritt und wartet zwei Frames, damit Seitenskripte sichtbare Bereiche erkennen.
_SCROLL = """y => new Promise(done => {
  window.scrollTo(0, y);
  requestAnimationFrame(() => requestAnimationFrame(() => done()));
})"""
# Nennt Bilder ohne Ergebnis. Lazy-Bilder lädt der Browser sonst erst in Sichtweite.
_OPEN_IMAGES = """() => {
  for (const image of document.images) if (image.loading === "lazy") image.loading = "eager";
  return [...document.images].filter(image => !image.complete)
    .map(image => image.currentSrc || image.src);
}"""
_DECODE = """() => Promise.all([...document.images].filter(image => image.complete)
  .map(image => image.decode().catch(() => undefined))).then(() => undefined)"""
_IDLE_SECONDS = 3
_LAUNCH_ARGS = [
    "--disable-gpu",
    "--font-render-hinting=none",
    "--force-color-profile=srgb",
    "--hide-scrollbars",
    "--disable-lcd-text",
]


@dataclass
class RenderResult:
    png: bytes | None = None
    status: int | None = None
    error: str = ""
    issues: list[str] = field(default_factory=list)


def _wait_for_images(page: Any, pending: set[Any], timeout_ms: int) -> None:
    """Wartet auf alle Bilder. Fehlende Bilder würden als Änderung der Seite erscheinen."""
    start = time.monotonic()
    while True:
        waiting = page.evaluate(_OPEN_IMAGES)
        elapsed = time.monotonic() - start
        # Hintergrundbilder und Schriften: Seiten mit Dauerabrufen halten die Aufnahme nicht auf.
        if not waiting and (not pending or elapsed > _IDLE_SECONDS):
            break
        if elapsed * 1000 > timeout_ms:
            path = urlsplit(waiting[0]).path[:120] if waiting else ""
            raise TimeoutError(f"{len(waiting)} Bild(er) nicht rechtzeitig geladen, z. B. {path}")
        page.wait_for_timeout(50)
    page.evaluate(_DECODE)


class Renderer(Protocol):
    """Schnittstelle zum Rendern. Tests ersetzen sie durch eine Attrappe."""

    def render(self, revision_key: str, url: str, device: str) -> RenderResult: ...

    def close(self) -> None: ...


class _Handler(BaseHTTPRequestHandler):
    roots: dict[str, Path]

    def log_message(self, *_args: Any) -> None:
        return

    def do_GET(self) -> None:
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        root = self.roots.get(host.removesuffix(".localhost"))
        if root is None:
            self.send_error(404)
            return
        path = unquote(urlsplit(self.path).path)
        resolved = resolve_revision_path(root, path)
        if resolved is None:
            self.send_error(404)
        elif isinstance(resolved, str):
            if not url_has_allowed_host_and_scheme(resolved, allowed_hosts=None):
                self.send_error(404)  # nur relative Ziele auf demselben Host sind erlaubt
                return
            self.send_response(301)
            self.send_header("Location", resolved)
            self.end_headers()
        else:
            data = resolved.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type(resolved.name))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)


class ReviewServer:
    """Interner Review-Host. Bindet Revisionen per ID an ihren Webroot."""

    def __init__(self, roots: dict[str, Path]) -> None:
        handler = type("Handler", (_Handler,), {"roots": roots})
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@dataclass
class PlaywrightRenderer:
    """Echter Browser. Ein Browser pro Job, ein frischer Kontext pro Aufnahme."""

    roots: dict[str, Path]
    sandbox: bool = False
    blocked_hosts: set[str] = field(default_factory=set)
    _server: ReviewServer | None = None
    _pw: Any = None
    _browser: Any = None

    def __enter__(self) -> "PlaywrightRenderer":
        from playwright.sync_api import sync_playwright  # noqa: PLC0415

        self._server = ReviewServer(self.roots)
        self._server.start()
        allowed = [h.lower() for h in settings.REVIEW_ALLOWED_EXTERNAL_HOSTS]
        exclude = ", ".join(["*.localhost", *allowed])
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(
            chromium_sandbox=self.sandbox,
            args=[*_LAUNCH_ARGS, f"--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE {exclude}"],
        )
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        if self._browser is not None:
            self._browser.close()
            self._browser = None
        if self._pw is not None:
            self._pw.stop()
            self._pw = None
        if self._server is not None:
            self._server.stop()
            self._server = None

    def _allow(self, route: Any) -> None:
        host = (urlsplit(route.request.url).hostname or "").lower()
        allowed = {h.lower() for h in settings.REVIEW_ALLOWED_EXTERNAL_HOSTS}
        if host.endswith(".localhost") or host in allowed or route.request.url.startswith("data:"):
            route.continue_()
        else:
            self.blocked_hosts.add(host)
            route.abort("blockedbyclient")

    def render(self, revision_key: str, url: str, device: str) -> RenderResult:
        if self._server is None:
            raise RuntimeError("Der Renderer wurde nicht gestartet.")
        context = self._browser.new_context(**_CONTEXT_OPTIONS, **DEVICES[device])
        timeout = settings.REVIEW_PAGE_TIMEOUT_MS
        try:
            page = context.new_page()
            issues: set[str] = set()

            def resource(response: Any) -> None:
                parts = urlsplit(response.url)
                if (
                    response.status >= HTTPStatus.BAD_REQUEST
                    and parts.hostname == f"{revision_key}.localhost"
                ):
                    issues.add(f"HTTP {response.status} {parts.path[:120]}")

            page.on("pageerror", lambda error: issues.add(f"JavaScript: {str(error)[:120]}"))
            page.on("response", resource)
            pending: set[Any] = set()

            def requested(request: Any) -> None:
                if request.resource_type in {"image", "font"}:
                    pending.add(request)

            page.on("request", requested)
            page.on("requestfinished", pending.discard)
            page.on("requestfailed", pending.discard)
            page.route("**/*", self._allow)
            page.set_default_timeout(timeout)
            response = page.goto(
                f"http://{revision_key}.localhost:{self._server.port}{url}", wait_until="load"
            )
            status = response.status if response else None
            if status is None or status >= 400:  # noqa: PLR2004
                return RenderResult(status=status, error=f"HTTP-Status {status}")
            # Best effort: Seiten mit Dauerverbindungen werden trotzdem erfasst.
            with contextlib.suppress(Exception):
                page.wait_for_load_state("networkidle", timeout=3000)
            page.add_style_tag(content=_STABILIZE_CSS)
            page.evaluate("document.fonts && document.fonts.ready")
            height = page.evaluate("document.documentElement.scrollHeight")
            for y in range(0, min(int(height), settings.REVIEW_MAX_SHOT_HEIGHT), 600):
                page.evaluate(_SCROLL, y)
            _wait_for_images(page, pending, timeout)
            page.evaluate(_SCROLL, 0)
            page.wait_for_timeout(150)
            # Nachgeladene Bilder ohne feste Maße verändern die Seitenhöhe.
            height = page.evaluate("document.documentElement.scrollHeight")
            options: dict[str, Any] = {"full_page": True, "animations": "disabled", "caret": "hide"}
            if height > settings.REVIEW_MAX_SHOT_HEIGHT:
                width = DEVICES[device]["viewport"]["width"]
                options = {
                    **options,
                    "full_page": False,
                    "clip": {
                        "x": 0,
                        "y": 0,
                        "width": width,
                        "height": settings.REVIEW_MAX_SHOT_HEIGHT,
                    },
                }
            return RenderResult(
                png=page.screenshot(**options), status=status, issues=sorted(issues)[:8]
            )
        except Exception as exc:
            return RenderResult(error=f"{type(exc).__name__}: {str(exc)[:300]}")
        finally:
            context.close()


def new_revision_key() -> str:
    return uuid.uuid4().hex
