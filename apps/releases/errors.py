"""Fehler der Upload- und Release-Verarbeitung mit HTTP-Status und Code."""


class ReleaseError(Exception):
    """Basisklasse. `code` ist maschinenlesbar, die Meldung verständlich."""

    status = 400
    code = "release_error"


class InvalidArchiveError(ReleaseError):
    status = 400
    code = "invalid_archive"


class UploadTooLargeError(ReleaseError):
    status = 413
    code = "upload_too_large"


class ChecksumMismatchError(ReleaseError):
    status = 400
    code = "checksum_mismatch"


class IdempotencyConflictError(ReleaseError):
    status = 409
    code = "idempotency_conflict"


class InsufficientStorageError(ReleaseError):
    status = 507
    code = "insufficient_storage"


class RollbackError(ReleaseError):
    status = 409
    code = "rollback_not_possible"


class StaleReviewError(ReleaseError):
    status = 409
    code = "stale_review"


class NoDraftError(ReleaseError):
    status = 409
    code = "no_draft"


class MissingPrerequisitesError(RollbackError):
    """Die Revision braucht Funktionen, Secrets oder Profile, die heute fehlen."""

    code = "rollback_prerequisites_missing"

    def __init__(self, problems: list[str]) -> None:
        super().__init__(
            "Der Rollback ist möglich, aber es fehlen Voraussetzungen: " + "; ".join(problems)
        )
        self.problems = problems
