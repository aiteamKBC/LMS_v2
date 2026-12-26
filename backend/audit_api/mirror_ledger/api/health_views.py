"""Health of the mirror connection.

Moved from audit_api/last_audit_ledger_views.py unchanged.
"""
from audit_api.mirror_ledger.infrastructure.mirror_tables import (
    ACTIVITY_RESULTS,
    LEARNERS,
    _connection,
)
from django.db import DatabaseError
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET


@require_GET
def health(_request: HttpRequest) -> JsonResponse:
    try:
        with _connection().cursor() as cursor:
            cursor.execute(
                f"SELECT (SELECT count(*) FROM {LEARNERS} WHERE aptem_id IS NOT NULL), "
                f"(SELECT count(*) FROM {ACTIVITY_RESULTS}), current_database()"
            )
            learners, results, database = cursor.fetchone()
    except DatabaseError as error:
        return JsonResponse(
            {"ok": False, "source": "Last_audit", "error": str(error)}, status=503
        )
    return JsonResponse({
        "ok": True,
        "source": "Last_audit",
        "database": database,
        "learners": learners,
        "activity_results": results,
    })
