"""Validate months, dates, hours, ids, KSBs, activities and progress patches sent to the plan endpoints; no I/O.

Moved from manual_audit_api/plan_views.py unchanged.
"""
import datetime
import json
import math
import re

from manual_audit_api.common import normalize_lms_category
from manual_audit_api.plan_tables import PLAN_CATEGORIES


_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _month_or_none(value, field):
    month = str(value or "").strip()
    if not month:
        return None
    if not _MONTH_RE.match(month):
        raise ValueError(f"{field} must be YYYY-MM")
    return month


def _date_or_none(value, field):
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return datetime.date.fromisoformat(raw)
    except ValueError:
        raise ValueError(f"{field} must be YYYY-MM-DD")


def _hours(value, field, default=None):
    """Per-activity hours: finite, 0..50 (the ledger wire-contract range)."""
    if value in (None, ""):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a number")
    if not math.isfinite(number):
        raise ValueError(f"{field} must be a finite number")
    if number < 0 or number > 50:
        raise ValueError(f"{field} must be between 0 and 50 hours")
    return round(number, 4)


def _int_or_none(value):
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _ksbs_or_none(value):
    """Accept {K:[{code,description}],S:[...],B:[...]} (lists trimmed)."""
    if not isinstance(value, dict):
        return None
    out = {}
    for bucket in ("K", "S", "B"):
        items = value.get(bucket) or []
        clean = []
        if isinstance(items, list):
            for item in items[:100]:
                if not isinstance(item, dict):
                    continue
                code = str(item.get("code") or "").strip()[:20]
                if not code:
                    continue
                clean.append({
                    "code": code,
                    "description": str(item.get("description") or "").strip()[:2000] or None,
                })
        out[bucket] = clean
    return out


def _month_label(month):
    try:
        return datetime.datetime.strptime(month, "%Y-%m").strftime("%B %Y")
    except ValueError:
        return month


def _add_months(month, offset):
    year, month_no = (int(part) for part in month.split("-"))
    total = year * 12 + (month_no - 1) + offset
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _json_or_none(value):
    """jsonb may surface as list/dict or str depending on the adapter."""
    if isinstance(value, (list, dict)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return None


def _validate_activity_input(item):
    if not isinstance(item, dict):
        raise ValueError("each activity must be an object")
    category = str(item.get("category") or "").strip().lower()
    title = str(item.get("title") or "").strip()
    if not title:
        raise ValueError("title is required")
    if len(title) > 500:
        raise ValueError("title must be at most 500 characters")
    material_ref = str(item.get("material_ref") or "").strip()[:500] or None
    if material_ref and material_ref.startswith("lms:"):
        category = normalize_lms_category(category, title)
    if category not in PLAN_CATEGORIES:
        raise ValueError(f"category must be one of: {', '.join(PLAN_CATEGORIES)}")
    month_index = _int_or_none(item.get("month_index"))
    if not month_index or month_index < 1 or month_index > 60:
        raise ValueError("month_index must be 1..60")
    week_slot = _int_or_none(item.get("week_slot")) or 1
    if week_slot < 1 or week_slot > 4:
        raise ValueError("week_slot must be 1..4")
    # Reading+Quiz of one week plan as ONE row with ONE shared hours figure:
    # the bundled materials ride along as [{ref: 'lms:<id>', title}].
    bundle_refs = item.get("bundle_refs")
    if bundle_refs is not None:
        if not isinstance(bundle_refs, list) or len(bundle_refs) > 200:
            raise ValueError("bundle_refs must be a list of at most 200 items")
        cleaned = []
        for entry in bundle_refs:
            if not isinstance(entry, dict):
                raise ValueError("each bundle item must be an object")
            ref = str(entry.get("ref") or "").strip()
            if not re.fullmatch(r"lms:\d+", ref):
                raise ValueError("bundle item refs must look like lms:<id>")
            cleaned.append({"ref": ref, "title": str(entry.get("title") or "").strip()[:500]})
        bundle_refs = cleaned or None

    return {
        "category": category,
        "title": title,
        "subtitle": str(item.get("subtitle") or "").strip()[:2000] or None,
        "month_index": month_index,
        "week_slot": week_slot,
        "material_ref": material_ref,
        "planned_hours": _hours(item.get("planned_hours"), "planned_hours", default=0.0),
        "planned_date": _date_or_none(item.get("planned_date"), "planned_date"),
        "ksbs": _ksbs_or_none(item.get("ksbs")),
        "bundle_refs": bundle_refs,
    }


_PROGRESS_STATUSES = {"not_started", "in_progress", "completed", "not_accepted"}


def _validate_progress_patch(patch):
    if not isinstance(patch, dict) or not patch:
        raise ValueError("patch object is required")
    out = {}
    if "status" in patch:
        status = str(patch.get("status") or "").strip()
        if status not in _PROGRESS_STATUSES:
            raise ValueError(f"status must be one of: {', '.join(sorted(_PROGRESS_STATUSES))}")
        out["status"] = status
    if "completion_date" in patch:
        date = _date_or_none(patch.get("completion_date"), "completion_date")
        out["completion_date"] = date
    if "actual_hours" in patch:
        out["actual_hours"] = _hours(patch.get("actual_hours"), "actual_hours")
    if "attendance_status" in patch:
        value = str(patch.get("attendance_status") or "").strip().lower() or None
        if value not in {None, "attended", "absent", "makeup"}:
            raise ValueError("attendance_status must be attended, absent, or makeup")
        out["attendance_status"] = value
    # Tri-state flags may be null; the NOT NULL bookkeeping booleans coerce
    # null to False so bad input can never turn into a 503 at insert time.
    for flag in ("quiz_attempted", "quiz_passed", "reading_viewed"):
        if flag in patch:
            out[flag] = bool(patch.get(flag)) if patch.get(flag) is not None else None
    for flag in ("suggestion_accepted", "rejected"):
        if flag in patch:
            out[flag] = bool(patch.get(flag))
    if "note" in patch:
        out["note"] = str(patch.get("note") or "").strip()[:5000] or None
    if "evidence_ref" in patch:
        out["evidence_ref"] = str(patch.get("evidence_ref") or "").strip()[:500] or None
    for stamp in ("timestamp_from", "timestamp_to"):
        if stamp in patch:
            raw = str(patch.get(stamp) or "").strip()
            if not raw:
                out[stamp] = None
            else:
                try:
                    parsed = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
                except ValueError:
                    raise ValueError(f"{stamp} must be an ISO timestamp")
                # Normalise naive input to UTC so mixed naive/aware bounds can
                # always be compared (and stored consistently).
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=datetime.timezone.utc)
                out[stamp] = parsed
    if out.get("timestamp_from") and out.get("timestamp_to") and out["timestamp_to"] < out["timestamp_from"]:
        raise ValueError("timestamp_to must be after timestamp_from")
    return out


def _tp_status_bucket(status):
    """Fold Aptem's free-text module status into a countable bucket."""
    text = str(status or "").strip().lower()
    if text == "completed":
        return "completed"
    if "progress" in text:
        return "in_progress"
    if text in ("not started", "notstarted", ""):
        return "not_started"
    return "other"
