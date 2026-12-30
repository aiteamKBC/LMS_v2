"""Month labels and ranges, planned months, title dates and hours/completion rules; no I/O.

Moved from audit_api/manual_ledger_views.py unchanged.
"""
import datetime
import json
import re

from audit_api.manual_ledger.domain.ledger_values import (
    HOURS_COMPLETION_NOTE,
    LMS_INCOMPLETE_NOTE,
    MONTH_RE,
    SOURCE_CATEGORIES,
)


def _month_label(month):
    try:
        return datetime.datetime.strptime(month, "%Y-%m").strftime("%B %Y")
    except (TypeError, ValueError):
        return month


def _month_range(start, end):
    """Every "YYYY-MM" from ``start`` to ``end`` inclusive."""
    year, month = int(start[:4]), int(start[5:7])
    end_year, end_month = int(end[:4]), int(end[5:7])
    months = []
    while (year, month) <= (end_year, end_month):
        months.append(f"{year:04d}-{month:02d}")
        month += 1
        if month == 13:
            month, year = 1, year + 1
    return months


def _planned_monthly(learner):
    raw = learner.get("planned_hours_monthly")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            raw = None
    if not isinstance(raw, dict):
        return {}
    monthly = {}
    for key, value in raw.items():
        if not MONTH_RE.match(str(key)):
            continue
        try:
            monthly[str(key)] = float(value)
        except (TypeError, ValueError):
            continue
    return monthly


def _num(value):
    return float(value) if value is not None else None


# Tutors write the lecture's real date into the activity title ("P1 -Marketing
# Definitions 2-5-2025"), while the LMS stores its own activity_date — often the
# day the content was uploaded, sometimes a whole year out. UK order (day first).
_TITLE_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})(?!\d)")


def _title_date(title, category):
    """The date written inside an LMS activity's own title, when it is a real
    date and disagrees with nothing else. Returns None for anything doubtful —
    typos like 2/5/5025 or 31/11 simply do not parse. Attendance keeps the
    register's date and assignments keep Aptem's, so both are left alone."""
    if category not in SOURCE_CATEGORIES:
        return None
    match = _TITLE_DATE_RE.search(str(title or ""))
    if not match:
        return None
    day, month, year = (int(part) for part in match.groups())
    if not 2020 <= year <= 2035:
        return None
    try:
        return datetime.date(year, month, day)
    except ValueError:
        return None


def _actor(value):
    return str(value or "").strip()[:200] or None


def _completion_note_for_hours(note, actual_hours):
    """The completion note a row should carry for the hours it now claims."""
    if actual_hours and actual_hours > 0:
        return HOURS_COMPLETION_NOTE if note == LMS_INCOMPLETE_NOTE else note
    return LMS_INCOMPLETE_NOTE if note == HOURS_COMPLETION_NOTE else note


def _hours_completion_assignment(values):
    """SET fragment + params keeping ``completion_note`` in step with the hours.

    Returns ``("", [])`` when the patch does not touch ``actual_hours``.  The
    new hours must be passed again as parameters: inside an UPDATE, reading the
    column would still yield the OLD value.
    """
    if "actual_hours" not in values:
        return "", []
    hours = values["actual_hours"]
    fragment = (
        ", completion_note = CASE"
        f" WHEN %s > 0 AND completion_note = '{LMS_INCOMPLETE_NOTE}'"
        f" THEN '{HOURS_COMPLETION_NOTE}'"
        f" WHEN %s <= 0 AND completion_note = '{HOURS_COMPLETION_NOTE}'"
        f" THEN '{LMS_INCOMPLETE_NOTE}'"
        " ELSE completion_note END"
    )
    return fragment, [hours, hours]


def _mark_on_report(source_participants, participants):
    """Stamp each source participant with whether (and in which months) the
    activity already sits on their employee-arranged report."""
    months_by_aptem = {}
    for row in participants:
        months_by_aptem.setdefault(row["aptem_id"], set()).add(row["month"])
    for item in source_participants:
        months = sorted(months_by_aptem.get(item["aptem_id"]) or [])
        item["on_report"] = bool(months)
        item["report_months"] = months
    return source_participants


def _clamped_hours(value):
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    return round(min(50.0, max(0.0, number)), 4)


def _report_display_name(evidence_label, report_blob):
    """Assessment-report label carrying the REPORT's own file extension.
    Reusing the learner file's extension mislabels the (PDF) report as .docx,
    which routes the /doc preview to the Office viewer and breaks it."""
    stem = re.sub(r"\.[A-Za-z0-9]{1,6}$", "", str(evidence_label or "")).strip()
    match = re.search(r"\.[A-Za-z0-9]{1,6}$", str(report_blob or ""))
    return f"Assessment report - {stem}{match.group(0) if match else ''}"


_SOURCE_TIME_RE = re.compile(r"[T ](\d{2}):(\d{2}):(\d{2})")


def _readable_status(status):
    """Aptem ships CamelCase status words ("NotStarted", "EvidenceRequired");
    store them as human words so the journal chip reads naturally."""
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(status or "").strip())
    return " ".join(text.split()).lower() or "unknown"


def _submission_time(item):
    """The genuine submission clock time (HH:MM) when the source recorded one.
    Due/completed dates arrive as midnight stamps, so only a non-midnight
    timestamp counts as a real time; date-only sources return None."""
    raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
    inner = raw.get("raw") if isinstance(raw.get("raw"), dict) else {}
    for value in (
        raw.get("last_submission_date"), inner.get("LastSubmissionDate"),
        raw.get("completed_date"), inner.get("CompletedDate"),
        raw.get("due_date"), inner.get("DueDate"),
    ):
        match = _SOURCE_TIME_RE.search(str(value or ""))
        if match and (match.group(1), match.group(2), match.group(3)) != ("00", "00", "00"):
            return f"{match.group(1)}:{match.group(2)}"
    return None
