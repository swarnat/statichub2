"""Deploy-API für die CI."""

import logging

from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.domains.models import DeployToken

from .errors import ReleaseError
from .services import UploadMeta, accept_upload

logger = logging.getLogger(__name__)
_BEARER = "bearer "


def _error(status: int, code: str, message: str) -> JsonResponse:
    return JsonResponse({"error": code, "message": message}, status=status)


def _token_from(request: HttpRequest) -> DeployToken | None:
    header = request.headers.get("Authorization", "")
    if not header.lower().startswith(_BEARER):
        return None
    return DeployToken.authenticate(header[len(_BEARER) :].strip())


# Token-API ohne Cookies: Der Deploy-Token im Header ist der Schutz.
@csrf_exempt  # NOSONAR
@require_POST
def create_deployment(request: HttpRequest) -> JsonResponse:
    """Nimmt ein Archiv im Request-Body an. Die Domain ergibt sich aus dem Token."""
    token = _token_from(request)
    if token is None:
        return _error(401, "unauthorized", "Token fehlt oder ist ungültig.")
    length_header = request.headers.get("Content-Length", "")
    content_length = int(length_header) if length_header.isdigit() else None
    meta = UploadMeta(
        git_commit=request.headers.get("X-StaticHub-Commit", "")[:64],
        pipeline_ref=request.headers.get("X-StaticHub-Pipeline", "")[:255],
        idempotency_key=(request.headers.get("Idempotency-Key") or None),
        expected_sha256=request.headers.get("X-StaticHub-SHA256") or None,
    )
    if meta.idempotency_key and len(meta.idempotency_key) > 128:  # noqa: PLR2004
        return _error(400, "invalid_idempotency_key", "Die Idempotenzkennung ist zu lang.")
    try:
        result = accept_upload(token, request, meta, content_length)  # type: ignore[arg-type]
    except ReleaseError as exc:
        return _error(exc.status, exc.code, str(exc))
    revision = result.revision
    return JsonResponse(
        {
            "revision": revision.number,
            "revision_id": revision.pk,
            "artifact_hash": revision.artifact_hash,
            "files": revision.file_count,
            "state": "live" if result.live else "draft_or_superseded",
            "created": result.created,
        },
        status=201 if result.created else 200,
    )
