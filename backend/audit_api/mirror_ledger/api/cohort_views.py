"""The cohort answer of the journal/search pages, served from the cohort cache when it can be.

Moved from audit_api/last_audit_ledger_views.py unchanged.
"""
import time

from audit_api.db_source import cache_scope
from audit_api.last_audit_ledger_views import _json_list
from audit_api.learner_exclusions import is_excluded_learner
from audit_api.mirror_ledger.domain.ledger_values import _hours, _month_number_map
from audit_api.mirror_ledger.infrastructure.mirror_tables import (
    ACTIVITY_RESULTS,
    GROUPS,
    GROUP_LEARNERS,
    LEARNERS,
    LEARNER_ATTENDANCE,
    _COHORT_CACHE_TTL_SECONDS,
    _cohort_cache,
    _connection,
    _dict_rows,
)
from django.db import DatabaseError
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.http import require_GET
from learner_api.aptem_identity import APTEM_IDENTITY_CTES


@require_GET
def cohort(request: HttpRequest) -> JsonResponse:
    """Return Aptem learners, enriched only by their verified LMS match."""
    search = (request.GET.get("search") or "").strip()
    programme = (request.GET.get("programme") or "").strip()
    # Only the unfiltered call is cached: it is the hot path (every journal /
    # search page load) and the only expensive one; filtered calls stay live.
    cacheable = not search and not programme
    cached = _cohort_cache.get(cache_scope())
    if cacheable and cached and cached["expires_at"] > time.monotonic():
        return HttpResponse(cached["body"], content_type="application/json")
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
        WITH {APTEM_IDENTITY_CTES},
        learner_roster AS (
            SELECT l.aptem_id,
                   COALESCE(NULLIF(identity.full_name, ''), l.learner_name) AS learner_name,
                   COALESCE(NULLIF(identity.email, ''), l.learner_email) AS learner_email,
                   COALESCE(NULLIF(identity.programme_name, ''), l.programme_name) AS programme_name,
                   COALESCE(NULLIF(identity.programme_status, ''), l.programme_status) AS programme_status,
                   COALESCE(NULLIF(identity.coach_name, ''), l.coach_name) AS coach_name,
                   COALESCE(NULLIF(identity.coach_email, ''), l.coach_email) AS coach_email,
                   l.declared_lms_id, l.learner_id,
                   CASE WHEN identity.aptem_id IS NOT NULL
                        THEN identity.planned_hours ELSE l.planned_hours_total END AS planned_hours_total,
                   l.planned_hours_monthly
            FROM {LEARNERS} l
            LEFT JOIN aptem_identity identity ON identity.aptem_id=l.aptem_id

            UNION ALL

            SELECT identity.aptem_id,
                   identity.full_name AS learner_name,
                   identity.email AS learner_email,
                   identity.programme_name,
                   identity.programme_status,
                   identity.coach_name,
                   identity.coach_email,
                   NULL::bigint AS declared_lms_id,
                   NULL::bigint AS learner_id,
                   identity.planned_hours AS planned_hours_total,
                   '{{}}'::jsonb AS planned_hours_monthly
            FROM aptem_identity identity
            WHERE identity.aptem_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM {LEARNERS} existing
                  WHERE existing.aptem_id = identity.aptem_id
              )
        ), learner_groups AS (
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
        ), attendance_months AS (
            SELECT aptem_id,
                   jsonb_agg(
                       jsonb_build_object(
                           'month', month, 'label', label, 'planned', 0,
                           'actual', actual, 'not_accepted', 0,
                           'att_actual', actual, 'asg_actual', 0,
                           'media_actual', 0, 'bundle_actual', 0,
                           'unallocated_actual', 0
                       ) ORDER BY month
                   ) AS months
            FROM attendance_month_rows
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
               NULLIF(btrim(l.programme_status), '') AS programme_status,
               NULLIF(btrim(l.coach_name), '') AS coach_name,
               NULLIF(btrim(l.coach_email), '') AS coach_email,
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
               ilr.planned_hours AS ilr_planned_hours,
               -- The preserved learner plan total and
               -- its monthly split) — what the learner's journal reports as the
               -- programme/monthly plan, so both screens quote one number.
               l.planned_hours_total AS aptem_planned_total,
               l.planned_hours_monthly AS aptem_planned_monthly,
               COALESCE(am.months, '[]'::jsonb) AS months
        FROM learner_roster l
        LEFT JOIN learner_groups lg ON lg.learner_id = l.learner_id
        LEFT JOIN result_totals rt ON rt.learner_id = l.learner_id
        LEFT JOIN attendance_totals at ON at.aptem_id = l.aptem_id
        LEFT JOIN attendance_months am ON am.aptem_id = l.aptem_id
        LEFT JOIN ilr_profiles ilr ON ilr.email_key = lower(l.learner_email)
        {where}
        ORDER BY lower(COALESCE(l.learner_name, '')), l.aptem_id
    """
    try:
        with _connection().cursor() as cursor:
            cursor.execute(sql, params)
            rows = _dict_rows(cursor)
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read Last_audit learners.", "details": str(error)},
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
            "learner_name": row["learner_name"] or f"Aptem learner {row['aptem_id']}",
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
            # Aptem's own plan, kept beside the ILR figure rather than replacing
            # it: the cohort table quotes Aptem (matching each learner's
            # journal), while the ILR total stays available for funding views.
            "aptem_planned_total": float(row["aptem_planned_total"]) if row["aptem_planned_total"] is not None else None,
            "aptem_planned_monthly": _month_number_map(row["aptem_planned_monthly"]),
            # Attendance source hours are not the learner's approved OTJ actual
            # total. Keep Actual unavailable until every LMS activity has an
            # explicit mapped duration; do not surface the attendance sum as a
            # misleading programme total.
            "actual_total": _hours(row["lms_mapped_seconds"]) if actual_hours_available else 0.0,
            "not_accepted_total": 0.0,
            "hours_mapped": actual_hours_available,
            "mapped_activity_count": mapped_count,
            "activity_count": int(row["activity_count"]),
            "lms_activity_count": lms_activity_count,
            "attendance_count": int(row["attendance_count"]),
            "completed_count": int(row["completed_count"]),
            "flags": flags,
            "months": _json_list(row["months"]),
        })
    response = JsonResponse({
        "source": "Last_audit",
        "programmes": all_programmes,
        "learners": learners,
    })
    if cacheable:
        _cohort_cache[cache_scope()] = {
            "body": response.content,
            "expires_at": time.monotonic() + _COHORT_CACHE_TTL_SECONDS,
        }
    return response
