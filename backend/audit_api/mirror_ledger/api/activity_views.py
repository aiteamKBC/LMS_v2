"""Activities of one learner, one activity across learners, and one quiz attempt.

Moved from audit_api/last_audit_ledger_views.py unchanged.
"""
from audit_api.learner_exclusions import is_excluded_learner
from audit_api.mirror_ledger.domain.attendance_sheet import _session_key
from audit_api.mirror_ledger.domain.ledger_payloads import (
    _activity_payload,
    _attendance_payload,
    _quiz_attempt_payload,
)
from audit_api.mirror_ledger.domain.ledger_values import (
    _activity_ref,
    _as_int,
    _grouped,
    _parse_activity_ref,
)
from audit_api.mirror_ledger.infrastructure.mirror_tables import (
    ACTIVITIES,
    ACTIVITY_RESULTS,
    GROUPS,
    LEARNERS,
    LEARNER_ATTENDANCE,
    _OTJH_COLS,
    _OTJH_JOIN,
    _connection,
    _dict_rows,
    _duration_min_sql,
)
from django.db import DatabaseError
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET


@require_GET
def activities(request: HttpRequest) -> JsonResponse:
    """Return LMS and linked attendance rows for one Aptem-linked learner."""
    try:
        aptem_id = _as_int(request.GET.get("aptem_id"), minimum=1)
        limit = _as_int(request.GET.get("limit"), default=10000, minimum=1, maximum=20000)
        offset = _as_int(request.GET.get("offset"), default=0, minimum=0)
    except (TypeError, ValueError) as error:
        return JsonResponse({"error": f"Invalid query parameters: {error}"}, status=400)
    if aptem_id is None:
        return JsonResponse({"error": "aptem_id (int) is required"}, status=400)

    category = (request.GET.get("category") or "").strip()
    search = (request.GET.get("search") or "").strip()
    month = (request.GET.get("month") or "").strip()
    try:
        with _connection().cursor() as cursor:
            cursor.execute(
                f"SELECT learner_id, learner_name FROM {LEARNERS} WHERE aptem_id=%s",
                [aptem_id],
            )
            learner = cursor.fetchone()
            if not learner:
                return JsonResponse({"error": f"no Aptem learner {aptem_id}"}, status=404)
            learner_id, learner_name = learner
            if is_excluded_learner(aptem_id, learner_name):
                return JsonResponse({"error": "Learner not found."}, status=404)

            lms_rows = []
            if learner_id is not None and category.lower() != "attendance":
                conditions = ["r.learner_id = %s"]
                params = [learner_id]
                if month == "undated":
                    conditions.append("a.activity_date IS NULL")
                elif month:
                    conditions.append("to_char(a.activity_date, 'YYYY-MM') = %s")
                    params.append(month)
                if category:
                    conditions.append("lower(r.activity_type) = lower(%s)")
                    params.append("Reading+Quiz" if category.lower() == "reading+quiz" else category)
                if search:
                    conditions.append("(a.title ILIKE %s OR CAST(a.activity_id AS text) ILIKE %s)")
                    params.extend([f"%{search}%", f"%{search}%"])
                cursor.execute(f"""
                    SELECT r.group_id, r.learner_id, l.aptem_id, l.learner_name,
                           g.group_name, r.activity_id,
                           COALESCE(a.activity_type, r.activity_type) AS activity_type,
                           a.title, a.activity_date,
                           a.video_iframe_url, a.reading_iframe_url,
                           a.raw #>> '{{audio,iframe_url}}' AS audio_iframe_url,
                           a.reading_type, a.quiz_id, a.quiz_questions,
                           {_duration_min_sql('a')} AS configured_duration_min, r.status,
                           r.video_started, r.video_completed, r.reading_viewed,
                           r.quiz_attempted, r.quiz_passed, r.quiz_score,
                           r.quiz_maximum_score, r.mapped_seconds, r.mapped_hours,
                           {_OTJH_COLS}
                    FROM {ACTIVITY_RESULTS} r
                    JOIN {LEARNERS} l ON l.learner_id = r.learner_id
                    JOIN {ACTIVITIES} a ON a.activity_id = r.activity_id
                    LEFT JOIN {GROUPS} g ON g.group_id = r.group_id
                    {_OTJH_JOIN}
                    WHERE {' AND '.join(conditions)}
                """, params)
                lms_rows = _dict_rows(cursor)

            attendance_rows = []
            if month != "undated" and category.lower() in ("", "attendance"):
                conditions = ["la.aptem_id = %s"]
                params = [aptem_id]
                if month:
                    conditions.append("to_char(la.attendance_date, 'YYYY-MM') = %s")
                    params.append(month)
                if search:
                    conditions.append("(la.lecture_name ILIKE %s OR la.module ILIKE %s OR la.source_key ILIKE %s)")
                    params.extend([f"%{search}%", f"%{search}%", f"%{search}%"])
                cursor.execute(f"""
                    SELECT la.*, l.learner_name
                    FROM {LEARNER_ATTENDANCE} la
                    JOIN {LEARNERS} l ON l.aptem_id = la.aptem_id
                    WHERE {' AND '.join(conditions)}
                """, params)
                attendance_rows = _dict_rows(cursor)
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read Last_audit activities.", "details": str(error)},
            status=503,
        )
    all_items = [_activity_payload(row) for row in lms_rows]
    all_items.extend(_attendance_payload(row) for row in attendance_rows)
    all_items.sort(key=lambda item: (
        item["date"] is None,
        item["date"] or "",
        (item.get("group_name") or "").lower(),
        item["activity"].lower(),
        str(item["activity_id"]),
    ))
    total = len(all_items)
    mapped = [item for item in all_items if item["hours_mapped"]]
    items = all_items[offset:offset + limit]
    return JsonResponse({
        "source": "Last_audit",
        "aptem_id": aptem_id,
        "learner_name": learner_name,
        "month": month or None,
        "count": total,
        "planned_total": 0.0,
        "actual_total": round(sum(item["actual"] for item in mapped), 2),
        "hours_mapped": bool(mapped),
        "limit": limit,
        "offset": offset,
        "activities": items,
    })


@require_GET
def activity(request: HttpRequest) -> JsonResponse:
    """Return a shared definition and all learner results for one activity.

    Learners are grouped by their cohort (`groups[]`). For attendance the
    activity is a live session: we match on the session key (the source_key with
    the leading learner id removed = date + lecture), so every learner in that
    session appears — attended or not — not just the one whose key was clicked.
    """
    raw_id = request.GET.get("activity_id") or request.GET.get("component_id")
    if str(raw_id or "").startswith("att:"):
        session_key = _session_key(raw_id)      # 'att:{id}_{date}_{slug}' -> '{date}_{slug}'
        if not session_key:
            return JsonResponse({"error": "invalid attendance key"}, status=400)
        try:
            with _connection().cursor() as cursor:
                cursor.execute(f"""
                    SELECT la.*, l.learner_name
                    FROM {LEARNER_ATTENDANCE} la
                    JOIN {LEARNERS} l ON l.aptem_id = la.aptem_id
                    WHERE substring(la.source_key from position('_' in la.source_key) + 1) = %s
                    ORDER BY (la.attendance_value = 1) DESC,
                             lower(COALESCE(l.learner_name, '')), la.aptem_id
                """, [session_key])
                rows = _dict_rows(cursor)
        except DatabaseError as error:
            return JsonResponse(
                {"error": "Could not read Last_audit attendance.", "details": str(error)},
                status=503,
            )
        rows = [
            row for row in rows
            if not is_excluded_learner(row.get("aptem_id"), row.get("learner_name"))
        ]
        if not rows:
            return JsonResponse({"error": f"no Last_audit attendance {raw_id}"}, status=404)
        items = [_attendance_payload(row) for row in rows]
        first = items[0]
        participants = [{
            "learner_id": item["learner_id"],
            "learner_name": item["learner_name"],
            "found_as": "attendance",
            "activity": item["activity"],
            "completed": item["completed"],
            "reading_completed": False,
            "quiz_attempted": False,
            "quiz_passed": False,
            "actual": item["actual"] if item["hours_mapped"] else None,
            "planned": None,
            "reporting_method": "Attendance",
            "month": item["month"] or None,
            "date": item["date"],
            "timestamp_from": None,
            "timestamp_to": None,
            "timestamp_display": item["timestamp_display"],
            "item_title": item.get("group_name"),
            "status": item["status"],
            "group_id": None,
            "group_name": item.get("group_name"),
        } for item in items]
        return JsonResponse({
            "source": "Last_audit",
            "component_id": first["activity_id"],
            "source_activity_id": session_key,
            "session_key": session_key,
            "activity": first["activity"],
            "category": "attendance",
            "has_reading": False,
            "has_quiz": False,
            "participant_count": len(participants),
            "completed_count": sum(1 for p in participants if p["completed"]),
            "reading_completed_count": 0,
            "quiz_attempted_count": 0,
            "quiz_completed_count": 0,
            "items": [],
            "item_count": 0,
            "participants": participants,
            "groups": _grouped(participants),
        })
    try:
        group_id, activity_id = _parse_activity_ref(raw_id)
    except (TypeError, ValueError):
        return JsonResponse({"error": "activity_id is required"}, status=400)

    conditions = ["r.activity_id = %s"]
    params = [activity_id]
    if group_id is not None:
        conditions.append("r.group_id = %s")
        params.append(group_id)
    sql = f"""
        SELECT r.group_id, r.learner_id, l.aptem_id, l.learner_name,
               g.group_name, r.activity_id,
               COALESCE(a.activity_type, r.activity_type) AS activity_type,
               a.title, a.activity_date,
               a.video_iframe_url, a.reading_iframe_url,
               a.raw #>> '{{audio,iframe_url}}' AS audio_iframe_url,
               a.reading_type, a.quiz_id, a.quiz_questions,
               {_duration_min_sql('a')} AS configured_duration_min, r.status,
               r.video_started, r.video_completed, r.reading_viewed,
               r.quiz_attempted, r.quiz_passed, r.quiz_score,
               r.quiz_maximum_score, r.mapped_seconds, r.mapped_hours,
               {_OTJH_COLS}
        FROM {ACTIVITY_RESULTS} r
        JOIN {LEARNERS} l ON l.learner_id = r.learner_id
        JOIN {ACTIVITIES} a ON a.activity_id = r.activity_id
        LEFT JOIN {GROUPS} g ON g.group_id = r.group_id
        {_OTJH_JOIN}
        WHERE {' AND '.join(conditions)}
        ORDER BY lower(COALESCE(g.group_name, '')), r.group_id,
                 lower(COALESCE(l.learner_name, '')), l.learner_id
    """
    try:
        with _connection().cursor() as cursor:
            cursor.execute(sql, params)
            rows = _dict_rows(cursor)
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read Last_audit activity.", "details": str(error)},
            status=503,
        )
    rows = [
        row for row in rows
        if not is_excluded_learner(row.get("aptem_id"), row.get("learner_name"))
    ]
    if not rows:
        return JsonResponse({"error": f"no Last_audit activity {raw_id}"}, status=404)

    items = [_activity_payload(row) for row in rows]
    first = items[0]
    participants = [{
        "learner_id": item["learner_id"],
        "learner_name": item["learner_name"],
        "found_as": item["category"],
        "activity": item["activity"],
        "completed": item["completed"],
        "reading_completed": item["reading_viewed"] is True,
        "quiz_attempted": item["quiz_attempted"] is True,
        "quiz_passed": item["quiz_passed"] is True,
        "actual": item["actual"] if item["hours_mapped"] else None,
        "planned": item["planned"] or None,
        "reporting_method": item.get("reporting_method"),
        "month": item["month"] or None,
        "date": item["date"],
        "timestamp_from": item["timestamp_from"],
        "timestamp_to": item["timestamp_to"],
        "timestamp_display": item["timestamp_display"],
        "item_title": None,
        "status": item["status"],
        "group_id": item["group_id"],
        "group_name": item["group_name"],
    } for item in items]
    return JsonResponse({
        "source": "Last_audit",
        "component_id": first["activity_id"],
        "source_activity_id": activity_id,
        "groups": _grouped(participants),
        "activity": first["activity"],
        "category": first["category"],
        "has_reading": first["has_reading"],
        "has_quiz": first["has_quiz"],
        "participant_count": len(participants),
        "completed_count": sum(1 for item in participants if item["completed"]),
        "reading_completed_count": sum(
            1 for item in participants if item["reading_completed"]
        ),
        "quiz_attempted_count": sum(
            1 for item in participants if item["quiz_attempted"]
        ),
        "quiz_completed_count": sum(
            1 for item in participants if item["quiz_passed"]
        ),
        "items": [],
        "item_count": 0,
        "participants": participants,
    })


@require_GET
def quiz_attempt(request: HttpRequest) -> JsonResponse:
    """Return one Last_audit learner's normalized quiz definition and answers."""
    raw_id = request.GET.get("component_id") or request.GET.get("component")
    try:
        aptem_id = _as_int(request.GET.get("aptem_id"), minimum=1)
        group_id, activity_id = _parse_activity_ref(raw_id)
    except (TypeError, ValueError):
        return JsonResponse(
            {"error": "aptem_id and component_id are required"},
            status=400,
        )

    if is_excluded_learner(aptem_id):
        return JsonResponse({"error": "Learner not found."}, status=404)

    conditions = ["r.activity_id = %s", "l.aptem_id = %s"]
    params = [activity_id, aptem_id]
    if group_id is not None:
        conditions.append("r.group_id = %s")
        params.append(group_id)
    try:
        with _connection().cursor() as cursor:
            cursor.execute(f"""
                SELECT r.group_id, r.activity_id, l.aptem_id, l.learner_name,
                       a.title, a.quiz_id, a.quiz_body, a.quiz_questions,
                       r.quiz_attempted, r.quiz_passed, r.quiz_score,
                       r.quiz_maximum_score, r.quiz_attempt_number,
                       r.quiz_answers
                FROM {ACTIVITY_RESULTS} r
                JOIN {LEARNERS} l ON l.learner_id = r.learner_id
                JOIN {ACTIVITIES} a ON a.activity_id = r.activity_id
                WHERE {' AND '.join(conditions)}
                LIMIT 1
            """, params)
            rows = _dict_rows(cursor)
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read Last_audit quiz attempt.", "details": str(error)},
            status=503,
        )
    rows = [
        row for row in rows
        if not is_excluded_learner(row.get("aptem_id"), row.get("learner_name"))
    ]
    if not rows:
        return JsonResponse(
            {"error": "No matching Last_audit learner activity."},
            status=404,
        )
    component_id = (
        _activity_ref(group_id, activity_id)
        if group_id is not None else str(activity_id)
    )
    return JsonResponse(_quiz_attempt_payload(rows[0], component_id))
