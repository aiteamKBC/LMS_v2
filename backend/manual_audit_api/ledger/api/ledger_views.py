"""Manual audit ledger endpoints: health, cohort, activities, one activity, quiz attempt and attendance sheet.

Moved from manual_audit_api/ledger_views.py unchanged.
"""
from audit_api.learner_exclusions import is_excluded_learner

from django.db import DatabaseError
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET
from manual_audit_api.common import duration_min_sql
from manual_audit_api.ledger.domain.activity_values import (
    _activity_payload,
    _activity_ref,
    _attendance_payload,
    _attendance_sheet_payload,
    _grouped,
    _parse_activity_ref,
    _quiz_attempt_payload,
    _session_key,
    merge_reading_quiz_rows,
)
from manual_audit_api.ledger.domain.value_parsing import _as_int, _json_list
from manual_audit_api.ledger.infrastructure.ledger_tables import (
    ACTIVITIES,
    ACTIVITY_ACTUAL_HOURS,
    ACTIVITY_RESULTS,
    GROUPS,
    GROUP_LEARNERS,
    LEARNERS,
    LEARNER_ATTENDANCE,
    _OTJH_COLS,
    _OTJH_JOIN,
    _connection,
    _dict_rows,
    _overlay_touched_ids,
)
from manual_audit_api.plan_projection import (
    merge_learner_months,
    plan_activity_detail,
    plan_cohort_overlay,
    plan_rows_for_learner,
    resolve_plan_material_lms_id,
    suppress_claimed_mirror_rows,
)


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
            {"ok": False, "source": "Manual_audit", "error": str(error)}, status=503
        )
    return JsonResponse({
        "ok": True,
        "source": "Manual_audit",
        "database": database,
        "learners": learners,
        "activity_results": results,
    })


@require_GET
def cohort(request: HttpRequest) -> JsonResponse:
    """Return Aptem learners, enriched only by their verified LMS match."""
    search = (request.GET.get("search") or "").strip()
    programme = (request.GET.get("programme") or "").strip()
    conditions = ["l.aptem_id IS NOT NULL"]
    params = []
    if search:
        conditions.append("(l.learner_name ILIKE %s OR l.learner_email ILIKE %s)")
        params.append(f"%{search}%")
        params.append(f"%{search}%")
    if programme:
        conditions.append("l.programme_name = %s")
        params.append(programme)
    where = "WHERE " + " AND ".join(conditions) if conditions else ""

    sql = f"""
        WITH learner_groups AS (
            SELECT gl.learner_id,
                   array_agg(DISTINCT g.group_name ORDER BY g.group_name)
                       FILTER (WHERE g.group_name IS NOT NULL) AS groups,
                   array_agg(DISTINCT g.group_name ORDER BY g.group_name)
                       FILTER (WHERE g.group_name ILIKE '%%KSB%%') AS programme_groups
            FROM {GROUP_LEARNERS} gl
            JOIN {GROUPS} g ON g.group_id = gl.group_id
            GROUP BY gl.learner_id
        ), result_totals AS (
            SELECT learner_id,
                   count(*) AS activity_count,
                   count(*) FILTER (WHERE status = 'completed'
                                      OR video_completed IS TRUE
                                      OR quiz_passed IS TRUE) AS completed_count,
                   count(COALESCE(mapped_seconds, round(mapped_hours * 3600))) AS mapped_count,
                   COALESCE(sum(COALESCE(mapped_seconds, round(mapped_hours * 3600))), 0)
                       AS mapped_seconds
            FROM {ACTIVITY_RESULTS}
            GROUP BY learner_id
        ), attendance_totals AS (
            SELECT aptem_id,
                   count(*) AS attendance_count,
                   count(*) FILTER (
                       WHERE attendance_value = 1
                          OR lower(COALESCE(attendance_status, '')) IN ('present', 'attended', 'attend')
                   ) AS attended_count,
                   count(activity_hours) AS mapped_count,
                   COALESCE(sum(round(activity_hours * 3600)), 0) AS mapped_seconds
            FROM {LEARNER_ATTENDANCE}
            GROUP BY aptem_id
        ), attendance_month_rows AS (
            SELECT aptem_id,
                   to_char(attendance_date, 'YYYY-MM') AS month,
                   to_char(attendance_date, 'FMMonth YYYY') AS label,
                   COALESCE(sum(activity_hours), 0) AS actual
            FROM {LEARNER_ATTENDANCE}
            WHERE attendance_date IS NOT NULL
            GROUP BY aptem_id, date_trunc('month', attendance_date),
                     to_char(attendance_date, 'YYYY-MM'), to_char(attendance_date, 'FMMonth YYYY')
        ), lms_hour_rows AS (
            -- One row per LMS activity result with the SAME hours precedence
            -- the activities feed applies per row (OTJH actual, else the
            -- mirror's mapped seconds/hours) so the monthly buckets reconcile
            -- with the sum of the visible rows' Actual column.
            SELECT l.aptem_id,
                   a.activity_date,
                   lower(COALESCE(a.activity_type, r.activity_type, '')) AS activity_type,
                   CASE
                       WHEN ah.actual_hours IS NOT NULL THEN ah.actual_hours
                       WHEN r.mapped_seconds IS NOT NULL THEN round(r.mapped_seconds / 3600.0, 2)
                       WHEN r.mapped_hours IS NOT NULL THEN round(round(r.mapped_hours * 3600) / 3600.0, 2)
                       ELSE NULL
                   END AS actual_hours
            FROM {ACTIVITY_RESULTS} r
            JOIN {LEARNERS} l ON l.learner_id = r.learner_id
            JOIN {ACTIVITIES} a ON a.activity_id = r.activity_id
            LEFT JOIN {ACTIVITY_ACTUAL_HOURS} ah
                   ON ah.learner_id = r.learner_id AND ah.ref = r.activity_id::text
        ), lms_month_rows AS (
            SELECT aptem_id,
                   to_char(activity_date, 'YYYY-MM') AS month,
                   to_char(activity_date, 'FMMonth YYYY') AS label,
                   COALESCE(sum(actual_hours) FILTER (WHERE activity_type <> 'reading+quiz'), 0) AS media_actual,
                   COALESCE(sum(actual_hours) FILTER (WHERE activity_type = 'reading+quiz'), 0) AS bundle_actual
            FROM lms_hour_rows
            WHERE activity_date IS NOT NULL
            GROUP BY aptem_id, date_trunc('month', activity_date),
                     to_char(activity_date, 'YYYY-MM'), to_char(activity_date, 'FMMonth YYYY')
        ), lms_actual_totals AS (
            SELECT aptem_id, COALESCE(sum(actual_hours), 0) AS lms_actual_hours
            FROM lms_hour_rows
            GROUP BY aptem_id
        ), month_rows AS (
            SELECT aptem_id, month, label,
                   actual AS att_actual,
                   0::numeric AS media_actual, 0::numeric AS bundle_actual
            FROM attendance_month_rows
            UNION ALL
            SELECT aptem_id, month, label,
                   0::numeric, media_actual, bundle_actual
            FROM lms_month_rows
        ), combined_month_rows AS (
            SELECT aptem_id, month, max(label) AS label,
                   sum(att_actual) AS att_actual,
                   sum(media_actual) AS media_actual,
                   sum(bundle_actual) AS bundle_actual
            FROM month_rows
            GROUP BY aptem_id, month
        ), attendance_months AS (
            SELECT aptem_id,
                   jsonb_agg(
                       jsonb_build_object(
                           'month', month, 'label', label, 'planned', 0,
                           'actual', round(att_actual + media_actual + bundle_actual, 2),
                           'not_accepted', 0,
                           'att_actual', round(att_actual, 2), 'asg_actual', 0,
                           'media_actual', round(media_actual, 2),
                           'bundle_actual', round(bundle_actual, 2),
                           'unallocated_actual', 0
                       ) ORDER BY month
                   ) AS months
            FROM combined_month_rows
            GROUP BY aptem_id
        ), ilr_profiles AS (
            SELECT DISTINCT ON (lower(email))
                   lower(email) AS email_key,
                   planned_hours
            FROM "Audit".ilr_learning_deliveries
            WHERE email IS NOT NULL
              AND planned_hours IS NOT NULL
            ORDER BY lower(email), aim_seq_number,
                     updated_at DESC NULLS LAST, id DESC
        )
        SELECT l.aptem_id, l.learner_name, l.learner_email, l.programme_name,
               l.programme_status, l.coach_name, l.coach_email,
               l.declared_lms_id,
               l.learner_id AS verified_lms_id,
               COALESCE(lg.groups, ARRAY[]::text[]) AS groups,
               COALESCE(rt.activity_count, 0) + COALESCE(at.attendance_count, 0) AS activity_count,
               COALESCE(rt.activity_count, 0) AS lms_activity_count,
               COALESCE(at.attendance_count, 0) AS attendance_count,
               COALESCE(rt.completed_count, 0) + COALESCE(at.attended_count, 0) AS completed_count,
               COALESCE(rt.mapped_count, 0) + COALESCE(at.mapped_count, 0) AS mapped_count,
               COALESCE(rt.mapped_count, 0) AS lms_mapped_count,
               COALESCE(rt.mapped_seconds, 0) AS lms_mapped_seconds,
               COALESCE(at.mapped_seconds, 0) AS attendance_seconds,
               COALESCE(lat.lms_actual_hours, 0) AS lms_actual_hours,
               ilr.planned_hours AS ilr_planned_hours,
               COALESCE(am.months, '[]'::jsonb) AS months
        FROM {LEARNERS} l
        LEFT JOIN learner_groups lg ON lg.learner_id = l.learner_id
        LEFT JOIN result_totals rt ON rt.learner_id = l.learner_id
        LEFT JOIN attendance_totals at ON at.aptem_id = l.aptem_id
        LEFT JOIN attendance_months am ON am.aptem_id = l.aptem_id
        LEFT JOIN lms_actual_totals lat ON lat.aptem_id = l.aptem_id
        LEFT JOIN ilr_profiles ilr ON ilr.email_key = lower(l.learner_email)
        {where}
        ORDER BY lower(COALESCE(l.learner_name, '')), l.aptem_id
    """
    try:
        with _connection().cursor() as cursor:
            cursor.execute(sql, params)
            rows = _dict_rows(cursor)
            # Manual plan aggregates (per learner, per month) folded into the
            # cohort payload below so the search table, journal header stats,
            # month pickers, and the PDF all see the plan.
            plan_overlay = plan_cohort_overlay(cursor)
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read Manual_audit learners.", "details": str(error)},
            status=503,
        )

    rows = [
        row for row in rows
        if not is_excluded_learner(row.get("aptem_id"), row.get("learner_name"))
    ]
    all_programmes = sorted({row["programme_name"] for row in rows if row["programme_name"]})
    learners = []
    for row in rows:
        programmes = [row["programme_name"]] if row["programme_name"] else []
        mapped_count = int(row["lms_mapped_count"])
        lms_activity_count = int(row["lms_activity_count"])
        actual_hours_available = lms_activity_count > 0 and mapped_count == lms_activity_count
        lms_matched = row["verified_lms_id"] is not None
        flags = []
        if not lms_matched:
            flags.append("lms_not_matched")
        if int(row["lms_activity_count"]) > 0 and int(row["lms_mapped_count"]) == 0:
            flags.append("hours_not_mapped")
        learners.append({
            "aptem_id": int(row["aptem_id"]),
            "lms_id": int(row["verified_lms_id"]) if lms_matched else None,
            "declared_lms_id": int(row["declared_lms_id"]) if row["declared_lms_id"] is not None else None,
            "lms_matched": lms_matched,
            "learner_name": row["learner_name"] or f"Learner {row['aptem_id']}",
            "learner_email": row["learner_email"],
            "programme": programmes[0] if programmes else "Unassigned",
            "programmes": programmes,
            "groups": list(row["groups"]),
            "withdrawn": str(row["programme_status"] or "").strip().lower() == "withdrawn",
            "programme_status": row["programme_status"] or "Unknown",
            "coach_name": row["coach_name"],
            "coach_email": row["coach_email"],
            # This is the same ILR value used by the rich learner profile.
            # A missing ILR row is unavailable data, not a real zero.
            "planned_total": float(row["ilr_planned_hours"]) if row["ilr_planned_hours"] is not None else 0.0,
            "planned_hours_available": row["ilr_planned_hours"] is not None,
            # Claimed hours = the sum of the learner's per-activity Actual
            # hours (attendance + LMS, same per-row precedence as the feed),
            # so the header stat always reconciles with the visible rows.
            "actual_total": round(
                float(row["lms_actual_hours"]) + float(row["attendance_seconds"]) / 3600, 2
            ),
            "not_accepted_total": 0.0,
            "hours_mapped": (
                actual_hours_available
                or float(row["lms_actual_hours"]) > 0
                or float(row["attendance_seconds"]) > 0
            ),
            "mapped_activity_count": mapped_count,
            "activity_count": int(row["activity_count"]),
            "lms_activity_count": lms_activity_count,
            "attendance_count": int(row["attendance_count"]),
            "completed_count": int(row["completed_count"]),
            "flags": flags,
            "months": _json_list(row["months"]),
        })
    for learner in learners:
        merge_learner_months(learner, plan_overlay.get(learner["aptem_id"]))
    return JsonResponse({
        "source": "Manual_audit",
        "programmes": all_programmes,
        "learners": learners,
    })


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
                return JsonResponse({"error": f"no learner {aptem_id}"}, status=404)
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
                           a.reading_type, a.reading_text_body,
                           a.quiz_id, a.quiz_questions,
                           {duration_min_sql('a')} AS configured_duration_min, a.first_seen, r.status,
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

            # Manual plan rows for this learner, in the same wire shape. Their
            # claims suppress the mirror rows they supersede (same LMS material
            # or same attendance session) so nothing is ever double-counted.
            plan_rows, plan_claims = plan_rows_for_learner(
                cursor, aptem_id, month=month, category=category, search=search,
            )
            overlay_touched = _overlay_touched_ids(cursor, aptem_id)
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read Manual_audit activities.", "details": str(error)},
            status=503,
        )
    all_items = [_activity_payload(row) for row in lms_rows]
    all_items.extend(_attendance_payload(row) for row in attendance_rows)
    all_items, plan_suppressed_ids = suppress_claimed_mirror_rows(all_items, plan_claims)
    # After suppression (so a plan claim on either half wins), fold split
    # reading/quiz halves of one learning activity into a single row.
    all_items = merge_reading_quiz_rows(all_items, protected_ids=overlay_touched)
    all_items.extend(plan_rows)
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
        "source": "Manual_audit",
        "aptem_id": aptem_id,
        "learner_name": learner_name,
        "month": month or None,
        "count": total,
        "planned_total": 0.0,
        "actual_total": round(sum(item["actual"] for item in mapped), 2),
        "hours_mapped": bool(mapped),
        "limit": limit,
        "offset": offset,
        # Mirror rows a plan superseded — the client overlay merge must skip
        # overlays keyed to these ids instead of resurrecting them.
        "plan_suppressed_ids": plan_suppressed_ids,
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
    if str(raw_id or "").startswith("plan:"):
        # Manual plan activity -> participants come from the plan tables
        # (group members x confirmed progress), closing the who-completed gap
        # that ad-hoc overlay rows have always had.
        try:
            with _connection().cursor() as cursor:
                detail = plan_activity_detail(cursor, str(raw_id)[5:])
        except DatabaseError as error:
            return JsonResponse(
                {"error": "Could not read the manual plan activity.", "details": str(error)},
                status=503,
            )
        if not detail:
            return JsonResponse({"error": f"no manual plan activity {raw_id}"}, status=404)
        return JsonResponse(detail)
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
                {"error": "Could not read Manual_audit attendance.", "details": str(error)},
                status=503,
            )
        rows = [
            row for row in rows
            if not is_excluded_learner(row.get("aptem_id"), row.get("learner_name"))
        ]
        if not rows:
            return JsonResponse({"error": f"no Manual_audit attendance {raw_id}"}, status=404)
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
            "source": "Manual_audit",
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
               {duration_min_sql('a')} AS configured_duration_min, r.status,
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
            {"error": "Could not read Manual_audit activity.", "details": str(error)},
            status=503,
        )
    rows = [
        row for row in rows
        if not is_excluded_learner(row.get("aptem_id"), row.get("learner_name"))
    ]
    if not rows:
        return JsonResponse({"error": f"no Manual_audit activity {raw_id}"}, status=404)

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
        "source": "Manual_audit",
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
    """Return one Manual_audit learner's normalized quiz definition and answers."""
    raw_id = request.GET.get("component_id") or request.GET.get("component")
    plan_ref = str(raw_id or "").startswith("plan:")
    lms_ref = str(raw_id or "").startswith("lms:")
    try:
        aptem_id = _as_int(request.GET.get("aptem_id"), minimum=1)
        if plan_ref:
            group_id = None
            activity_id = None  # resolved from the plan's material_ref below
        elif lms_ref:
            # Bundle pieces reference the catalogue directly (lms:<id>).
            group_id = None
            activity_id = _as_int(str(raw_id)[4:], minimum=1)
            if activity_id is None:
                raise ValueError("invalid lms ref")
        else:
            group_id, activity_id = _parse_activity_ref(raw_id)
    except (TypeError, ValueError):
        return JsonResponse(
            {"error": "aptem_id and component_id are required"},
            status=400,
        )
    if aptem_id is None:
        return JsonResponse(
            {"error": "aptem_id and component_id are required"},
            status=400,
        )
    if is_excluded_learner(aptem_id):
        return JsonResponse({"error": "Learner not found."}, status=404)

    try:
        with _connection().cursor() as cursor:
            if plan_ref:
                activity_id = resolve_plan_material_lms_id(cursor, str(raw_id)[5:])
                if activity_id is None:
                    # Not an LMS-backed material -> nothing quiz-like to show.
                    return JsonResponse({
                        "component_id": str(raw_id),
                        "source_activity_id": None,
                        "aptem_id": aptem_id,
                        "is_quiz": False,
                        "state": "not_quiz",
                        "attempt": None,
                    })
            conditions = ["r.activity_id = %s", "l.aptem_id = %s"]
            params = [activity_id, aptem_id]
            if group_id is not None:
                conditions.append("r.group_id = %s")
                params.append(group_id)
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
                ORDER BY (r.quiz_passed IS TRUE) DESC,
                         r.quiz_attempt_number DESC NULLS LAST, r.group_id
                LIMIT 1
            """, params)
            rows = _dict_rows(cursor)
            if not rows and (plan_ref or lms_ref):
                # A plan member who never had the activity in the LMS still
                # deserves the quiz definition (state: not_attempted) instead
                # of a 404 — the builder's main use case.
                cursor.execute(f"""
                    SELECT NULL AS group_id, a.activity_id, %s AS aptem_id,
                           a.title, a.quiz_id, a.quiz_body, a.quiz_questions,
                           NULL AS quiz_attempted, NULL AS quiz_passed,
                           NULL AS quiz_score, NULL AS quiz_maximum_score,
                           NULL AS quiz_attempt_number, NULL AS quiz_answers
                    FROM {ACTIVITIES} a
                    WHERE a.activity_id = %s
                """, [aptem_id, activity_id])
                rows = _dict_rows(cursor)
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read Manual_audit quiz attempt.", "details": str(error)},
            status=503,
        )
    rows = [
        row for row in rows
        if not is_excluded_learner(row.get("aptem_id"), row.get("learner_name"))
    ]
    if not rows:
        return JsonResponse(
            {"error": "No matching Manual_audit learner activity."},
            status=404,
        )
    if plan_ref:
        component_id = str(raw_id)
    else:
        component_id = (
            _activity_ref(group_id, activity_id)
            if group_id is not None else str(activity_id)
        )
    return JsonResponse(_quiz_attempt_payload(rows[0], component_id))


@require_GET
def attendance_sheet(request: HttpRequest) -> JsonResponse:
    """Roster for one live session: every learner sharing the session key, each
    marked attended/absent. Given any single learner's attendance key (the full
    ``source_key`` or its ``att:`` ref), matches on the key with the leading
    learner id removed, so the whole assigned cohort is returned regardless of
    programme. Reads ``Manual_audit.learner_attendance`` only; writes nothing."""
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
            {"error": "Could not read Manual_audit attendance.", "details": str(error)},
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
