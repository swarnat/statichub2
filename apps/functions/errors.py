"""Fehler der Funktionsausführung. Meldungen enthalten nie Secret-Werte."""


class FunctionError(Exception):
    """Basis. `status` und `code` bestimmen die HTTP-Antwort."""

    status = 500
    code = "function_error"


class ConfigError(FunctionError):
    status = 503
    code = "function_misconfigured"


class SecretError(FunctionError):
    status = 503
    code = "secret_unavailable"


class MissingSecretError(SecretError):
    code = "secret_missing"


class DisabledSecretError(SecretError):
    code = "secret_disabled"


class BrokenSecretError(SecretError):
    code = "secret_unreadable"


class InputValidationError(FunctionError):
    status = 422
    code = "invalid_input"

    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__("Die Eingabe ist ungültig.")
        self.errors = errors


class UpstreamError(FunctionError):
    status = 502
    code = "upstream_error"


class BlockedTargetError(FunctionError):
    status = 403
    code = "target_blocked"
