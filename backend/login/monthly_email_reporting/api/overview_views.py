"""The report overview endpoint.

Moved from login/monthly_email_analytics.py unchanged.
"""
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from login.models import ROLE_ADMIN
from login.monthly_email_reporting.api.responses import _guarded
from login.monthly_email_reporting.domain.report_rules import (
    _iso,
    _month_key,
    campaign_status,
    parse_month,
    shape_metrics,
)
from login.monthly_email_reporting.infrastructure.read_only_access import (
    _fetch_all,
    _fetch_one,
    read_only_cursor,
)
from login.monthly_email_reporting.infrastructure.report_queries import (
    DELIVERY_SOURCE_SQL,
    METRICS_SELECT_SQL,
    _filter_options,
    _where,
    delivery_filters,
)
from login.permissions import require_role


@require_GET
@never_cache
@require_role(ROLE_ADMIN)
@_guarded
def overview(request):
    """Headline figures, trend, funnel and programme comparison for one month."""
    query = request.GET
    requested = parse_month(query.get("month"))
    segment_conditions, segment_params = delivery_filters(query, include_month=False, include_row_filters=False)
    segment_where = _where(segment_conditions)

    with read_only_cursor() as cursor:
        months = [
            row["campaign_month"]
            for row in _fetch_all(
                cursor,
                "SELECT DISTINCT campaign_month FROM automation.monthly_learner_email_log ORDER BY campaign_month DESC",
            )
        ]
        month = requested or (months[0] if months else None)
        batches = {
            row["campaign_month"]: row["created_at"]
            for row in _fetch_all(
                cursor,
                "SELECT campaign_month, created_at FROM automation.monthly_learner_email_log WHERE record_type = 'batch'",
            )
        }
        trend_rows = _fetch_all(
            cursor,
            f"SELECT campaign_month, {METRICS_SELECT_SQL} FROM ({DELIVERY_SOURCE_SQL}) d {segment_where} "
            "GROUP BY campaign_month ORDER BY campaign_month",
            segment_params,
        )
        selected = {}
        programmes = []
        if month:
            month_where = _where(segment_conditions + ["campaign_month = %s"])
            month_params = segment_params + [month]
            selected = _fetch_one(
                cursor,
                f"SELECT {METRICS_SELECT_SQL} FROM ({DELIVERY_SOURCE_SQL}) d {month_where}",
                month_params,
            )
            programmes = _fetch_all(
                cursor,
                f"""SELECT
                      CASE WHEN learner_id IS NULL THEN '__unmapped__' ELSE coalesce(programme_id, '__none__') END AS programme_key,
                      max(programme_name) AS programme_name,
                      {METRICS_SELECT_SQL}
                    FROM ({DELIVERY_SOURCE_SQL}) d {month_where}
                    GROUP BY 1 ORDER BY count(*) DESC, 1""",
                month_params,
            )
        unsubscribe_totals = _fetch_one(
            cursor,
            "SELECT count(*) AS total, max(unsubscribed_at) AS latest FROM automation.monthly_learner_email_unsubscribes",
        )
        options = _filter_options(cursor)

    metrics = shape_metrics(selected) if month else None
    month_has_batch = bool(month and month in batches)
    status = campaign_status(selected or {}, batch_initialised=month_has_batch) if month else "no_data"

    trends = []
    for row in trend_rows:
        shaped = shape_metrics(row)
        trends.append({
            "month": _month_key(row["campaign_month"]),
            "recipients": shaped["recipients"],
            "sent": shaped["sent"],
            "failed": shaped["failed"],
            "retryScheduled": shaped["retryScheduled"],
            "uncertain": shaped["uncertain"],
            "sendSuccessRate": shaped["sendSuccessRate"],
            "trackingState": shaped["trackingState"],
            "trackedSent": shaped["trackedSent"],
            "uniqueOpened": shaped["uniqueOpened"],
            "uniqueOpenRate": shaped["uniqueOpenRate"],
        })

    programme_rows = []
    for row in programmes:
        shaped = shape_metrics(row)
        key = row["programme_key"]
        programme_rows.append({
            "key": key,
            "name": (
                "Unmapped historical delivery" if key == "__unmapped__"
                else "No current programme" if key == "__none__"
                else row["programme_name"] or key
            ),
            "recipients": shaped["recipients"],
            "sent": shaped["sent"],
            "sendSuccessRate": shaped["sendSuccessRate"],
            "trackedSent": shaped["trackedSent"],
            "uniqueOpened": shaped["uniqueOpened"],
            "uniqueOpenRate": shaped["uniqueOpenRate"],
        })

    funnel = None
    if metrics:
        funnel = [
            {"key": "recipients", "label": "Campaign recipients", "value": metrics["recipients"]},
            {"key": "accepted", "label": "Accepted by Gmail", "value": metrics["sent"]},
            {"key": "tracked", "label": "Tracked sent emails", "value": metrics["trackedSent"]},
            {"key": "opened", "label": "Opened (≥1 recorded open)", "value": metrics["uniqueOpened"]},
        ]

    data_updated = [
        value for value in (
            selected.get("last_updated_at") if selected else None,
            selected.get("last_opened_at") if selected else None,
            unsubscribe_totals.get("latest"),
        ) if value is not None
    ]
    return JsonResponse({
        "months": [_month_key(m) for m in months],
        "month": _month_key(month),
        "campaignStatus": status,
        "batchInitialisedAt": _iso(batches.get(month)) if month_has_batch else None,
        "metrics": metrics,
        # Every retained unsubscribe record (records, not people: one person
        # can hold more than one). Not narrowed by the month or any filter.
        "currentUnsubscribes": int(unsubscribe_totals.get("total") or 0),
        "trends": trends,
        "funnel": funnel,
        "programmes": programme_rows,
        "filterOptions": options,
        "dataUpdatedAt": _iso(max(data_updated)) if data_updated else None,
        "generatedAt": timezone.now().isoformat(),
    })
