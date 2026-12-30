"""Dates, months and weeks the audit groups by, and today's date; no I/O.

Moved from audit_api/views.py unchanged.
"""
import datetime
import re

from audit_api.learner_audit.domain.value_parsing import _text, _warning


def _date(value):
    normalized = _text(value)
    if not normalized:
        return None
    for parser in (
        lambda v: datetime.datetime.fromisoformat(v.replace("Z", "+00:00")),
        lambda v: datetime.datetime.strptime(v, "%Y-%m-%d %H:%M:%S"),
        lambda v: datetime.datetime.strptime(v, "%Y-%m-%d"),
        lambda v: datetime.datetime.strptime(v, "%d/%m/%Y"),
    ):
        try:
            return parser(normalized).date()
        except ValueError:
            continue
    return None


def _date_iso(value):
    parsed = _date(value)
    return parsed.isoformat() if parsed else None


def _month_key(date_value):
    normalized = _text(date_value)
    if re.match(r"^\d{4}-\d{2}$", normalized):
        return normalized
    parsed = _date(date_value)
    return parsed.strftime("%Y-%m") if parsed else None


def _month_label(month_key):
    try:
        parsed = datetime.datetime.strptime(month_key, "%Y-%m")
    except ValueError:
        return "Undated / Needs Review"
    return parsed.strftime("%B %Y")


def _today():
    return datetime.date.today()


def _is_future_date(date_value, today=None):
    parsed = _date(date_value)
    return bool(parsed and parsed > (today or _today()))


def _week_key(date_value):
    parsed = _date(date_value)
    if not parsed:
        return None
    day_bucket = ((parsed.day - 1) // 7) * 7 + 1
    start = parsed.replace(day=day_bucket)
    end = min(start + datetime.timedelta(days=6), _last_day_of_month(parsed))
    return start.isoformat(), start.isoformat(), end.isoformat(), f"{start.day}-{end.day} {start.strftime('%b')}"


def _last_day_of_month(value):
    if value.month == 12:
        return value.replace(day=31)
    return value.replace(month=value.month + 1, day=1) - datetime.timedelta(days=1)


def _relevant_date(source, row, warnings, path):
    completion_keys = (
        "completed_at",
        "completed_date",
        "completion_date",
        "Course Completed At",
        "Latest Quiz Submitted At",
        "submitted_at",
        "submission_date",
    )
    for key in completion_keys:
        value = row.get(key)
        if _date(value):
            return _date_iso(value), key
    for key in ("end_date", "End Date", "Course End Date"):
        value = row.get(key)
        if _date(value):
            return _date_iso(value), key
    for key in ("start_date", "Start Date", "Course Started At", "Registered At"):
        value = row.get(key)
        if _date(value):
            return _date_iso(value), key
    warnings.append(_warning("missing_relevant_date", f"{source} item has no reliable structured date.", path))
    return None, None


def _date_warnings(row, warnings, path):
    start = _date(row.get("start_date") or row.get("Course Started At"))
    end = _date(row.get("end_date") or row.get("Course Completed At"))
    if start and end and start > end:
        warnings.append(_warning("invalid_date_range", "Start date is later than end date.", path))
