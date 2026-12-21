"""Upload, delete and open ledger row documents.

Moved from audit_api/manual_ledger_views.py unchanged.
"""
import json
from old_otjh.service import ServiceError

from audit_api.last_audit_ledger_views import _as_int, _connection
from audit_api.manual_ledger.domain.ledger_rules import _actor
from audit_api.manual_ledger.domain.row_validation import _safe_filename
from audit_api.manual_ledger.infrastructure.ledger_documents import (
    ASSIGNMENT_CONTAINER,
    MAX_UPLOAD_BYTES,
    _doc_payload,
    _documents_by_row,
    _ensure_assignment_container,
)
from django.db import DatabaseError, transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET
from learner_api import evidence_storage, journal_documents
from login.permissions import staff_only


@csrf_exempt
@staff_only()
def documents(request: HttpRequest) -> JsonResponse:
    """Staff journal uploads; learner/coach libraries use their owned readers."""
    try:
        connection = _connection()
        if request.method == "GET":
            row_id = _as_int(request.GET.get("manual_activity_id"), minimum=1)
            if row_id is None:
                raise ValueError("manual_activity_id (int) is required")
            with connection.cursor() as cursor:
                grouped = _documents_by_row(cursor, [row_id])
            return JsonResponse({"manual_activity_id": row_id, "documents": grouped.get(row_id, [])})
        if request.method == "DELETE":
            body = json.loads(request.body or b"{}")
            if not isinstance(body, dict) or set(body) - {"id"}:
                raise ValueError("Only id is accepted; document reassignment and restoration are not supported.")
            doc_id = int(body.get("id"))
            with transaction.atomic(using=connection.alias), connection.cursor() as cursor:
                journal_documents.soft_delete(cursor, doc_id)
            return JsonResponse({"ok": True, "id": doc_id})
        if request.method != "POST":
            return JsonResponse({"error": "Method not allowed."}, status=405)
        if set(request.POST) - {"manual_activity_id", "uploaded_by"}:
            raise ValueError("Document ownership, restoration and source identities cannot be supplied.")
        row_id = int(request.POST.get("manual_activity_id"))
        upload = request.FILES.get("file")
        if upload is None or upload.size > MAX_UPLOAD_BYTES:
            raise ValueError("file is required and must be no larger than 50 MB.")
        if not evidence_storage.azure_configured():
            return JsonResponse({"error": "Azure storage is not configured."}, status=503)
        with transaction.atomic(using=connection.alias), connection.cursor() as cursor:
            row = journal_documents.writable_row(cursor, row_id)
            if row["category"] != "assignment":
                raise ValueError("Only assignment rows take uploads.")
            from uuid import uuid4
            display_name = _safe_filename(upload.name)
            # New uploads must never overwrite an existing blob with the same
            # display name. Existing paths remain untouched.
            blob_name = f"{row['aptem_id']}/{row['month']}/{row_id}/{uuid4().hex}/{display_name}"
            created = journal_documents.create(cursor, row_id, learner_id=row["learner_id"],
                container=ASSIGNMENT_CONTAINER, blob_name=blob_name, display_name=display_name,
                content_type=upload.content_type or "application/octet-stream", size_bytes=upload.size,
                uploaded_by=_actor(request.POST.get("uploaded_by")))
            try:
                _ensure_assignment_container()
                evidence_storage.upload_blob(upload, ASSIGNMENT_CONTAINER, blob_name,
                    upload.content_type or "application/octet-stream", overwrite=False)
            except Exception as error:
                raise ServiceError("Azure upload failed; no document was recorded.", "storage_unavailable", 502) from error
        return JsonResponse(_doc_payload(created), status=201)
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid document request; supply only the supported fields and integer IDs."}, status=400)
    except ServiceError as error:
        return JsonResponse({"error": str(error), "code": error.code}, status=error.status)
    except DatabaseError:
        # Never delete a physical blob as compensation: a failed commit may
        # leave a new unreferenced upload, which requires separate review.
        return JsonResponse({"error": "Could not save or read the document. Any uploaded file was retained."}, status=503)


@require_GET
@staff_only()
def document_url(request: HttpRequest) -> JsonResponse:
    """A short-lived read URL for one manual/evidence document, so the /doc
    preview page inside the system can embed it (PDF links land there too)."""
    try:
        doc_id = int(request.GET.get("id"))
    except (TypeError, ValueError):
        return JsonResponse({"error": "id (int) is required"}, status=400)
    try:
        with _connection().cursor() as cursor:
            found = journal_documents.read(cursor, document_id=doc_id)
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read the document.", "details": str(error)},
            status=503,
        )
    if not found:
        return JsonResponse({"error": f"no document {doc_id}"}, status=404)
    doc = found[0]
    url = None
    if evidence_storage.azure_configured():
        try:
            url = evidence_storage.get_read_sas(doc["container"], doc["blob_name"])
        except Exception:
            url = None
    if not url:
        return JsonResponse({"error": "The document store is not reachable."}, status=503)
    return JsonResponse({
        "id": int(doc["id"]),
        "name": doc["display_name"],
        "content_type": doc.get("content_type"),
        "url": url,
    })
