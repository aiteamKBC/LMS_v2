"""Shape a stored ledger row, with its documents, for the UI; no I/O.

Moved from audit_api/manual_ledger_views.py unchanged.
"""
from audit_api.last_audit_ledger_views import _activity_category
from audit_api.manual_ledger.domain.ledger_rules import _month_label, _num, _title_date


def _row_payload(
    row, documents=None, *, source_course=None, module=None,
    duration_minutes=None,
):
    activity_date = row.get("activity_date")
    category = row["category"]
    if str(row.get("source_ref") or "").startswith("la:"):
        category = _activity_category({
            "activity_type": category,
            "title": row.get("title"),
        })
    # Surfaced only when it contradicts the stored date: the journal then offers
    # a one-click correction and the employee decides row by row.
    title_date = _title_date(row.get("title"), category)
    if title_date == activity_date:
        title_date = None
    return {
        # Where the activity came from: the LMS group ("course") for content
        # rows, the register module for attendance rows. Listing-only fields —
        # write endpoints return them as null.
        "source_course": source_course,
        "module": module,
        "id": int(row["id"]),
        "aptem_id": int(row["aptem_id"]),
        "learner_id": int(row["learner_id"]) if row.get("learner_id") is not None else None,
        "month": row["month"],
        "month_label": _month_label(row["month"]),
        "category": category,
        "source_ref": row.get("source_ref"),
        "group_id": int(row["group_id"]) if row.get("group_id") is not None else None,
        "activity_id": int(row["activity_id"]) if row.get("activity_id") is not None else None,
        "duration_minutes": _num(
            duration_minutes
            if duration_minutes is not None
            else row.get("configured_duration_min")
        ),
        "title": row["title"],
        "activity_date": activity_date.isoformat() if activity_date else None,
        # The lecture date the title itself names, when it differs from above.
        "title_date": title_date.isoformat() if title_date else None,
        "activity_time": row["activity_time"].strftime("%H:%M") if row.get("activity_time") else None,
        "planned_hours": _num(row.get("planned_hours")) or 0.0,
        "actual_hours": _num(row.get("actual_hours")) or 0.0,
        "timestamp_label": row.get("timestamp_label") or "",
        "completion_note": row.get("completion_note"),
        "accepted": row.get("accepted") is not False,
        "created_by": row.get("created_by"),
        "updated_by": row.get("updated_by"),
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
        "documents": documents or [],
    }
