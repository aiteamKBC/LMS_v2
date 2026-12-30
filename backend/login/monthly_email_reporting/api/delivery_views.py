"""Delivery rows and their CSV export.

Moved from login/monthly_email_analytics.py unchanged.
"""
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from login.models import ROLE_ADMIN
from login.monthly_email_reporting.api.responses import _csv_response, _guarded, _too_large
from login.monthly_email_reporting.domain.csv_rules import OPEN_STATE_LABELS, OUTCOME_LABELS, _local
from login.monthly_email_reporting.domain.report_rules import (
    EXPORT_MAX_ROWS,
    _iso,
    _month_key,
    paging,
    parse_month,
)
from login.monthly_email_reporting.infrastructure.read_only_access import (
    _fetch_all,
    _fetch_one,
    read_only_cursor,
)
from login.monthly_email_reporting.infrastructure.report_queries import (
    DELIVERY_SORTS,
    DELIVERY_SOURCE_SQL,
    _ordering,
    _where,
    delivery_filters,
)
from login.permissions import require_role


def _delivery_json(row):
    tracked = row["open_state"] in ("opened", "not_opened")
    return {
        "deliveryId": row["delivery_id"],
        "campaignMonth": _month_key(row["campaign_month"]),
        "learnerId": row["learner_id"],
        "learnerName": row["learner_name"],
        "identitySource": row["identity_source"],
        "recipientEmail": row["recipient_email"],
        "programme": {"id": row["programme_id"], "name": row["programme_name"]} if row["programme_id"] else None,
        "cohort": {"id": row["cohort_id"], "name": row["cohort_name"]} if row["cohort_id"] else None,
        "learnerType": row["learner_type"],
        "status": row["status"],
        "outcome": row["outcome"],
        "nextAttemptAt": _iso(row["next_attempt_at"]) if row["outcome"] == "retry_scheduled" else None,
        "sentAt": _iso(row["sent_at"]),
        "attemptCount": row["attempt_count"],
        "openState": row["open_state"],
        "firstOpenedAt": _iso(row["first_opened_at"]) if tracked else None,
        "lastOpenedAt": _iso(row["last_opened_at"]) if tracked else None,
        "openCount": int(row["open_count"]) if tracked else None,
        "currentlyUnsubscribed": bool(row["currently_unsubscribed"]),
    }


def _delivery_rows(cursor, request, *, limit=None, offset=None):
    conditions, params = delivery_filters(request.GET)
    where = _where(conditions)
    order = _ordering(request.GET, DELIVERY_SORTS, "sentAt", "desc")
    count = _fetch_one(cursor, f"SELECT count(*) AS n FROM ({DELIVERY_SOURCE_SQL}) d {where}", params)["n"]
    sql = f"SELECT * FROM ({DELIVERY_SOURCE_SQL}) d {where} ORDER BY {order}, delivery_id DESC"
    row_params = list(params)
    if limit is not None:
        sql += " LIMIT %s OFFSET %s"
        row_params += [limit, offset or 0]
    return count, _fetch_all(cursor, sql, row_params)


@require_GET
@never_cache
@require_role(ROLE_ADMIN)
@_guarded
def deliveries(request):
    page, size = paging(request)
    with read_only_cursor() as cursor:
        count, rows = _delivery_rows(cursor, request, limit=size, offset=(page - 1) * size)
    return JsonResponse({
        "count": count,
        "page": page,
        "pageSize": size,
        "results": [_delivery_json(row) for row in rows],
        "generatedAt": timezone.now().isoformat(),
    })


@require_GET
@never_cache
@require_role(ROLE_ADMIN)
@_guarded
def deliveries_export(request):
    with read_only_cursor() as cursor:
        count, rows = _delivery_rows(cursor, request, limit=EXPORT_MAX_ROWS + 1, offset=0)
    # Count and rows share one snapshot; checking both still guarantees that a
    # file is never silently cut short.
    if count > EXPORT_MAX_ROWS or len(rows) > EXPORT_MAX_ROWS:
        return _too_large(max(count, len(rows)))
    month = parse_month(request.GET.get("month"))
    header = [
        "Campaign month", "Learner name", "Canonical learner ID", "Identity source",
        "Historical recipient email", "Current programme", "Current cohort", "Current learner type",
        "Delivery outcome", "Next retry (Europe/London)", "Sent at (Europe/London)", "Attempts", "Open tracking",
        "First recorded open (Europe/London)", "Last recorded open (Europe/London)",
        "Total recorded opens", "Currently unsubscribed (historical address or learner ID)",
    ]
    body = []
    for row in rows:
        tracked = row["open_state"] in ("opened", "not_opened")
        body.append([
            _month_key(row["campaign_month"]),
            row["learner_name"] or ("Unmapped historical delivery" if row["learner_id"] is None else ""),
            row["learner_id"],
            row["identity_source"],
            row["recipient_email"],
            row["programme_name"] or row["programme_id"],
            row["cohort_name"] or row["cohort_id"],
            row["learner_type"],
            OUTCOME_LABELS.get(row["outcome"], row["outcome"]),
            _local(row["next_attempt_at"]) if row["outcome"] == "retry_scheduled" else "",
            _local(row["sent_at"]),
            row["attempt_count"],
            OPEN_STATE_LABELS[row["open_state"]],
            _local(row["first_opened_at"]) if tracked else "",
            _local(row["last_opened_at"]) if tracked else "",
            row["open_count"] if tracked else "",
            bool(row["currently_unsubscribed"]),
        ])
    suffix = month.strftime("%Y-%m") if month else "all-months"
    return _csv_response(f"monthly-learner-email-deliveries-{suffix}.csv", header, body)
