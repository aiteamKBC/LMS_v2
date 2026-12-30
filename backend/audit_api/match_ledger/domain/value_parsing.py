"""Numbers, dates, clock times, periods, KSB labels and training-plan rows parsed from programme_structure; no I/O.

Moved from audit_api/learner_match_ledger_views.py unchanged.
"""
import copy
import datetime
import json
import re


def _to_float(value):
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _iso_date(value):
    """Pull a ``YYYY-MM-DD`` string out of the many timestamp formats used in
    the JSON (``2024-11-17 19:04:59``, ``2024-10-01T00:00:00+01:00``,
    ``2024-10-01``). Returns None when nothing date-like is present."""
    if not value:
        return None
    match = re.search(r"(\d{4})-(\d{2})-(\d{2})", str(value))
    return match.group(0) if match else None


def _period_of(iso_date):
    return iso_date[:7] if iso_date else None


def _training_plan_from_audit(raw_plan):
    """Normalise the deployed ``Audit.learner_match.aptem_training_plan``."""
    if isinstance(raw_plan, str):
        try:
            raw_plan = json.loads(raw_plan)
        except ValueError:
            raw_plan = []
    if not isinstance(raw_plan, list):
        raw_plan = []

    # Keep a lossless copy as part of the API contract.  The structured fields
    # below drive the current profile UI, while ``raw`` guarantees that a new
    # Aptem field is not silently discarded before the frontend knows how to
    # present it.
    source_plan = copy.deepcopy(raw_plan)
    months = []
    total = 0
    completed = 0
    for month in raw_plan:
        if not isinstance(month, dict):
            continue
        modules = []
        for item in month.get("modules") or []:
            if not isinstance(item, dict):
                continue
            component = item.get("components") if isinstance(item.get("components"), dict) else {}
            status = component.get("status") or "Unknown"
            total += 1
            if str(status).strip().lower() == "completed":
                completed += 1
            modules.append({
                "name": item.get("module") or "Untitled module",
                "type": component.get("type") or "",
                "status": status,
                "components": copy.deepcopy(component),
                "raw": copy.deepcopy(item),
            })
        months.append({
            "month": month.get("month") or "",
            "date": _iso_date(month.get("date")),
            "modules": modules,
            "raw": copy.deepcopy(month),
        })

    return {
        "total_modules": total,
        "completed_modules": completed,
        "months": months,
        "raw": source_plan,
    }


def _clock(value):
    """Pull the ``HH:MM:SS`` clock time out of a timestamp string
    (``2024-11-17 19:04:59``, ``2024-11-17T19:04:59+01:00``), keeping the
    seconds so the ledger shows the exact stamp, not a minute-rounded one. The
    seconds group is optional so a bare ``HH:MM`` value still matches. Anchored
    on the ``T``/space separator so a bare date — or a ``+01:00`` offset — never
    matches. Returns None when there's no time-of-day part."""
    if not value:
        return None
    match = re.search(r"[T ](\d{2}:\d{2}(?::\d{2})?)", str(value))
    return match.group(1) if match else None


def _stamp_parts(value):
    """``(YYYY-MM-DD, HH:MM)`` for a timestamp, or None if either half is
    missing. Ordering these tuples orders the timestamps themselves."""
    date, clock = _iso_date(value), _clock(value)
    return (date, clock) if date and clock else None


def _time_from_to(started_at, completed_at):
    """The ledger's "Timestamp" column: when the learner started and finished,
    e.g. ``19:04 – 19:26``. Falls back to whichever single end we have; None
    when neither timestamp carries a time-of-day."""
    start = _clock(started_at)
    end = _clock(completed_at)
    if start and end:
        return f"{start} – {end}"
    if start:
        return f"{start} – …"
    if end:
        return f"… – {end}"
    return None


def _lms_category(activity):
    """Human-facing category for an LMS activity row. Quizzes have no
    material_type, so fall back to the component kind."""
    material = (activity.get("material_type") or "").strip()
    if material:
        return material
    kind = (activity.get("component_kind") or "").strip()
    return kind or "lesson"


# The full names behind the K/S/B single-letter KSB groups, for display.
_KSB_TYPE_LABELS = {"K": "Knowledge", "S": "Skill", "B": "Behaviour"}


def _completion_records(item):
    """Clean an activity's per-completion history (each start/finish + time)."""
    records = []
    for record in item.get("completion_records") or []:
        if not isinstance(record, dict):
            continue
        records.append({
            "record_id": record.get("record_id"),
            "started_at": record.get("started_at"),
            "completed_at": record.get("completed_at"),
            "time_spent_seconds": record.get("time_spent_seconds"),
            "time_spent_formatted": record.get("time_spent_formatted"),
        })
    return records


def _normalize_ksbs(ksbs):
    """Flatten the ``{"K": [...], "S": [...], "B": [...]}`` KSB block that now
    lives on every activity in programme_structure into a single ordered list of
    ``{code, type, type_label, description, reason}`` dicts (Knowledge, then
    Skill, then Behaviour). Returns ``[]`` when no KSBs are present."""
    if not isinstance(ksbs, dict):
        return []
    result = []
    for group in ("K", "S", "B"):
        items = ksbs.get(group)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            code = (item.get("code") or "").strip()
            if not code:
                continue
            group_letter = (item.get("type") or group or "").strip().upper()[:1] or group
            result.append({
                "code": code,
                "type": group_letter,
                "type_label": _KSB_TYPE_LABELS.get(group_letter, group_letter),
                "description": (item.get("description") or "").strip() or None,
                "reason": (item.get("reason") or "").strip() or None,
            })
    return result


def _period_label(value):
    try:
        return datetime.datetime.strptime(value, "%Y-%m").strftime("%B %Y")
    except ValueError:
        return value
