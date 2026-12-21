"""Validate hours, dates, months, titles, source refs and whole rows sent by the ledger UI; no I/O.

Moved from audit_api/manual_ledger_views.py unchanged.
"""
import datetime
import re

from audit_api.last_audit_ledger_views import _activity_category
from audit_api.manual_ledger.domain.ledger_rules import _completion_note_for_hours, _month_label
from audit_api.manual_ledger.domain.ledger_values import (
    CATEGORIES,
    LEDGER_END_MONTH,
    MONTH_RE,
    PATCHABLE_FIELDS,
)


def _valid_hours(value, field):
    if value in (None, ""):
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a number")
    if number < 0 or number > 50:
        raise ValueError(f"{field} must be between 0 and 50 hours")
    return round(number, 4)


def _valid_date(value):
    if value in (None, ""):
        return None
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError:
        raise ValueError("activity_date must use YYYY-MM-DD format")


def _valid_month(value):
    month = str(value or "").strip()
    if not MONTH_RE.match(month):
        raise ValueError("month must use YYYY-MM format")
    if month > LEDGER_END_MONTH:
        raise ValueError(f"months after {_month_label(LEDGER_END_MONTH)} are closed for editing")
    return month


def _valid_title(value):
    title = str(value or "").strip()
    if not title:
        raise ValueError("title is required")
    return title[:500]


def _parse_source_ref(category, raw):
    """Return ``(source_ref, group_id, activity_id)`` for a new manual row."""
    ref = str(raw or "").strip()
    # A deliberately hand-entered row can use any display category without
    # pretending to point at an LMS/attendance source record.
    if not ref:
        return None, None, None
    if category == "assignment":
        # Auto-imported assignments point back at their Aptem component so the
        # month sync stays idempotent; hand-typed assignments carry no ref.
        if ref.startswith("asg:") and len(ref) > 4:
            return ref, None, None
        raise ValueError("assignment rows are manual and take no source_ref")
    if category == "attendance":
        if not ref.startswith("att:") or len(ref) <= 4:
            raise ValueError("attendance rows need an att:<source_key> reference")
        return ref, None, None
    if category == "reading+quiz" and ref.startswith("rq:"):
        parts = ref.split(":")
        if len(parts) >= 4:
            try:
                return ref, int(parts[1]), int(parts[2])
            except ValueError:
                pass
        raise ValueError("reading+quiz bundle reference must contain a group id and at least two activity ids")
    parts = ref.split(":")
    if ref.startswith("la:") and len(parts) == 3:
        try:
            return ref, int(parts[1]), int(parts[2])
        except ValueError:
            raise ValueError("source_ref must look like la:<group_id>:<activity_id>")
    raise ValueError(f"{category} rows need a la:<group_id>:<activity_id> reference")


def _validate_new_row(item):
    """Validate one create payload; shared by the single POST and the bulk save."""
    month = _valid_month(item.get("month"))
    category = str(item.get("category") or "").strip().lower()
    title = _valid_title(item.get("title"))
    if str(item.get("source_ref") or "").strip().startswith("la:"):
        category = _activity_category({"activity_type": category, "title": title})
    if category not in CATEGORIES:
        raise ValueError(f"category must be one of: {', '.join(sorted(CATEGORIES))}")
    source_ref, group_id, activity_id = _parse_source_ref(category, item.get("source_ref"))
    actual_hours = _valid_hours(item.get("actual_hours"), "actual_hours")
    return {
        "month": month,
        "category": category,
        "source_ref": source_ref,
        "group_id": group_id,
        "activity_id": activity_id,
        "title": title,
        "activity_date": _valid_date(item.get("activity_date")),
        "planned_hours": _valid_hours(item.get("planned_hours"), "planned_hours"),
        "actual_hours": actual_hours,
        "timestamp_label": str(item.get("timestamp_label") or "").strip()[:100],
        # A row added straight from the picker with hours already on it counts
        # as evidenced too — same rule as editing hours onto a saved row.
        "completion_note": _completion_note_for_hours(
            str(item.get("completion_note") or "").strip()[:200] or None, actual_hours,
        ),
        "accepted": item.get("accepted") is not False,
    }


def _validate_patch_values(patch):
    """Whitelist + validate PATCH fields; shared by PATCH and the bulk save."""
    if not isinstance(patch, dict) or not patch:
        raise ValueError("patch (object) is required")
    unknown = set(patch) - PATCHABLE_FIELDS
    if unknown:
        raise ValueError(f"patch cannot change: {', '.join(sorted(unknown))}")
    values = {}
    if "title" in patch:
        values["title"] = _valid_title(patch["title"])
    if "activity_date" in patch:
        values["activity_date"] = _valid_date(patch["activity_date"])
    if "month" in patch:
        values["month"] = _valid_month(patch["month"])
    # month and activity_date stay one pair: a dated row always lives on the
    # month its date belongs to. A date-only patch moves the row there; a
    # month that contradicts its own date is rejected outright.
    if values.get("activity_date") is not None:
        date_month = values["activity_date"].strftime("%Y-%m")
        if "month" in values and values["month"] != date_month:
            raise ValueError("activity_date must fall inside the patched month")
        if "month" not in values:
            values["month"] = _valid_month(date_month)
    if "planned_hours" in patch:
        values["planned_hours"] = _valid_hours(patch["planned_hours"], "planned_hours")
    if "actual_hours" in patch:
        values["actual_hours"] = _valid_hours(patch["actual_hours"], "actual_hours")
    if "timestamp_label" in patch:
        values["timestamp_label"] = str(patch["timestamp_label"] or "").strip()[:100]
    if "accepted" in patch:
        values["accepted"] = bool(patch["accepted"])
    return values


def _safe_filename(name):
    base = str(name or "").strip().replace("\\", "/").split("/")[-1]
    cleaned = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(". ")
    return cleaned[:150] or "upload.bin"
