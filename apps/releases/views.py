"""Deploy-API für die CI."""

import logging
import uuid
from typing import IO, cast

from django.conf import settings
from django.http import HttpRequest, JsonResponse
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from apps.domains.models import DeployToken
from config.errorlog import log_failure

from .errors import ReleaseError
from .jobs import enqueue
from .models import DeploymentJob
from .services import UploadMeta, accept_upload, result_data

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
        stream = cast(IO[bytes], request)
        if settings.ASYNC_DEPLOYMENTS:
            job = enqueue(token, stream, meta, content_length)
            url = reverse("deployment-status", args=[job.uuid])
            return JsonResponse(
                {"job_id": job.uuid, "status_url": url, "status": job.state},
                status=202,
                headers={"Location": url},
            )
        result = accept_upload(token, stream, meta, content_length)
    except ReleaseError as exc:
        log_failure(logger, exc, "Upload für %s abgelehnt", token.domain, level=logging.WARNING)
        return _error(exc.status, exc.code, str(exc))
    return JsonResponse(result_data(result), status=201 if result.created else 200)


@require_GET
def deployment_status(request: HttpRequest, job_id: uuid.UUID) -> JsonResponse:
    token = _token_from(request)
    if token is None:
        return _error(401, "unauthorized", "Token fehlt oder ist ungültig.")
    job = DeploymentJob.objects.filter(uuid=job_id, token__domain=token.domain).first()
    if not job:
        return _error(404, "not_found", "Unbekannter Auftrag.")
    return JsonResponse({"status": job.state, **job.result}, headers={"Cache-Control": "no-store"})
