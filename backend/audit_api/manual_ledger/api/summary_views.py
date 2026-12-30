"""Manual ledger read endpoints: one learner's monthly summary and cohort totals.

Moved from audit_api/manual_ledger/api/ledger_views.py unchanged.
"""
from audit_api.last_audit_ledger_views import _as_int, _connection, _dict_rows
from audit_api.learner_audit.infrastructure.monthly_hours import _fetch_monthly_hours
from audit_api.manual_ledger.domain.ledger_rules import (
    _month_label,
    _month_range,
    _num,
    _planned_monthly,
)
from audit_api.manual_ledger.domain.ledger_values import LEDGER_END_MONTH
from audit_api.manual_ledger.infrastructure.ledger_reads import _load_learner
from audit_api.manual_ledger.infrastructure.ledger_tables import MANUAL_ROWS, _ensure_manual_tables
from django.db import DatabaseError
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET


@require_GET
def summary(request: HttpRequest) -> JsonResponse:
    """Original planned hours vs employee-arranged sums, per month."""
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
            _ensure_manual_tables(cursor)
            cursor.execute(
                f"""
                SELECT month,
                       COALESCE(sum(planned_hours), 0) AS planned,
                       COALESCE(sum(actual_hours) FILTER (WHERE accepted), 0) AS actual,
                       COALESCE(sum(actual_hours) FILTER (WHERE NOT accepted), 0) AS not_accepted,
                       count(*) AS row_count
                FROM {MANUAL_ROWS}
                WHERE aptem_id = %s AND deleted_at IS NULL
                GROUP BY month
                """,
                [aptem_id],
            )
            arranged = {row["month"]: row for row in _dict_rows(cursor)}
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read the manual ledger.", "details": str(error)},
            status=503,
        )

    planned_monthly = _planned_monthly(learner)
    # The actual hours the learner's own programme record already holds for each
    # month. Reference only — it is never written into the report; employees use
    # it to see how their arranged claim compares with what the source recorded.
    try:
        recorded_monthly = _fetch_monthly_hours(aptem_id).get("completed") or {}
    except Exception:
        recorded_monthly = {}
    # Continuous month list: the learner's first known month (the start-date
    # month, since the plan begins there) through the fixed ledger end. Months
    # with manual rows outside that window stay visible so no data hides.
    known = set(planned_monthly) | set(arranged)
    programme_start_date = learner.get("programme_start_date")
    if programme_start_date:
        known.add(str(programme_start_date)[:7])
    window_starts = [month for month in known if month <= LEDGER_END_MONTH]
    month_list = (
        _month_range(min(window_starts), LEDGER_END_MONTH)
        if window_starts else [LEDGER_END_MONTH]
    )
    month_list += sorted(month for month in arranged if month > LEDGER_END_MONTH)
    months = []
    # Running totals across the month list: each month carries itself plus every
    # month before it, so an employee can read progress-to-date at a glance.
    recorded_running = 0.0
    arranged_running = 0.0
    for month in month_list:
        row = arranged.get(month)
        recorded_month = recorded_monthly.get(month)
        if recorded_month is not None:
            recorded_running = round(recorded_running + float(recorded_month), 2)
        arranged_running = round(arranged_running + (_num(row["actual"]) if row else 0.0), 2)
        months.append({
            "month": month,
            "label": _month_label(month),
            "original_planned": planned_monthly.get(month),
            # What the source recorded as actual for this month (display only).
            "recorded_actual": recorded_month,
            # …and the same figure accumulated from the first month to this one.
            "recorded_actual_cumulative": recorded_running,
            "arranged_actual_cumulative": arranged_running,
            "arranged_planned": _num(row["planned"]) if row else 0.0,
            # Claimed = accepted rows only; rejected hours are reported apart.
            "arranged_actual": _num(row["actual"]) if row else 0.0,
            "arranged_not_accepted": _num(row["not_accepted"]) if row else 0.0,
            "row_count": int(row["row_count"]) if row else 0,
        })
    return JsonResponse({
        "source": "Learner.learner_journal_rows",
        "ledger_end_month": LEDGER_END_MONTH,
        "aptem_id": aptem_id,
        "learner_id": int(learner["learner_id"]) if learner.get("learner_id") is not None else None,
        "learner_name": learner.get("learner_name"),
        "learner_email": learner.get("learner_email"),
        "programme_name": learner.get("programme_name"),
        "programme_status": learner.get("programme_status"),
        "coach_name": learner.get("coach_name"),
        "coach_email": learner.get("coach_email"),
        "planned_hours_total": _num(learner.get("planned_hours_total")),
        "months": months,
        "arranged_planned_total": round(sum(m["arranged_planned"] for m in months), 2),
        "arranged_actual_total": round(sum(m["arranged_actual"] for m in months), 2),
        # Whole-programme total of the source's own recorded actual hours.
        "recorded_actual_total": round(sum(
            float(m["recorded_actual"]) for m in months if m["recorded_actual"] is not None
        ), 2),
    })


@require_GET
def cohort_totals(request: HttpRequest) -> JsonResponse:
    """Every learner's arranged ledger totals — the SAME accepted-actual sum
    each learner's monthly report shows — so the cohort table and the journal
    can never disagree. Whole cohort in one grouped query, with the per-month
    breakdown the search page's month filter needs.

    Deliberately uncached: employees edit these rows all day, and a stale
    Actual column is worse than a slower one (the query is ~100ms)."""
    try:
        with _connection().cursor() as cursor:
            _ensure_manual_tables(cursor)
            cursor.execute(
                f"""
                SELECT aptem_id, month,
                       COALESCE(sum(planned_hours), 0) AS planned,
                       COALESCE(sum(actual_hours) FILTER (WHERE accepted), 0) AS actual,
                       COALESCE(sum(actual_hours) FILTER (WHERE NOT accepted), 0) AS not_accepted,
                       count(*) AS row_count
                FROM {MANUAL_ROWS}
                WHERE deleted_at IS NULL
                GROUP BY aptem_id, month
                """
            )
            rows = _dict_rows(cursor)
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read the arranged ledger totals.", "details": str(error)},
            status=503,
        )

    by_learner = {}
    for row in rows:
        aptem_id = int(row["aptem_id"])
        entry = by_learner.setdefault(aptem_id, {
            "aptem_id": aptem_id,
            "planned": 0.0, "actual": 0.0, "not_accepted": 0.0, "row_count": 0,
            "months": {},
        })
        month_totals = {
            "planned": _num(row["planned"]),
            "actual": _num(row["actual"]),
            "not_accepted": _num(row["not_accepted"]),
            "row_count": int(row["row_count"]),
        }
        entry["months"][row["month"]] = month_totals
        for field in ("planned", "actual", "not_accepted", "row_count"):
            entry[field] += month_totals[field]
    for entry in by_learner.values():
        for field in ("planned", "actual", "not_accepted"):
            entry[field] = round(entry[field], 2)
    return JsonResponse({
        "source": "Learner.learner_journal_rows",
        "count": len(by_learner),
        "items": list(by_learner.values()),
    })
