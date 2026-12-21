"""Learner audit, audit list and activity stats endpoints.

Moved from audit_api/views.py unchanged; views re-exports every name, so urls,
management commands and patches on audit_api.views keep working.
"""
from audit_api.db_source import resolve
from audit_api.learner_audit.api.access import _error, _has_audit_permission
from audit_api.learner_audit.application.audit_payload import (
    _build_audit_payload,
    _learner_list_detail,
)
from audit_api.learner_audit.domain.activity_values import (
    _activity_sources_for_category,
    _activity_stats_from_results,
    _add_activity_stat,
    _compact_activity,
    _empty_activity_stats,
    _raw_activity_stats,
)
from audit_api.learner_audit.domain.audit_dates import _is_future_date
from audit_api.learner_audit.domain.programme_months import (
    _group_programme_structure_months,
    _programme_structure,
)
from audit_api.learner_audit.domain.value_parsing import _round_hours
from audit_api.learner_audit.infrastructure.assignment_source import _fetch_assignment_items_for_ids
from audit_api.learner_audit.infrastructure.attendance_source import (
    _fetch_kbc_attendance_items_for_ids,
)
from audit_api.learner_audit.infrastructure.audit_tables import (
    AUDIT_SCHEMA,
    _learner_match_select_sql,
    _learner_match_test_filter_sql,
    _require_learner_match,
    _rows_from_cursor,
)
from audit_api.learner_audit.infrastructure.monthly_hours import _fetch_monthly_hours
from audit_api.signoff.infrastructure.signoff_store import _attach_signoffs
from django.db import DatabaseError, connections
from django.http import JsonResponse


def learner_activity_stats(request):
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    if not _has_audit_permission(request):
        return _error("Authentication or audit permission is required.", 403)

    search = (request.GET.get("search") or "").strip()
    include_test = (request.GET.get("includeTest") or request.GET.get("include_test") or "").strip().lower() in {"1", "true", "yes"}
    stats = _empty_activity_stats()

    try:
        with connections[resolve("enrolment")].cursor() as cur:
            _require_learner_match(cur)
            source_sql = f'from "{AUDIT_SCHEMA}".learner_match'
            learner_id_sql = "aptem_id::text"
            name_column = "learner_name"
            programme_column = "programme_structure::jsonb ->> 'programme'"
            test_filter_sql = _learner_match_test_filter_sql()
            where_parts = []
            query_params = []
            if search:
                pattern = f"%{search}%"
                where_parts.append(
                    f"""
                    {learner_id_sql} ilike %s
                    or coalesce({name_column}, '') ilike %s
                    or coalesce({programme_column}, '') ilike %s
                    """
                )
                query_params.extend([pattern, pattern, pattern])
            if not include_test:
                where_parts.append(test_filter_sql)
            where_sql = f"where {' and '.join(f'({part})' for part in where_parts)}" if where_parts else ""
            select_sql = _learner_match_select_sql()
            cur.execute(
                f"""
                select count(*)
                {source_sql}
                {where_sql}
                """,
                query_params,
            )
            learner_count = cur.fetchone()[0]
            cur.execute(
                f"""
                select {select_sql}
                {source_sql}
                {where_sql}
                """,
                query_params,
            )
            rows = _rows_from_cursor(cur)
    except KeyError:
        return _error("The enrolment database connection is not configured.", 500)
    except DatabaseError as exc:
        return _error(f"Database error: {exc}", 502)

    learner_ids = [row.get("Learner_ID") for row in rows]
    attendance_by_learner = _fetch_kbc_attendance_items_for_ids(learner_ids)
    assignments_by_learner = _fetch_assignment_items_for_ids(learner_ids)
    for row in rows:
        learner_key = str(row.get("Learner_ID") or "")
        programme_structure = _programme_structure(row)
        if isinstance(programme_structure, dict):
            months = _group_programme_structure_months(
                programme_structure,
                attendance_by_learner.get(learner_key, []),
                assignments_by_learner.get(learner_key, []),
            )
            for month in months:
                for week in month["weeks"]:
                    for item in week["aptem_items"] + week["lms_items"]:
                        if not _is_future_date(item.get("relevant_date")):
                            _add_activity_stat(stats, _compact_activity(item))
                for item in month["undated_items"]:
                    if not _is_future_date(item.get("relevant_date")):
                        _add_activity_stat(stats, _compact_activity(item))
            continue
        for attendance_item in attendance_by_learner.get(learner_key, []):
            if not _is_future_date(attendance_item.get("relevant_date")):
                _add_activity_stat(stats, _compact_activity(attendance_item))
        for assignment_item in assignments_by_learner.get(learner_key, []):
            if not _is_future_date(assignment_item.get("relevant_date")):
                _add_activity_stat(stats, _compact_activity(assignment_item))
        for activity in _raw_activity_stats(row):
            _add_activity_stat(stats, activity)

    total_activities = sum(bucket["activities"] for bucket in stats.values())
    total_actual_hours = _round_hours(sum(bucket["actualHours"] for bucket in stats.values()))
    total_planned_hours = _round_hours(sum(bucket["plannedHours"] for bucket in stats.values()))
    total_done = sum(bucket["done"] for bucket in stats.values())
    payload = {
        "learners": learner_count,
        "activities": total_activities,
        "actualHours": total_actual_hours,
        "plannedHours": total_planned_hours,
        "done": total_done,
        "categories": stats,
    }
    return JsonResponse(payload)


def learner_audit(request, learner_id):
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    if not _has_audit_permission(request):
        return _error("Authentication or audit permission is required.", 403)

    try:
        with connections[resolve("enrolment")].cursor() as cur:
            _require_learner_match(cur)
            cur.execute(
                f"""
                select {_learner_match_select_sql()}
                from "{AUDIT_SCHEMA}".learner_match
                where aptem_id::text = %s
                """,
                [str(learner_id)],
            )
            rows = _rows_from_cursor(cur)
            if not rows:
                return _error("Learner audit record was not found.", 404)
            row = rows[0]
            monthly_hours = _fetch_monthly_hours(learner_id)
            payload = _build_audit_payload(row, monthly_hours)
            try:
                _attach_signoffs(cur, payload)
            except DatabaseError:
                pass
    except KeyError:
        return _error("The enrolment database connection is not configured.", 500)
    except DatabaseError as exc:
        return _error(f"Database error: {exc}", 502)

    return JsonResponse(payload)


def learner_audit_list(request):
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    if not _has_audit_permission(request):
        return _error("Authentication or audit permission is required.", 403)

    search = (request.GET.get("search") or "").strip()
    include_test = (request.GET.get("includeTest") or request.GET.get("include_test") or "").strip().lower() in {"1", "true", "yes"}
    include_audit = (request.GET.get("includeAudit") or request.GET.get("include_audit") or "").strip().lower() in {"1", "true", "yes"}
    include_activities = (request.GET.get("includeActivities") or request.GET.get("include_activities") or "").strip().lower() in {"1", "true", "yes"}
    activity_category = (request.GET.get("activityCategory") or request.GET.get("activity_category") or "").strip()
    limit_raw = (request.GET.get("limit") or "").strip()
    page_raw = (request.GET.get("page") or "").strip()
    page_size_raw = (request.GET.get("pageSize") or request.GET.get("page_size") or "").strip()
    limit = None
    if limit_raw:
        try:
            limit = max(1, int(limit_raw))
        except ValueError:
            limit = None
    page = 1
    page_size = None
    if page_raw or page_size_raw:
        try:
            page = max(1, int(page_raw or "1"))
        except ValueError:
            page = 1
        try:
            page_size = min(100, max(1, int(page_size_raw or "25")))
        except ValueError:
            page_size = 25
        limit = page_size
    offset = (page - 1) * page_size if page_size else 0
    total_count = None
    try:
        with connections[resolve("enrolment")].cursor() as cur:
            _require_learner_match(cur)
            list_columns_sql = _learner_match_select_sql(include_structure=include_audit or include_activities)
            source_sql = f'from "{AUDIT_SCHEMA}".learner_match'
            name_column = "learner_name"
            programme_column = "programme_structure::jsonb ->> 'programme'"
            learner_id_sql = "aptem_id::text"
            test_filter_sql = _learner_match_test_filter_sql()
            where_parts = []
            query_params = []
            if search:
                pattern = f"%{search}%"
                where_parts.append(
                    f"""
                    {learner_id_sql} ilike %s
                    or coalesce({name_column}, '') ilike %s
                    or coalesce({programme_column}, '') ilike %s
                    """
                )
                query_params.extend([pattern, pattern, pattern])
            if not include_test:
                where_parts.append(test_filter_sql)
            where_sql = f"where {' and '.join(f'({part})' for part in where_parts)}" if where_parts else ""
            if page_size:
                cur.execute(
                    f"""
                    select count(*)
                    {source_sql}
                    {where_sql}
                    """,
                    query_params,
                )
                total_count = cur.fetchone()[0]
            limit_sql = ""
            if limit:
                limit_sql = f"limit {limit}"
                if page_size:
                    limit_sql += f" offset {offset}"
            cur.execute(
                f"""
                select {list_columns_sql}
                {source_sql}
                {where_sql}
                order by coalesce({name_column}, ''), {learner_id_sql}
                {limit_sql}
                """,
                query_params,
            )
            rows = _rows_from_cursor(cur)
    except KeyError:
        return _error("The enrolment database connection is not configured.", 500)
    except DatabaseError as exc:
        return _error(f"Database error: {exc}", 502)

    learner_ids = [row.get("Learner_ID") for row in rows]
    activity_sources = _activity_sources_for_category(activity_category)
    attendance_by_learner = {}
    assignment_by_learner = {}
    if include_activities and "Aptem" in activity_sources:
        attendance_by_learner = _fetch_kbc_attendance_items_for_ids(learner_ids)
    if include_activities and activity_category in {"", "assignment", "assessment", "other"}:
        assignment_by_learner = _fetch_assignment_items_for_ids(learner_ids)
    count = total_count if total_count is not None else len(rows)
    response_page_size = page_size or len(rows)
    results = [
        _learner_list_detail(
            row,
            include_audit,
            include_activities,
            activity_category,
            attendance_by_learner.get(str(row.get("Learner_ID") or ""), []),
            assignment_by_learner.get(str(row.get("Learner_ID") or ""), []),
        )
        for row in rows
    ]
    payload = {
        "count": count,
        "page": page,
        "pageSize": response_page_size,
        "totalPages": ((count + response_page_size - 1) // response_page_size) if response_page_size else 1,
        "results": results,
    }
    if include_activities:
        payload["activityStats"] = _activity_stats_from_results(results, len(results))
    return JsonResponse(payload)
