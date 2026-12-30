"""Normalise Aptem, LMS, attendance and assignment items into audit rows; no I/O.

Moved from audit_api/views.py unchanged.
"""
import os
import re
from urllib.parse import quote

from audit_api.learner_audit.domain.audit_dates import (
    _date_iso,
    _date_warnings,
    _month_key,
    _relevant_date,
)
from audit_api.learner_audit.domain.audit_values import (
    DEFAULT_ASSIGNMENT_REPORT_CONTAINER,
    LIVE_SESSION_HOURS,
)
from audit_api.learner_audit.domain.value_parsing import (
    _integer,
    _json_safe,
    _number,
    _parse_json_value,
    _round_hours,
    _text,
    _value_from_keys,
    _warning,
)


def _status_bucket(status):
    normalized = _text(status).lower().replace(" ", "")
    if "complete" in normalized or normalized in {"passed", "done", "present", "attended", "attend"}:
        return "completed"
    if "progress" in normalized or "started" in normalized or "visited" in normalized:
        return "in_progress"
    return "not_started"


def _programme_key(row):
    return _text(row.get("Programme_name")) or "programme-not-available"


def _aptem_components(row, warnings):
    parsed = _parse_json_value(row.get("Aptem_components"), "Aptem_components", warnings)
    if parsed is None:
        warnings.append(_warning("no_aptem_data", "No Aptem components are available.", "Aptem_components", "info"))
        return []
    components = parsed.get("components") if isinstance(parsed, dict) else parsed
    if not isinstance(components, list):
        warnings.append(_warning("invalid_aptem_shape", "Aptem_components must contain a components array.", "Aptem_components"))
        return []
    if not components:
        warnings.append(_warning("no_aptem_data", "No Aptem components are available.", "Aptem_components", "info"))
    return components


def _lms_items(row, warnings):
    parsed = _parse_json_value(row.get("LMS_modules_details"), "LMS_modules_details", warnings)
    if parsed is None:
        if not _text(row.get("LMS_Summary")):
            warnings.append(_warning("no_lms_data", "No LMS module details are available.", "LMS_modules_details", "info"))
        return []
    items = parsed.get("items") if isinstance(parsed, dict) else parsed
    if not isinstance(items, list):
        warnings.append(_warning("invalid_lms_shape", "LMS_modules_details must contain an items array.", "LMS_modules_details"))
        return []
    if not items and not _text(row.get("LMS_Summary")):
        warnings.append(_warning("no_lms_data", "No LMS module details are available.", "LMS_modules_details", "info"))
    return items


def _normalize_aptem_item(component, index):
    warnings = []
    path = f"Aptem_components.components[{index}]"
    if not isinstance(component, dict):
        return None, [_warning("invalid_aptem_item", "Aptem component is not an object.", path)]
    _date_warnings(component, warnings, path)
    relevant_date, date_source = _relevant_date("Aptem", component, warnings, path)
    hours = _number(component.get("hours"))
    planned_hours = _number(component.get("planned_hours"))
    source_id = _text(component.get("id") or component.get("component_id") or component.get("source_id")) or f"aptem-{index}"
    return {
        "id": f"aptem:{source_id}",
        "source": "Aptem",
        "source_id": source_id,
        "activity_name": _text(component.get("name")) or "Unnamed Aptem activity",
        "type": _text(component.get("type")) or "Not available",
        "status": _text(component.get("status")) or "Not available",
        "actual_hours": hours,
        "planned_hours": planned_hours,
        "hours_variance": (hours - planned_hours) if hours is not None and planned_hours is not None else None,
        "start_date": _date_iso(component.get("start_date")),
        "end_date": _date_iso(component.get("end_date")),
        "relevant_date": relevant_date,
        "date_source": date_source,
        "match_status": "Needs Review",
        "match_reason": "No stable Aptem/LMS matching key was available in the source record.",
        "matched_source_ids": [],
        "warning_codes": [warning["code"] for warning in warnings],
        "warnings": warnings,
        "raw": component,
    }, warnings


def _normalize_lms_item(item, index):
    warnings = []
    path = f"LMS_modules_details.items[{index}]"
    if not isinstance(item, dict):
        return None, [_warning("invalid_lms_item", "LMS item is not an object.", path)]
    relevant_date, date_source = _relevant_date("LMS", item, warnings, path)
    tracked_seconds = _integer(item.get("Total Tracked Time Seconds") or item.get("Course Elapsed Seconds") or item.get("Material Time Seconds"))
    source_id = _text(item.get("Course ID") or item.get("row_number") or item.get("User ID")) or f"lms-{index}"
    return {
        "id": f"lms:{source_id}:{index}",
        "source": "LMS",
        "source_id": source_id,
        "course_module": _text(item.get("Module/Course") or item.get("Course")) or "Not available",
        "component_name": _text(item.get("Latest Quiz Title") or item.get("Completed Material Titles") or item.get("Module/Course") or item.get("Course")) or "Not available",
        "component_type": _text(item.get("from") or "LMS module"),
        "completion_status": _text(item.get("Course Status") or item.get("Latest Quiz Status")) or "Not available",
        "tracked_seconds": tracked_seconds,
        "quiz_attempts": _integer(item.get("Quiz Attempts Count") or item.get("Quizzes Attempted")),
        "quiz_score": _number(item.get("Latest Quiz Score (%)") or item.get("Average Best Quiz Score (%)") or item.get("Overall Quiz Accuracy (%)")),
        "tutor": _text(item.get("Tutor Name")),
        "course_started_at": _date_iso(item.get("Course Started At") or item.get("Registered At")),
        "course_completed_at": _date_iso(item.get("Course Completed At")),
        "relevant_date": relevant_date,
        "date_source": date_source,
        "match_status": "Needs Review",
        "match_reason": "No stable Aptem/LMS matching key was available in the source record.",
        "matched_source_ids": [],
        "warning_codes": [warning["code"] for warning in warnings],
        "warnings": warnings,
        "raw": item,
    }, warnings


def _attendance_status(value):
    number = _integer(value)
    if number == 1:
        return "Present"
    if number == 0:
        return "Absent"
    return _text(value) or "Not available"


def _normalize_attendance_item(row, index):
    session_date = _date_iso(row.get("date") or row.get("Date") or row.get("session_date"))
    attendance_value = row.get("Attendance") if "Attendance" in row else row.get("attendance")
    status = _attendance_status(attendance_value)
    recorded_activity_hours = _number(_value_from_keys(row, "activity", "Activity", "hours", "Hours"))
    actual_hours = recorded_activity_hours if recorded_activity_hours is not None else (LIVE_SESSION_HOURS if status == "Present" else 0)
    planned_hours = recorded_activity_hours if recorded_activity_hours is not None else LIVE_SESSION_HOURS
    source_id = _text(row.get("key") or row.get("Key") or row.get("id") or row.get("ID")) or f"attendance-{index}"
    module = _text(row.get("module") or row.get("Module"))
    warnings = []
    if not session_date:
        warnings.append(_warning("missing_attendance_date", "Attendance row has no reliable date.", "KBCDATABASE.public.kbc_attendance.date"))
    return {
        "id": f"attendance:{source_id}:{index}",
        "source": "Aptem",
        "source_id": source_id,
        "activity_name": module or "Attendance session",
        "type": "Attendance",
        "status": status,
        "actual_hours": actual_hours,
        "planned_hours": planned_hours,
        "hours_variance": _round_hours(actual_hours - planned_hours),
        "start_date": session_date,
        "end_date": session_date,
        "relevant_date": session_date,
        "date_source": "KBCDATABASE.public.kbc_attendance.date",
        "match_status": "Matched",
        "match_reason": "Matched from KBCDATABASE attendance by Aptem ID.",
        "matched_source_ids": [],
        "warning_codes": [warning["code"] for warning in warnings],
        "warnings": warnings,
        "raw": row,
    }


def _assignment_source_rows(row):
    safe_row = _json_safe(dict(row))
    assignment_value = _value_from_keys(safe_row, "assignments", "Assignments", "assignment", "evidence")
    parsed = _parse_json_value(assignment_value, "fetching_attendence.public.assessment_fetch.assignments", []) if isinstance(assignment_value, str) else assignment_value
    if isinstance(parsed, list):
        return [_prepare_assignment_source_row(item) for item in parsed if isinstance(item, dict)]
    if isinstance(parsed, dict):
        return [_prepare_assignment_source_row(parsed)]
    return [_prepare_assignment_source_row(safe_row)]


def _assignment_blob_url(blob_name):
    text = _text(blob_name)
    if not text:
        return ""
    container = os.environ.get("ASSIGNMENT_REPORT_CONTAINER", DEFAULT_ASSIGNMENT_REPORT_CONTAINER)
    return f"/audit_api/blob/?container={quote(container)}&blob={quote(text, safe='')}"


def _prepare_assignment_source_row(row):
    safe_row = _json_safe(row)
    evidence = _value_from_keys(safe_row, "evidence", "Evidence")
    if isinstance(evidence, list):
        prepared_evidence = []
        for entry in evidence:
            if not isinstance(entry, dict):
                prepared_evidence.append(entry)
                continue
            prepared = dict(entry)
            file_blob = _value_from_keys(prepared, "file_blob", "FileBlob")
            if file_blob and not _value_from_keys(prepared, "file_blob_url"):
                prepared["file_blob_url"] = _assignment_blob_url(file_blob)
            note_blob = _value_from_keys(prepared, "note_blob", "NoteBlob")
            if note_blob and not _value_from_keys(prepared, "note_blob_url"):
                prepared["note_blob_url"] = _assignment_blob_url(note_blob)
            report_blob = _value_from_keys(prepared, "report_blob", "ReportBlob")
            if report_blob and not _value_from_keys(prepared, "assessment_report_blob_url"):
                prepared["assessment_report_blob_url"] = _assignment_blob_url(report_blob)
            prepared_evidence.append(prepared)
        safe_row["evidence"] = prepared_evidence
    return safe_row


def _assignment_item_rows_from_assignment_rows(rows):
    items = []
    index = 0
    for row in rows:
        for assignment_row in _assignment_source_rows(row):
            items.append(_normalize_assignment_item(assignment_row, index))
            index += 1
    return items


def _normalize_assignment_item(row, index):
    raw = _value_from_keys(row, "raw") if isinstance(_value_from_keys(row, "raw"), dict) else row
    evidence = _value_from_keys(row, "evidence", "Evidence") or _value_from_keys(raw, "Evidence") or []
    assignment_value = _value_from_keys(row, "assignments", "Assignments", "assignment", "evidence") or evidence
    submitted_date = _date_iso(
        _value_from_keys(row, "due_date", "DueDate")
        or _value_from_keys(raw, "DueDate")
        or _value_from_keys(row, "last_submission_date", "LastSubmissionDate")
        or _value_from_keys(raw, "LastSubmissionDate")
        or _value_from_keys(row, "completed_date", "CompletedDate")
        or _value_from_keys(raw, "CompletedDate")
        or _value_from_keys(row, "submitted_at", "submission_date", "date", "created_at", "fetched_at")
    )
    source_id = _text(
        _value_from_keys(row, "component_id", "Id", "id", "assessment_id")
        or _value_from_keys(raw, "Id", "ComponentId")
        or _value_from_keys(row, "learner_id", "Learner_ID", "LearnerId")
    ) or f"assignment-{index}"
    title = _text(
        _value_from_keys(row, "component_name", "ComponentName", "assignment_title", "title", "assessment")
        or _value_from_keys(raw, "ComponentName")
        or _value_from_keys(row, "programme", "Program")
        or _value_from_keys(raw, "Program")
    ) or "Assignment evidence"
    status = _text(_value_from_keys(row, "status", "Status") or _value_from_keys(raw, "Status")) or ("Completed" if evidence else "Not started")
    actual_hours = _number(_value_from_keys(row, "actual_hours", "ActualHours") or _value_from_keys(raw, "ActualHours"))
    if actual_hours is None:
        minutes = _number(_value_from_keys(row, "otjh_minutes", "EvidencedMinutesTracked") or _value_from_keys(raw, "EvidencedMinutesTracked"))
        actual_hours = _round_hours(minutes / 60) if minutes is not None else 0
    planned_hours = _number(_value_from_keys(row, "planned_hours", "PlannedHours") or _value_from_keys(raw, "PlannedHours")) or 0
    return {
        "id": f"assignment:{source_id}:{index}",
        "source": "Aptem",
        "source_id": source_id,
        "activity_name": title,
        "type": _text(_value_from_keys(row, "component_type", "ComponentType") or _value_from_keys(raw, "ComponentType")) or "Assignment",
        "status": status,
        "actual_hours": actual_hours,
        "planned_hours": planned_hours,
        "hours_variance": _round_hours(actual_hours - planned_hours),
        "start_date": submitted_date,
        "end_date": submitted_date,
        "relevant_date": submitted_date,
        "date_source": "fetching_attendence.public.assessment_fetch.assignments[].due_date/completed/submission date",
        "match_status": "Matched" if assignment_value else "Needs Review",
        "match_reason": "Matched from assessment_fetch by learner_id.",
        "matched_source_ids": [],
        "warning_codes": [],
        "warnings": [],
        "raw": row,
    }


def _parse_monthly_hours_map(value):
    parsed = _parse_json_value(value, "fetching_evidence.learner_hours_monthly.monthly_hours", [])
    result = {}
    if isinstance(parsed, dict):
        for key, raw in parsed.items():
            month_key = _month_key(key)
            hours = _number(raw)
            if month_key and hours is not None:
                result[month_key] = _round_hours(hours)
    elif isinstance(parsed, list):
        for entry in parsed:
            if not isinstance(entry, dict):
                continue
            month_key = _month_key(entry.get("month") or entry.get("month_key") or entry.get("date"))
            hours = _number(entry.get("hours") or entry.get("value") or entry.get("planned") or entry.get("completed"))
            if month_key and hours is not None:
                result[month_key] = _round_hours(hours)
    return result


def _parse_lms_summary(text):
    progress = None
    tracked_seconds = None
    if not text:
        return {"lms_progress": None, "tracked_seconds": None}
    progress_match = re.search(r"Progress\s*\(%\)\D+(\d+(?:\.\d+)?)", text)
    if progress_match:
        progress = float(progress_match.group(1))
    time_match = re.search(r"Time:\s*(\d+):(\d+):(\d+)", text)
    if time_match:
        hours, minutes, seconds = [int(part) for part in time_match.groups()]
        tracked_seconds = hours * 3600 + minutes * 60 + seconds
    return {"lms_progress": progress, "tracked_seconds": tracked_seconds}


def _parse_quiz_summary(text):
    if not text:
        return {"quiz_attempts": None}
    attempts = [int(value) for value in re.findall(r"Attempts:\s*(\d+)", text)]
    return {"quiz_attempts": sum(attempts) if attempts else None}


def _summary_from_lms_items(lms_items):
    if not lms_items:
        return None
    progress_values = [_number(item["raw"].get("Progress (%)")) for item in lms_items if _number(item["raw"].get("Progress (%)")) is not None]
    tracked_values = [item.get("tracked_seconds") for item in lms_items if item.get("tracked_seconds") is not None]
    return {
        "lms_progress": round(sum(progress_values) / len(progress_values), 2) if progress_values else None,
        "tracked_seconds": max(tracked_values) if tracked_values else None,
    }


def _summary_from_quiz_items(lms_items):
    attempts = [item.get("quiz_attempts") for item in lms_items if item.get("quiz_attempts") is not None]
    return {"quiz_attempts": sum(attempts)} if attempts else None
