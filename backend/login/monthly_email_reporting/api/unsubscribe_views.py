"""Unsubscribe rows and their CSV export.

Moved from login/monthly_email_analytics.py unchanged.
"""
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from login.models import ROLE_ADMIN
from login.monthly_email_reporting.api.responses import _csv_response, _guarded, _too_large
from login.monthly_email_reporting.domain.csv_rules import _local
from login.monthly_email_reporting.domain.report_rules import EXPORT_MAX_ROWS, _iso, paging
from login.monthly_email_reporting.infrastructure.read_only_access import (
    _fetch_all,
    _fetch_one,
    read_only_cursor,
)
from login.monthly_email_reporting.infrastructure.report_queries import (
    UNSUBSCRIBE_SORTS,
    UNSUBSCRIBE_SOURCE_SQL,
    _ordering,
    _where,
    unsubscribe_filters,
)
from login.permissions import require_role


def _unsubscribe_json(row):
    return {
        "learnerId": row["learner_id"],
        "learnerName": row["learner_name"],
        "identitySource": row["identity_source"],
        "email": row["email"],
        "unsubscribedAt": _iso(row["unsubscribed_at"]),
        "programme": {"id": row["programme_id"], "name": row["programme_name"]} if row["programme_id"] else None,
        "cohort": {"id": row["cohort_id"], "name": row["cohort_name"]} if row["cohort_id"] else None,
        "learnerType": row["learner_type"],
    }


def _unsubscribe_rows(cursor, request, *, limit=None, offset=None):
    conditions, params = unsubscribe_filters(request.GET)
    where = _where(conditions)
    order = _ordering(request.GET, UNSUBSCRIBE_SORTS, "unsubscribedAt", "desc")
    count = _fetch_one(cursor, f"SELECT count(*) AS n FROM ({UNSUBSCRIBE_SOURCE_SQL}) u {where}", params)["n"]
    sql = f"SELECT * FROM ({UNSUBSCRIBE_SOURCE_SQL}) u {where} ORDER BY {order}, email ASC"
    row_params = list(params)
    if limit is not None:
        sql += " LIMIT %s OFFSET %s"
        row_params += [limit, offset or 0]
    return count, _fetch_all(cursor, sql, row_params)


@require_GET
@never_cache
@require_role(ROLE_ADMIN)
@_guarded
def unsubscribes(request):
    page, size = paging(request)
    # The trend ignores the month filter and search (the month *is* its axis)
    # but honours the segment filters, so it describes the same population.
    trend_conditions, trend_params = unsubscribe_filters(request.GET, include_month=False, include_search=False)
    trend_where = _where(trend_conditions)
    with read_only_cursor() as cursor:
        count, rows = _unsubscribe_rows(cursor, request, limit=size, offset=(page - 1) * size)
        trend = _fetch_all(
            cursor,
            f"SELECT unsubscribed_month AS month, count(*) AS n FROM ({UNSUBSCRIBE_SOURCE_SQL}) u {trend_where} "
            "GROUP BY 1 ORDER BY 1",
            trend_params,
        )
        totals = _fetch_one(
            cursor,
            f"SELECT count(*) AS total, count(*) FILTER (WHERE learner_id IS NULL) AS unmapped "
            f"FROM ({UNSUBSCRIBE_SOURCE_SQL}) u",
        )
    return JsonResponse({
        "count": count,
        "page": page,
        "pageSize": size,
        "totalCurrent": int(totals.get("total") or 0),
        "unmappedCurrent": int(totals.get("unmapped") or 0),
        "trend": [{"month": row["month"], "count": int(row["n"])} for row in trend],
        "results": [_unsubscribe_json(row) for row in rows],
        "generatedAt": timezone.now().isoformat(),
    })


@require_GET
@never_cache
@require_role(ROLE_ADMIN)
@_guarded
def unsubscribes_export(request):
    with read_only_cursor() as cursor:
        count, rows = _unsubscribe_rows(cursor, request, limit=EXPORT_MAX_ROWS + 1, offset=0)
    if count > EXPORT_MAX_ROWS or len(rows) > EXPORT_MAX_ROWS:
        return _too_large(max(count, len(rows)))
    header = [
        "Learner name", "Canonical learner ID", "Identity source", "Unsubscribed email",
        "Unsubscribed at (Europe/London)", "Current programme", "Current cohort", "Current learner type",
    ]
    body = [[
        row["learner_name"] or ("Unmapped historical identity" if row["learner_id"] is None else ""),
        row["learner_id"],
        row["identity_source"],
        row["email"],
        _local(row["unsubscribed_at"]),
        row["programme_name"] or row["programme_id"],
        row["cohort_name"] or row["cohort_id"],
        row["learner_type"],
    ] for row in rows]
    return _csv_response("monthly-learner-email-unsubscribes-current.csv", header, body)
