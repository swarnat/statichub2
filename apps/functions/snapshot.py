"""Konfigurationsstand pro Revision und Prüfung der Laufzeitvoraussetzungen."""

from collections.abc import Mapping
from typing import Any

from apps.domains.models import Domain
from apps.nodes.protocol import Form, FormField
from apps.releases.models import Revision

from . import crypto
from .errors import FunctionError
from .models import DeliveryProfile, Environment, FunctionEndpoint, Secret, SMTPProvider
from .registry import get_type

SNAPSHOT_VERSION = 1


def build_snapshot(domain: Domain) -> dict[str, Any]:
    """Aktuelle, aktivierte Funktionskonfiguration der Domain. Enthält keine Secret-Werte."""
    endpoints = [
        {
            "method": e.method,
            "path": e.path,
            "function": e.function,
            "config": e.config,
            "access": e.access,
            "rate_limit_per_minute": e.rate_limit_per_minute,
            "max_body_bytes": e.max_body_bytes,
        }
        for e in FunctionEndpoint.objects.filter(domain=domain, enabled=True).order_by(
            "path", "method"
        )
    ]
    profiles = {
        p.name: {
            "sender": p.sender,
            "recipients": list(p.recipients),
            **({"provider": p.provider_id} if p.provider_id else {}),
        }
        for p in DeliveryProfile.objects.filter(domain=domain, enabled=True).order_by("name")
    }
    if not endpoints and not profiles:
        return {}
    return {"version": SNAPSHOT_VERSION, "endpoints": endpoints, "profiles": profiles}


def find_endpoint(snapshot: Mapping[str, Any], method: str, path: str) -> dict[str, Any] | None:
    for endpoint in snapshot.get("endpoints", []):
        if endpoint["method"] == method and endpoint["path"] == path:
            return dict(endpoint)
    return None


def deferrable_forms(snapshot: Mapping[str, Any]) -> list[Form]:
    """Prüfregeln für Auslieferungsknoten. Betreff, Absender und Empfänger gehören nicht dazu."""
    forms = []
    for endpoint in snapshot.get("endpoints", []):
        function_type = get_type(endpoint["function"])
        if function_type is None or not function_type.deferrable:
            continue
        config = endpoint["config"]
        forms.append(
            Form(
                path=endpoint["path"],
                fields=tuple(
                    FormField(f.name, f.kind, f.required, f.max_length)
                    for f in function_type.input_builder(config)
                ),
                same_origin=endpoint["access"] == FunctionEndpoint.Access.SAME_ORIGIN,
                rate_limit_per_minute=int(endpoint["rate_limit_per_minute"]),
                max_body_bytes=int(endpoint["max_body_bytes"]),
                redirect_to=config.get("redirect_to", ""),
            )
        )
    return forms


def paths(snapshot: Mapping[str, Any]) -> set[str]:
    return {e["path"] for e in snapshot.get("endpoints", [])}


def runtime_problems(
    domain: Domain, snapshot: Mapping[str, Any], environment: str = Environment.PRODUCTION
) -> list[str]:
    """Fehlende Voraussetzungen: unbekannte Funktionstypen, Secrets, Zustellprofile."""
    problems: list[str] = []
    profiles = snapshot.get("profiles", {})
    secrets = {s.name: s for s in Secret.objects.filter(domain=domain, environment=environment)}
    for endpoint in snapshot.get("endpoints", []):
        label = f"{endpoint['method']} {endpoint['path']}"
        function_type = get_type(endpoint["function"])
        if function_type is None:
            problems.append(f"{label}: Funktionstyp {endpoint['function']} ist nicht verfügbar.")
            continue
        for name in sorted(function_type.profile_refs(endpoint["config"])):
            if name not in profiles:
                problems.append(f"{label}: Zustellprofil '{name}' fehlt oder ist deaktiviert.")
            elif not _provider_available(domain, profiles[name].get("provider")):
                problems.append(f"{label}: SMTP-Provider für Profil '{name}' nicht verfügbar.")
        problems.extend(
            problem
            for name in sorted(function_type.secret_refs(endpoint["config"]))
            for problem in _secret_problem(label, secrets.get(name), name, environment)
        )
    return problems


def _provider_available(domain: Domain, provider_id: int | None) -> bool:
    if provider_id is None:
        return True
    try:
        provider = SMTPProvider.objects.get(domain=domain, pk=provider_id, enabled=True)
        crypto.decrypt(provider.ciphertext)
    except (SMTPProvider.DoesNotExist, FunctionError):
        return False
    return True


def _secret_problem(label: str, secret: Secret | None, name: str, environment: str) -> list[str]:
    if secret is None:
        return [f"{label}: Secret '{name}' ({environment}) fehlt."]
    if not secret.enabled:
        return [f"{label}: Secret '{name}' ({environment}) ist deaktiviert."]
    try:
        crypto.decrypt(secret.ciphertext)
    except FunctionError:
        return [f"{label}: Secret '{name}' ({environment}) ist nicht lesbar."]
    return []


def functions_gate(domain: Domain, draft: Revision, baseline: Revision | None) -> list[str]:
    """Sperrt die Freigabe, wenn der Draft Funktionen braucht, die nicht laufen könnten."""
    _ = baseline
    return [
        f"Funktionen nicht lauffähig: {p}" for p in runtime_problems(domain, draft.config_snapshot)
    ]
