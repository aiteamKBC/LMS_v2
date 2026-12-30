"""Per-learner hours and profile-date override endpoints.

Moved from manual_audit_api/match_ledger_views.py unchanged.
"""
import json

from django.db import DatabaseError, connections, transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from manual_audit_api.audit_trail import DATE_OVERRIDE_COLUMNS, record, record_hours_override
from manual_audit_api.common import CONN
from manual_audit_api.match_ledger.domain.hours_overrides import (
    _hours_override_period,
    _hours_override_value,
    _learner_hours_payload,
)
from manual_audit_api.match_ledger.domain.profile_dates import (
    _PROFILE_DATE_FIELDS,
    _profile_date_value,
    _profile_dates_payload,
)
from manual_audit_api.match_ledger.infrastructure.hours_store import _ensure_learner_hours_table
from manual_audit_api.match_ledger.infrastructure.overlay_store import _overlay_learner
from manual_audit_api.match_ledger.infrastructure.profile_dates_store import (
    _ensure_profile_dates_table,
)


@csrf_exempt
def learner_hours(request: HttpRequest) -> JsonResponse:
    """GET every override; POST upsert one learner+period; DELETE remove one.

    POST body: {aptem_id, period?, planned_hours?, actual_hours?, updated_by?}.
    A field that is absent keeps its stored value; null/'' clears it. When both
    hours end up cleared the override row is removed (falls back to the
    computed mirror values).
    """
    if request.method == "GET":
        try:
            with connections[CONN].cursor() as cur:
                _ensure_learner_hours_table(cur)
                cur.execute(
                    '''
                    select aptem_id, period, planned_hours, actual_hours,
                           not_accepted_hours, updated_by, updated_at
                    from "Manual_audit".learner_hours_overrides
                    order by aptem_id, period
                    '''
                )
                rows = cur.fetchall()
        except (KeyError, DatabaseError) as error:
            return JsonResponse({"error": "Could not read learner hours overrides.", "details": str(error)}, status=503)
        return JsonResponse({"items": [_learner_hours_payload(row) for row in rows]})

    if request.method not in {"POST", "DELETE"}:
        return JsonResponse({"error": "Method not allowed."}, status=405)

    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    if not isinstance(body, dict):
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    raw_aptem_id = body.get("aptem_id")
    if isinstance(raw_aptem_id, bool):
        return JsonResponse({"error": "aptem_id is required"}, status=400)
    try:
        aptem_id = int(raw_aptem_id)
    except (TypeError, ValueError):
        return JsonResponse({"error": "aptem_id is required"}, status=400)
    if aptem_id <= 0:
        return JsonResponse({"error": "aptem_id is required"}, status=400)
    try:
        period = _hours_override_period(body.get("period"))
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=400)

    if request.method == "DELETE":
        try:
            with connections[CONN].cursor() as cur:
                _ensure_learner_hours_table(cur)
                cur.execute(
                    'delete from "Manual_audit".learner_hours_overrides where aptem_id = %s and period = %s',
                    [aptem_id, period],
                )
        except (KeyError, DatabaseError) as error:
            return JsonResponse({"error": "Could not delete the learner hours override.", "details": str(error)}, status=503)
        return JsonResponse({"ok": True, "aptem_id": aptem_id, "period": period, "deleted": True})

    updated_by = str(body.get("updated_by") or "").strip()[:200] or None
    set_planned = "planned_hours" in body
    set_actual = "actual_hours" in body
    set_not_accepted = "not_accepted_hours" in body
    try:
        planned = _hours_override_value(body.get("planned_hours"), "planned_hours") if set_planned else None
        actual = _hours_override_value(body.get("actual_hours"), "actual_hours") if set_actual else None
        not_accepted = (
            _hours_override_value(body.get("not_accepted_hours"), "not_accepted_hours")
            if set_not_accepted else None
        )
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=400)

    try:
        if _overlay_learner(aptem_id) is None:
            return JsonResponse({"error": "Learner is outside the manual-audit cohort."}, status=404)
        with transaction.atomic(using=CONN):
            with connections[CONN].cursor() as cur:
                _ensure_learner_hours_table(cur)
                # Single-statement merge: a field absent from the body keeps its
                # stored value, so two auditors editing different fields never
                # overwrite each other (no read-modify-write window).
                cur.execute(
                    '''
                    insert into "Manual_audit".learner_hours_overrides as overrides
                        (aptem_id, period, planned_hours, actual_hours, not_accepted_hours, updated_by, updated_at)
                    values (%s, %s, %s, %s, %s, %s, now())
                    on conflict (aptem_id, period) do update set
                        planned_hours = case when %s then excluded.planned_hours else overrides.planned_hours end,
                        actual_hours = case when %s then excluded.actual_hours else overrides.actual_hours end,
                        not_accepted_hours = case when %s then excluded.not_accepted_hours else overrides.not_accepted_hours end,
                        updated_by = excluded.updated_by,
                        updated_at = now()
                    returning aptem_id, period, planned_hours, actual_hours, not_accepted_hours, updated_by, updated_at
                    ''',
                    [aptem_id, period, planned, actual, not_accepted, updated_by,
                     set_planned, set_actual, set_not_accepted],
                )
                row = cur.fetchone()
                if row[2] is None and row[3] is None and row[4] is None:
                    # Everything cleared -> no override left, drop the row.
                    cur.execute(
                        'delete from "Manual_audit".learner_hours_overrides where aptem_id = %s and period = %s',
                        [aptem_id, period],
                    )
                    # Recorded as a deletion rather than as the empty upsert
                    # above: the override is gone, and a trail saying it was set
                    # to nothing would be describing a row that no longer exists.
                    record_hours_override(row, deleted=True)
                else:
                    record_hours_override(row)
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not save the learner hours override.", "details": str(error)}, status=503)
    return JsonResponse(_learner_hours_payload(row))


@csrf_exempt
def learner_profile_dates(request: HttpRequest) -> JsonResponse:
    """POST {aptem_id, start_date?, first_evidence_date?, planned_end_date?}.

    Absent field keeps its stored value; null/'' clears it (falls back to the
    source date). The row is dropped when everything is cleared.
    """
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    if not isinstance(body, dict):
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    raw_aptem_id = body.get("aptem_id")
    if isinstance(raw_aptem_id, bool):
        return JsonResponse({"error": "aptem_id is required"}, status=400)
    try:
        aptem_id = int(raw_aptem_id)
    except (TypeError, ValueError):
        return JsonResponse({"error": "aptem_id is required"}, status=400)
    if aptem_id <= 0:
        return JsonResponse({"error": "aptem_id is required"}, status=400)

    updated_by = str(body.get("updated_by") or "").strip()[:200] or None
    flags, values = [], []
    try:
        for field in _PROFILE_DATE_FIELDS:
            flags.append(field in body)
            values.append(_profile_date_value(body.get(field), field) if field in body else None)
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=400)

    try:
        if _overlay_learner(aptem_id) is None:
            return JsonResponse({"error": "Learner is outside the manual-audit cohort."}, status=404)
        with transaction.atomic(using=CONN):
            with connections[CONN].cursor() as cur:
                _ensure_profile_dates_table(cur)
                cur.execute(
                    '''
                    insert into "Manual_audit".learner_profile_date_overrides as overrides
                        (aptem_id, start_date, first_evidence_date, planned_end_date, updated_by, updated_at)
                    values (%s, %s, %s, %s, %s, now())
                    on conflict (aptem_id) do update set
                        start_date = case when %s then excluded.start_date else overrides.start_date end,
                        first_evidence_date = case when %s then excluded.first_evidence_date else overrides.first_evidence_date end,
                        planned_end_date = case when %s then excluded.planned_end_date else overrides.planned_end_date end,
                        updated_by = excluded.updated_by,
                        updated_at = now()
                    returning aptem_id, start_date, first_evidence_date, planned_end_date, updated_by, updated_at
                    ''',
                    [aptem_id, *values, updated_by, *flags],
                )
                row = cur.fetchone()
                if row[1] is None and row[2] is None and row[3] is None:
                    cur.execute(
                        'delete from "Manual_audit".learner_profile_date_overrides where aptem_id = %s',
                        [aptem_id],
                    )
                    record('manual_learner_profile_date_overrides',
                           DATE_OVERRIDE_COLUMNS, row, deleted=True)
                else:
                    # These dates decide which month a learner's evidence counts
                    # in, so who moved them is exactly what an audit is asked.
                    record('manual_learner_profile_date_overrides',
                           DATE_OVERRIDE_COLUMNS, row)
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not save the profile dates.", "details": str(error)}, status=503)
    return JsonResponse(_profile_dates_payload(row))
