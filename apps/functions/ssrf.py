"""Abruf externer Ziele mit SSRF-Schutz (für `http_read.v1`).

Schutz in mehreren Schichten: nur freigegebene Hostnamen, nur http/https auf
Standardports, DNS-Auflösung wird geprüft und die Verbindung auf die geprüfte
Adresse festgelegt (kein erneutes Auflösen), jede Weiterleitung wird erneut
geprüft, und Zeit sowie Antwortgröße sind begrenzt.
"""

import http.client
import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlencode, urljoin, urlsplit

from django.conf import settings

from .errors import BlockedTargetError, UpstreamError
from .tls import strict_context

_ALLOWED_PORTS = {None, 80, 443}


@dataclass(frozen=True)
class FetchResult:
    status: int
    body: bytes
    cookies: tuple[str, ...] = ()


def _is_public(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_global and not address.is_multicast


def resolve_public(host: str, *, public_only: bool = False) -> str:
    """Löst einen Host auf und liefert eine geprüfte Adresse (alle müssen öffentlich sein)."""
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UpstreamError("Der Zielhost ist nicht auflösbar.") from exc
    addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
    if not addresses:
        raise UpstreamError("Der Zielhost ist nicht auflösbar.")
    if (public_only or not settings.FUNCTIONS_HTTP_ALLOW_PRIVATE) and not all(
        _is_public(a) for a in addresses
    ):
        raise BlockedTargetError("Das Ziel löst auf eine nicht öffentliche Adresse auf.")
    return str(addresses[0])


def check_target(url: str) -> tuple[str, str, int | None, str]:
    """Prüft eine URL. Liefert (Schema, Host, Port, Pfad mit Query)."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in {"http", "https"} or not host:
        raise BlockedTargetError("Nur http- und https-Ziele sind erlaubt.")
    if parts.username or parts.password:
        raise BlockedTargetError("Zugangsdaten in der URL sind nicht erlaubt.")
    allowed = {h.lower() for h in settings.FUNCTIONS_HTTP_ALLOWED_HOSTS}
    if host not in allowed:
        raise BlockedTargetError(f"Der Host '{host}' ist nicht freigegeben.")
    if parts.port not in _ALLOWED_PORTS and not settings.FUNCTIONS_HTTP_ALLOW_PRIVATE:
        raise BlockedTargetError("Nur die Standardports sind erlaubt.")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return parts.scheme, host, parts.port, path


class _Pinned(http.client.HTTPConnection):
    """Verbindet zur geprüften IP-Adresse, spricht aber unter dem Hostnamen."""

    def __init__(self, host: str, ip: str, port: int | None, timeout: float) -> None:
        super().__init__(ip, port, timeout=timeout)
        self._display_host = host


class _PinnedTLS(http.client.HTTPSConnection):
    def __init__(self, host: str, ip: str, port: int | None, timeout: float) -> None:
        super().__init__(ip, port, timeout=timeout, context=strict_context())
        self._display_host = host

    def connect(self) -> None:
        http.client.HTTPConnection.connect(self)
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self._display_host)  # type: ignore[attr-defined]


_REDIRECT_STATUS = {301, 302, 303, 307, 308}


def _connection(
    scheme: str, host: str, ip: str, port: int | None, timeout: float
) -> http.client.HTTPConnection:
    if scheme == "https":
        return _PinnedTLS(host, ip, port, timeout)
    return _Pinned(host, ip, port, timeout)


@dataclass(frozen=True)
class _Call:
    headers: dict[str, str] | None
    timeout: float
    max_bytes: int
    # Mit Inhalt als POST, sonst GET.
    payload: bytes | None = None


def _send(url: str, call: _Call) -> tuple[FetchResult, str | None]:
    """Ein Aufruf gegen die geprüfte IP. Liefert Antwort und Weiterleitungsziel."""
    scheme, host, port, path = check_target(url)
    conn = _connection(scheme, host, resolve_public(host), port, call.timeout)
    try:
        request_headers = {
            "Host": host if port is None else f"{host}:{port}",
            **(call.headers or {}),
        }
        request_headers.setdefault("User-Agent", "StaticHub-http_read/1")
        request_headers.setdefault("Accept", "application/json")
        method = "GET" if call.payload is None else "POST"
        conn.request(method, path, body=call.payload, headers=request_headers)
        response = conn.getresponse()
        cookies = tuple(response.headers.get_all("Set-Cookie", []))
        if response.status in _REDIRECT_STATUS:
            location = response.getheader("Location")
            if not location:
                raise UpstreamError("Weiterleitung ohne Ziel.")
            return FetchResult(response.status, b"", cookies), location
        body = response.read(call.max_bytes + 1)
    except (OSError, http.client.HTTPException) as exc:
        raise UpstreamError(f"Das Ziel ist nicht erreichbar ({type(exc).__name__}).") from exc
    finally:
        conn.close()
    if len(body) > call.max_bytes:
        raise UpstreamError("Die Antwort des Ziels ist zu groß.")
    return FetchResult(response.status, body, cookies), None


def _request_once(
    url: str, headers: dict[str, str] | None, timeout: float, max_bytes: int
) -> tuple[str, int, bytes, str | None]:
    """GET. Liefert (Host, Status, Body, Weiterleitungsziel)."""
    result, location = _send(url, _Call(headers, timeout, max_bytes))
    return (urlsplit(url).hostname or "").lower(), result.status, result.body, location


def fetch_same_origin(
    url: str,
    *,
    headers: dict[str, str],
    payload: bytes | None = None,
    timeout: float,
    max_bytes: int,
) -> FetchResult:
    """Aufruf mit Zugangsdaten, die den Host nie verlassen. Mit `payload` als POST.

    Weiterleitungen führen nur innerhalb desselben HTTPS-Hosts weiter, ein POST nie.
    """
    origin = urlsplit(url)[:2]
    if origin[0] != "https":
        raise BlockedTargetError("Zugangsdaten gehen nur über HTTPS.")
    call = _Call(headers, timeout, max_bytes, payload)
    for _hop in range(settings.FUNCTIONS_HTTP_MAX_REDIRECTS + 1):
        result, location = _send(url, call)
        if location is None:
            return result
        try:
            url = urljoin(url, location)
            same = urlsplit(url)[:2] == origin
        except ValueError:
            same = False
        if not same or payload is not None:
            raise BlockedTargetError("Weiterleitung auf ein nicht erlaubtes Ziel.")
    raise UpstreamError("Zu viele Weiterleitungen.")


def fetch(
    url: str,
    *,
    params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 5,
    max_bytes: int = 100_000,
) -> FetchResult:
    """GET mit allen Schutzmaßnahmen. Wirft `BlockedTargetError` oder `UpstreamError`."""
    if params:
        url += ("&" if "?" in url else "?") + urlencode(params)
    for _hop in range(settings.FUNCTIONS_HTTP_MAX_REDIRECTS + 1):
        host, status, body, location = _request_once(url, headers, timeout, max_bytes)
        if location is None:
            return FetchResult(status, body)
        try:
            target = urljoin(url, location)
            if urlsplit(url).scheme == "https" and urlsplit(target).scheme != "https":
                raise BlockedTargetError("Weiterleitung von HTTPS auf ein unsicheres Ziel.")
        except ValueError:
            raise BlockedTargetError("Ungültiges Weiterleitungsziel.") from None
        url = target
        headers = _strip_auth(headers, host, url)
    raise UpstreamError("Zu viele Weiterleitungen.")


def fetch_public(url: str, *, timeout: float, max_bytes: int) -> FetchResult:
    """HTTPS-GET ohne Host-Freigabe, Zugangsdaten und Weiterleitungen, nur an öffentliche Adressen.

    Für Adressen, die ausschließlich Plattform-Admins eintragen.
    """
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or parts.username or parts.port not in {None, 443}:
        raise BlockedTargetError("Nur öffentliche HTTPS-Adressen sind erlaubt.")
    conn = _connection("https", host, resolve_public(host, public_only=True), None, timeout)
    try:
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        conn.request("GET", path, headers={"Host": host, "User-Agent": "StaticHub"})
        response = conn.getresponse()
        body = response.read(max_bytes + 1)
    except (OSError, http.client.HTTPException) as exc:
        raise UpstreamError(f"Das Ziel ist nicht erreichbar ({type(exc).__name__}).") from exc
    finally:
        conn.close()
    if len(body) > max_bytes:
        raise UpstreamError("Die Antwort des Ziels ist zu groß.")
    return FetchResult(response.status, body)


def _strip_auth(
    headers: dict[str, str] | None, old_host: str, new_url: str
) -> dict[str, str] | None:
    """Zugangsdaten gehen nie an einen anderen Host weiter."""
    if not headers or (urlsplit(new_url).hostname or "").lower() == old_host:
        return headers
    return {k: v for k, v in headers.items() if k.lower() not in {"authorization", "cookie"}}
