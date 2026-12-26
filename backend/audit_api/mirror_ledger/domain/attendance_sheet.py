"""The attendance sheet of one live session, every assigned learner.

An attendance ``source_key`` is ``"{aptem_id}_{YYYY-MM-DD}_{lecture_slug}"``.
Dropping the leading learner id leaves the SESSION identity shared by every
learner assigned to that lecture on that date — attended or not. That suffix
is the join key for the "attendance sheet": one row per learner, each marked
attended/absent from ``attendance_value``.

Moved from audit_api/last_audit_ledger_views.py unchanged.
"""
from audit_api.mirror_ledger.domain.ledger_payloads import _attendance_payload


def _session_key(source_key):
    """Return the session identity (``source_key`` minus the leading learner id),
    i.e. ``"{date}_{lecture_slug}"``, or ``None`` if the key is not composite."""
    raw = str(source_key or "").strip()
    if raw.startswith("att:"):
        raw = raw[len("att:"):]
    if "_" not in raw:
        return None
    return raw.split("_", 1)[1]


def _attendance_sheet_payload(rows, session_key):
    """Build the roster response from raw ``learner_attendance`` rows.

    Kept separate from the view (and DB) so it is unit-testable the same way
    ``_attendance_payload`` is. ``rows`` all share one ``session_key``."""
    attendees = [_attendance_payload(row) for row in rows]
    attended = sum(1 for row in rows if row.get("attendance_value") == 1)
    first = rows[0] if rows else {}
    session_date = first.get("attendance_date")
    return {
        "session": {
            "session_key": session_key,
            "date": session_date.isoformat() if session_date else None,
            "lecture_name": first.get("lecture_name") or first.get("module"),
            "module": first.get("module"),
        },
        "items": attendees,
        "total": len(attendees),
        "counts": {
            "assigned": len(attendees),
            "attended": attended,
            "absent": len(attendees) - attended,
        },
        "planned_total": 0.0,
        "actual_total": round(sum(item["actual"] or 0 for item in attendees), 2),
        "limit": len(attendees),
        "offset": 0,
    }
