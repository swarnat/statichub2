"""Versionierte Registry der Funktionstypen mit festen, stabilen Namen."""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from .errors import InputValidationError

if TYPE_CHECKING:
    from .context import ExecutionContext

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


@dataclass(frozen=True)
class Field:
    """Ein Feld eines Konfigurations- oder Eingabeschemas."""

    name: str
    kind: str = "string"  # string | email | int | list_str | dict_str | json | path | url
    required: bool = False
    max_length: int = 1000
    minimum: int = 0
    maximum: int = 10**9
    help: str = ""


@dataclass(frozen=True)
class Outcome:
    """Ergebnis einer Funktion: HTTP-Status und JSON-Körper."""

    status: int
    body: dict[str, Any]
    redirect_to: str = ""


Handler = Callable[["ExecutionContext", Mapping[str, Any], Mapping[str, str]], Outcome]


@dataclass(frozen=True)
class FunctionType:
    """Kennung mit Version, Schemas, Ausführungsmodus und Preview-Verhalten."""

    id: str
    title: str
    config_fields: tuple[Field, ...]
    execution: str  # "background" oder "sync"
    preview: str  # Beschreibung des Verhaltens in der Vorschau
    methods: tuple[str, ...]
    output: str
    handler: Handler
    input_builder: Callable[[Mapping[str, Any]], tuple[Field, ...]] = field(
        default=lambda _config: ()
    )
    secret_refs: Callable[[Mapping[str, Any]], set[str]] = field(default=lambda _config: set())
    profile_refs: Callable[[Mapping[str, Any]], set[str]] = field(default=lambda _config: set())
    # Auslieferungsknoten dürfen Aufrufe puffern, solange der Master nicht erreichbar ist.
    deferrable: bool = False

    @property
    def name(self) -> str:
        return self.id.rsplit(".v", 1)[0]

    @property
    def version(self) -> int:
        return int(self.id.rsplit(".v", 1)[1])


def _unknown_fields(fields: tuple[Field, ...], data: Mapping[str, Any]) -> dict[str, str]:
    known = {f.name for f in fields}
    return {str(key)[:40]: "Unbekanntes Feld." for key in data if key not in known}


def validate_fields(
    fields: tuple[Field, ...], data: Mapping[str, Any], *, allow_unknown: bool = False
) -> dict[str, Any]:
    """Prüft Daten gegen ein Schema. Unbekannte Felder werden abgelehnt."""
    errors = {} if allow_unknown else _unknown_fields(fields, data)
    cleaned: dict[str, Any] = {}
    for spec in fields:
        if spec.name not in data or data[spec.name] in ("", None, []):
            if spec.required:
                errors[spec.name] = "Pflichtfeld."
            continue
        try:
            cleaned[spec.name] = _clean(spec, data[spec.name])
        except ValueError as exc:
            errors[spec.name] = str(exc)
    if errors:
        raise InputValidationError(errors)
    return cleaned


def _clean_text(spec: Field, value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("Muss Text sein.")
    text = value.strip()
    if len(text) > spec.max_length:
        raise ValueError(f"Höchstens {spec.max_length} Zeichen.")
    if spec.kind == "email":
        _check_email(text)
    if spec.kind == "path" and (not text.startswith("/") or text.startswith("//")):
        raise ValueError("Muss ein Pfad auf dieser Domain sein (beginnt mit /).")
    if spec.kind == "url" and not text.startswith(("http://", "https://")):
        raise ValueError("Muss mit http:// oder https:// beginnen.")
    return text


def _clean_int(spec: Field, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("Muss eine ganze Zahl sein.")
    if not spec.minimum <= value <= spec.maximum:
        raise ValueError(f"Zulässig sind {spec.minimum} bis {spec.maximum}.")
    return value


def _clean_list(_spec: Field, value: Any) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError("Muss eine Liste von Texten sein.")
    if len(value) > _MAX_LIST:
        raise ValueError(f"Höchstens {_MAX_LIST} Einträge.")
    return [v.strip() for v in value]


def _clean_json(_spec: Field, value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("Muss ein JSON-Objekt sein.")
    return value


def _clean_dict(_spec: Field, value: Any) -> dict[str, str]:
    if not isinstance(value, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in value.items()
    ):
        raise ValueError("Muss ein Objekt aus Texten sein.")
    return dict(value)


_MAX_LIST = 50
_CLEANERS: dict[str, Callable[[Field, Any], Any]] = {
    "string": _clean_text,
    "email": _clean_text,
    "path": _clean_text,
    "url": _clean_text,
    "int": _clean_int,
    "list_str": _clean_list,
    "json": _clean_json,
    "dict_str": _clean_dict,
}


def _clean(spec: Field, value: Any) -> Any:
    cleaner = _CLEANERS.get(spec.kind)
    if cleaner is None:
        raise ValueError("Unbekannter Feldtyp.")
    return cleaner(spec, value)


def _check_email(text: str) -> None:
    # Auch ein Tabulator oder Seitenvorschub in Anführungszeichen ergäbe einen ungültigen Header.
    if not text.isprintable():
        raise ValueError("Ungültige E-Mail-Adresse.")
    try:
        validate_email(text)
    except ValidationError as exc:
        raise ValueError("Ungültige E-Mail-Adresse.") from exc


def valid_name(name: str) -> bool:
    return bool(_NAME.match(name))


_REGISTRY: dict[str, FunctionType] = {}


def register(function_type: FunctionType) -> FunctionType:
    if function_type.id in _REGISTRY:
        raise ValueError(f"Funktionstyp {function_type.id} ist bereits registriert.")
    _REGISTRY[function_type.id] = function_type
    return function_type


def get_type(type_id: str) -> FunctionType | None:
    _load()
    return _REGISTRY.get(type_id)


def all_types() -> list[FunctionType]:
    _load()
    return sorted(_REGISTRY.values(), key=lambda t: t.id)


def _load() -> None:
    from .types import http_read, send_mail  # noqa: F401, PLC0415
