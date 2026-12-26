"""The attendance sheet endpoint.

Moved from audit_api/last_audit_ledger_views.py unchanged.
"""
from audit_api.learner_exclusions import is_excluded_learner
from audit_api.mirror_ledger.domain.attendance_sheet import _attendance_sheet_payload, _session_key
from audit_api.mirror_ledger.infrastructure.mirror_tables import (
    LEARNERS,
    LEARNER_ATTENDANCE,
    _connection,
    _dict_rows,
)
from django.db import DatabaseError
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET


@require_GET
def attendance_sheet(request: HttpRequest) -> JsonResponse:
    """Roster for one live session: every learner sharing the session key, each
    marked attended/absent. Given any single learner's attendance key (the full
    ``source_key`` or its ``att:`` ref), matches on the key with the leading
    learner id removed, so the whole assigned cohort is returned regardless of
    programme. Reads ``Last_audit.learner_attendance`` only; writes nothing."""
    session_key = _session_key(request.GET.get("key"))
    if not session_key:
        return JsonResponse(
            {"error": "key must look like <id>_<YYYY-MM-DD>_<lecture>"},
            status=400,
        )
    try:
        with _connection().cursor() as cursor:
            cursor.execute(f"""
                SELECT la.source_key, la.aptem_id, la.learner_id,
                       la.attendance_date, la.attendance_value, la.attendance_status,
                       la.module, la.lecture_name, la.activity_hours,
                       l.learner_name
                FROM {LEARNER_ATTENDANCE} la
                LEFT JOIN {LEARNERS} l ON l.aptem_id = la.aptem_id
                WHERE substring(la.source_key from position('_' in la.source_key) + 1) = %s
                ORDER BY (la.attendance_value = 1) DESC,
                         l.learner_name NULLS LAST, la.aptem_id
            """, [session_key])
            rows = _dict_rows(cursor)
    except (KeyError, DatabaseError) as error:
        return JsonResponse(
            {"error": "Could not read Last_audit attendance.", "details": str(error)},
            status=503,
        )
    rows = [
        row for row in rows
        if not is_excluded_learner(row.get("aptem_id"), row.get("learner_name"))
    ]
    if not rows:
        return JsonResponse(
            {"error": f"No attendance session for '{session_key}'."},
            status=404,
        )
    return JsonResponse(_attendance_sheet_payload(rows, session_key))
