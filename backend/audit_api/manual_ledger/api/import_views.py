"""Manual ledger read endpoint: everything Last_audit holds for one learner-month, for the journal to stage as draft rows.

Moved from audit_api/manual_ledger/api/ledger_views.py unchanged.
"""
from audit_api.last_audit_ledger_views import _as_int, _connection
from audit_api.manual_ledger.domain.ledger_values import MONTH_RE
from audit_api.manual_ledger.infrastructure.import_candidates import _collect_import_candidates
from audit_api.manual_ledger.infrastructure.ledger_reads import _load_learner
from django.db import DatabaseError
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET


@require_GET
def import_candidates(request: HttpRequest) -> JsonResponse:
    """Everything retrievable from Last_audit for one learner-month, so the
    journal can stage it as draft rows.

    Attendance comes from the live register (mirror fallback); content
    activities come from the complete catalogues of the LMS groups in which
    the learner is enrolled.  The learner's own ``activity_results`` row is
    left-joined only to supply completion state, so untouched course content
    remains selectable just like the Manual Audit course picker. Hours are not
    imported; assignments remain manual-entry.
    """
    try:
        aptem_id = _as_int(request.GET.get("aptem_id"), minimum=1)
    except (TypeError, ValueError):
        return JsonResponse({"error": "aptem_id (int) is required"}, status=400)
    month = str(request.GET.get("month") or "").strip()
    if aptem_id is None or not MONTH_RE.match(month):
        return JsonResponse({"error": "aptem_id (int) and month (YYYY-MM) are required"}, status=400)

    try:
        with _connection().cursor() as cursor:
            learner = _load_learner(cursor, aptem_id)
            if not learner:
                return JsonResponse({"error": f"no Aptem learner {aptem_id}"}, status=404)
            candidates = _collect_import_candidates(cursor, aptem_id, month, learner)
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read the import candidates.", "details": str(error)},
            status=503,
        )

    return JsonResponse({"aptem_id": aptem_id, "month": month, **candidates})
