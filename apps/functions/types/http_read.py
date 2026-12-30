"""`http_read.v1`: liest ein freigegebenes Ziel und liefert nur vereinbarte Felder."""

import json
from collections.abc import Mapping
from typing import Any

from apps.functions.context import ExecutionContext
from apps.functions.errors import ConfigError, UpstreamError
from apps.functions.models import Environment
from apps.functions.registry import Field, FunctionType, Outcome, register
from apps.functions.ssrf import fetch

TYPE_ID = "http_read.v1"


def _secrets(config: Mapping[str, Any]) -> set[str]:
    return {config["token_secret"]} if config.get("token_secret") else set()


def _pick(payload: Any, fields: list[str]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise UpstreamError("Die Antwort des Ziels ist kein JSON-Objekt.")
    return {name: payload[name] for name in fields if name in payload}


def handle(ctx: ExecutionContext, config: Mapping[str, Any], data: Mapping[str, str]) -> Outcome:
    _ = data
    if ctx.environment == Environment.PREVIEW:
        return _preview(config)
    headers: dict[str, str] = {}
    if config.get("token_secret"):
        headers["Authorization"] = f"Bearer {ctx.secret(config['token_secret'])}"
    return _read(config, config["url"], headers)


def _read(config: Mapping[str, Any], url: str, headers: dict[str, str]) -> Outcome:
    result = fetch(
        url,
        params=config.get("params") or None,
        headers=headers,
        timeout=config.get("timeout_seconds", 5),
        max_bytes=config.get("max_bytes", 100_000),
    )
    if result.status != 200:  # noqa: PLR2004
        raise UpstreamError(f"Das Ziel antwortete mit Status {result.status}.")
    try:
        payload = json.loads(result.body)
    except ValueError as exc:
        raise UpstreamError("Die Antwort des Ziels ist kein gültiges JSON.") from exc
    return Outcome(200, _pick(payload, config["fields"]))


def _preview(config: Mapping[str, Any]) -> Outcome:
    """Vorschau: feste Antwort, sonst freigegebener Testdienst ohne Zugangsdaten."""
    if config.get("preview_response") is not None:
        return Outcome(200, _pick(config["preview_response"], config["fields"]))
    if config.get("preview_url"):
        return _read(config, config["preview_url"], {})
    raise ConfigError(
        "Für die Vorschau ist weder eine feste Antwort noch ein Testdienst konfiguriert."
    )


register(
    FunctionType(
        id=TYPE_ID,
        title="Daten von einem Ziel lesen",
        config_fields=(
            Field("url", "url", required=True, max_length=500, help="Freigegebenes Ziel"),
            Field("params", "dict_str", help="Feste Abfrageparameter"),
            Field("fields", "list_str", required=True, help="Zurückgegebene Felder"),
            Field(
                "token_secret", "string", max_length=40, help="Name des Secrets für Bearer-Token"
            ),
            Field(
                "timeout_seconds",
                "int",
                minimum=1,
                maximum=10,
                help="Zeitlimit in Sekunden (Standard 5)",
            ),
            Field(
                "max_bytes",
                "int",
                minimum=1,
                maximum=1_000_000,
                help="Maximale Antwortgröße in Byte (Standard 100000)",
            ),
            Field("preview_response", "json", help="Feste Antwort in der Vorschau"),
            Field("preview_url", "url", max_length=500, help="Testdienst für die Vorschau"),
        ),
        execution="sync",
        preview="Feste Antwort oder freigegebener Testdienst, nie das Produktionsziel mit Token.",
        methods=("GET",),
        output="Nur die vereinbarten Felder der Zielantwort",
        handler=handle,
        secret_refs=_secrets,
    )
)
