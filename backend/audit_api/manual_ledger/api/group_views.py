"""Manual ledger read endpoints: a learner's groups, a group's activities and attendance options.

Moved from audit_api/manual_ledger/api/ledger_views.py unchanged.
"""
from audit_api.last_audit_ledger_views import (
    ACTIVITIES,
    ACTIVITY_RESULTS,
    GROUPS,
    GROUP_LEARNERS,
    LEARNER_ATTENDANCE,
    _activity_category,
    _as_int,
    _connection,
    _dict_rows,
    _duration_min_sql,
    _is_completed,
)
from audit_api.manual_ledger.domain.ledger_rules import _num
from audit_api.manual_ledger.domain.ledger_values import SOURCE_CATEGORIES
from audit_api.manual_ledger.infrastructure.ledger_reads import (
    _load_learner,
    _source_attendance_rows,
)
from audit_api.manual_ledger.infrastructure.ledger_tables import GROUP_ACTIVITIES
from django.db import DatabaseError
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET


@require_GET
def groups(request: HttpRequest) -> JsonResponse:
    """The learner's LMS groups (modules) with per-category activity counts."""
    try:
        aptem_id = _as_int(request.GET.get("aptem_id"), minimum=1)
    except (TypeError, ValueError):
        return JsonResponse({"error": "aptem_id (int) is required"}, status=400)
    if aptem_id is None:
        return JsonResponse({"error": "aptem_id (int) is required"}, status=400)
    try:
        with _connection().cursor() as cursor:
            learner = _load_learner(cursor, aptem_id)
            if not learner:
                return JsonResponse({"error": f"no Aptem learner {aptem_id}"}, status=404)
            if learner.get("learner_id") is None:
                return JsonResponse({"aptem_id": aptem_id, "lms_matched": False, "groups": []})
            cursor.execute(
                f"""
                SELECT g.group_id, g.group_name,
                       count(a.activity_id) FILTER (
                           WHERE lower(a.activity_type) = 'video'
                       ) AS video,
                       count(a.activity_id) FILTER (WHERE lower(a.activity_type) = 'audio') AS audio,
                       count(a.activity_id) FILTER (
                           WHERE lower(a.activity_type) = 'reading+quiz'
                       ) AS reading_quiz
                FROM {GROUP_LEARNERS} gl
                JOIN {GROUPS} g ON g.group_id = gl.group_id
                LEFT JOIN {GROUP_ACTIVITIES} ga ON ga.group_id = g.group_id
                LEFT JOIN {ACTIVITIES} a ON a.activity_id = ga.activity_id
                WHERE gl.learner_id = %s
                GROUP BY g.group_id, g.group_name
                ORDER BY g.group_name
                """,
                [learner["learner_id"]],
            )
            rows = _dict_rows(cursor)
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read Last_audit groups.", "details": str(error)},
            status=503,
        )
    return JsonResponse({
        "aptem_id": aptem_id,
        "lms_matched": True,
        "groups": [{
            "group_id": int(row["group_id"]),
            "group_name": row["group_name"],
            "counts": {
                "video": int(row["video"]),
                "audio": int(row["audio"]),
                "reading+quiz": int(row["reading_quiz"]),
            },
        } for row in rows],
    })


@require_GET
def group_activities(request: HttpRequest) -> JsonResponse:
    """The WHOLE group's activities in one category, with this learner's
    completion label. Deliberately group-wide: the learner's own
    activity_results listing is unreliable, so employees pick from the module
    catalogue instead."""
    try:
        aptem_id = _as_int(request.GET.get("aptem_id"), minimum=1)
        group_id = _as_int(request.GET.get("group_id"), minimum=1)
    except (TypeError, ValueError):
        return JsonResponse({"error": "aptem_id and group_id must be integers"}, status=400)
    category = (request.GET.get("category") or "").strip().lower()
    if aptem_id is None or group_id is None:
        return JsonResponse({"error": "aptem_id and group_id are required"}, status=400)
    if category not in SOURCE_CATEGORIES:
        return JsonResponse(
            {"error": f"category must be one of: {', '.join(sorted(SOURCE_CATEGORIES))}"},
            status=400,
        )
    search = (request.GET.get("search") or "").strip()
    try:
        with _connection().cursor() as cursor:
            learner = _load_learner(cursor, aptem_id)
            if not learner:
                return JsonResponse({"error": f"no Aptem learner {aptem_id}"}, status=404)
            # Employees may not know the learner's real modules — never serve a
            # catalogue for a group this learner is not actually linked to.
            cursor.execute(
                f"SELECT 1 FROM {GROUP_LEARNERS} WHERE learner_id = %s AND group_id = %s",
                [learner.get("learner_id"), group_id],
            )
            if not cursor.fetchone():
                return JsonResponse(
                    {"error": "This learner is not a member of that group."}, status=404,
                )
            conditions = [
                "ga.group_id = %s",
                "lower(a.activity_type) IN ('video', 'audio', 'reading+quiz')",
            ]
            params = [group_id, learner.get("learner_id")]
            if search:
                conditions.append("a.title ILIKE %s")
                params.append(f"%{search}%")
            # DISTINCT ON collapses duplicate result rows (a learner can hold
            # results for the same activity under several groups).
            cursor.execute(
                f"""
                SELECT DISTINCT ON (a.activity_id)
                       a.activity_id, a.title, a.activity_date, a.activity_type,
                       a.quiz_id, a.quiz_questions, a.reading_type,
                       a.reading_iframe_url, a.reading_text_body,
                       {_duration_min_sql('a')} AS configured_duration_min,
                       ga.position,
                       r.learner_id AS result_learner_id, r.status,
                       r.video_completed, r.reading_viewed, r.quiz_passed
                FROM {GROUP_ACTIVITIES} ga
                JOIN {ACTIVITIES} a ON a.activity_id = ga.activity_id
                LEFT JOIN {ACTIVITY_RESULTS} r
                       ON r.activity_id = a.activity_id AND r.learner_id = %s
                WHERE {' AND '.join(conditions)}
                ORDER BY a.activity_id, r.learner_id NULLS LAST
                """,
                # learner_id placeholder sits inside the JOIN, before WHERE params
                [params[1], params[0], *params[2:]],
            )
            rows = sorted(
                (
                    row for row in _dict_rows(cursor)
                    if _activity_category(row) == category
                ),
                key=lambda row: (row.get("position") or 0, row["activity_id"]),
            )
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read Last_audit group activities.", "details": str(error)},
            status=503,
        )

    activities = []
    for row in rows:
        if row.get("result_learner_id") is None:
            state = "no_record"
        else:
            state = "completed" if _is_completed(row) else "not_completed"
        activity_date = row.get("activity_date")
        activities.append({
            "activity_id": int(row["activity_id"]),
            "source_ref": f"la:{group_id}:{int(row['activity_id'])}",
            "title": row.get("title") or f"Activity {row['activity_id']}",
            "activity_date": activity_date.isoformat() if activity_date else None,
            # The configured media length — the employee's anchor when deciding
            # the actual hours to award.
            "duration_minutes": _num(row.get("configured_duration_min")),
            "completion": {"state": state},
        })
    return JsonResponse({
        "aptem_id": aptem_id,
        "group_id": group_id,
        "category": category,
        "count": len(activities),
        "activities": activities,
    })


@require_GET
def attendance_options(request: HttpRequest) -> JsonResponse:
    """Every attendance row for the learner — attended AND absent — so the
    employee can add either and still see what the register recorded."""
    try:
        aptem_id = _as_int(request.GET.get("aptem_id"), minimum=1)
    except (TypeError, ValueError):
        return JsonResponse({"error": "aptem_id (int) is required"}, status=400)
    if aptem_id is None:
        return JsonResponse({"error": "aptem_id (int) is required"}, status=400)

    rows = None
    source = "kbc_attendance"
    try:
        rows = _source_attendance_rows(aptem_id)
    except Exception:
        rows = None  # transient source failure (flaky DNS) — fall back below
    if rows is None:
        # Mirror fallback keeps the flow usable when the source is unreachable.
        source = "Last_audit-mirror"
        try:
            with _connection().cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT source_key, attendance_date, attendance_value,
                           attendance_status, module, lecture_name, activity_hours
                    FROM {LEARNER_ATTENDANCE}
                    WHERE aptem_id = %s
                    ORDER BY attendance_date DESC NULLS LAST, source_key
                    """,
                    [aptem_id],
                )
                rows = _dict_rows(cursor)
        except DatabaseError as error:
            return JsonResponse(
                {"error": "Could not read attendance.", "details": str(error)},
                status=503,
            )
    options = []
    for row in rows:
        attended = row.get("attendance_value") == 1 or str(
            row.get("attendance_status") or ""
        ).lower() in {"present", "attended", "attend"}
        attendance_date = row.get("attendance_date")
        options.append({
            "source_key": row["source_key"],
            "source_ref": f"att:{row['source_key']}",
            "attendance_date": attendance_date.isoformat() if attendance_date else None,
            "lecture_name": row.get("lecture_name"),
            "module": row.get("module"),
            "attended": attended,
            "attendance_status": row.get("attendance_status") or ("Present" if attended else "Absent"),
            "activity_hours": _num(row.get("activity_hours")),
        })
    return JsonResponse({
        "aptem_id": aptem_id,
        "source": source,
        "count": len(options),
        "options": options,
    })
