"""Open an evidence document or preview its text once the learner/run/evidence relationship is proved.

Moved from login/admin_evidence.py unchanged.
"""
import mimetypes
from datetime import timedelta
from pathlib import PurePosixPath

from django.conf import settings
from django.db import DatabaseError
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET
from learner_api import evidence_storage
from login.evidence_classification.api.responses import _error
from login.evidence_classification.domain.classification_rules import (
    EVIDENCE_CONTAINER,
    MAX_TEXT_PREVIEW_BYTES,
    _document_name,
)
from login.evidence_classification.infrastructure.evidence_reads import _authorised_document
from login.models import ROLE_ADMIN
from login.permissions import require_role


def _document_details(request, learner_id, evidence_id):
    part = str(request.GET.get("part") or "file").strip().lower()
    if part not in {"file", "report"}:
        return None, None, _error("part must be 'file' or 'report'.", 400)
    try:
        row = _authorised_document(learner_id, evidence_id)
    except DatabaseError:
        return None, None, _error("Could not authorise this document.", 503)
    if not row:
        # 404 avoids confirming that an evidence id belongs to somebody else.
        return None, None, _error("Document not found for this learner.", 404)
    blob = row.get("file_blob") if part == "file" else row.get("report_blob")
    if not blob:
        return None, None, _error(f"This assignment has no {part}.", 404)
    return row, str(blob), None


@require_GET
@require_role(ROLE_ADMIN)
def open_evidence_document(request, learner_id, evidence_id):
    """Create short-lived, read-only preview and download URLs after auth."""
    row, blob, error = _document_details(request, learner_id, evidence_id)
    if error:
        return error
    if not evidence_storage.azure_configured():
        return _error("The document store is not configured.", 503)
    part = str(request.GET.get("part") or "file").strip().lower()
    name = _document_name(row, blob, part)
    try:
        preview_url = evidence_storage.get_read_sas(EVIDENCE_CONTAINER, blob)
        download_url = evidence_storage.get_download_sas(EVIDENCE_CONTAINER, blob, filename=name)
    except Exception:
        # Never include the exception: Azure errors can contain the signed URL.
        return _error("The document store is not reachable.", 503)
    expires_at = timezone.now() + timedelta(minutes=settings.AZURE_SAS_TTL_MINUTES)
    content_type = mimetypes.guess_type(PurePosixPath(str(blob)).name)[0]
    return JsonResponse({
        "id": int(evidence_id),
        "name": name,
        "contentType": content_type,
        "url": preview_url,
        "downloadUrl": download_url,
        "expiresAt": expires_at.isoformat(),
        "textPreviewPath": (
            f"/login_api/admin/evidence/classified-learners/{learner_id}/evidence/"
            f"{evidence_id}/text/?part={part}"
            if str(blob).split("?", 1)[0].lower().endswith(".txt") else None
        ),
    })


@require_GET
@require_role(ROLE_ADMIN)
def evidence_text_preview(request, learner_id, evidence_id):
    """Safely return a bounded TXT document as text, never as HTML."""
    row, blob, error = _document_details(request, learner_id, evidence_id)
    if error:
        return error
    if not str(blob).split("?", 1)[0].lower().endswith(".txt"):
        return _error("Only TXT documents can use the text preview.", 415)
    try:
        content = evidence_storage.download_blob_bytes(
            EVIDENCE_CONTAINER, blob, max_bytes=MAX_TEXT_PREVIEW_BYTES,
        )
    except ValueError:
        return _error("This text document is too large to preview.", 413)
    except Exception:
        return _error("The document store is not reachable.", 503)
    return JsonResponse({"id": int(evidence_id), "text": content.decode("utf-8", errors="replace")})
