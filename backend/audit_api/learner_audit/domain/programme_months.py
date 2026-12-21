"""Group audit items into programme weeks and months with planned and actual hours; no I/O.

Moved from audit_api/views.py unchanged.
"""
import decimal
import hashlib
import json
import re
from collections import defaultdict

from audit_api.learner_audit.domain.audit_dates import (
    _date,
    _date_iso,
    _is_future_date,
    _month_key,
    _month_label,
    _today,
    _week_key,
)
from audit_api.learner_audit.domain.audit_values import AUDIT_VERSION
from audit_api.learner_audit.domain.item_normalisation import _status_bucket
from audit_api.learner_audit.domain.value_parsing import (
    _number,
    _parse_json_value,
    _round_hours,
    _text,
)


def _programme_structure(row):
    return _parse_json_value(row.get("programme_structure"), "learner_match.programme_structure", [])


def _week_date_from_title(value):
    text = _text(value)
    patterns = (
        r"(\d{4}-\d{1,2}-\d{1,2})",
        r"(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})",
    )
    match = re.search(patterns[0], text)
    if match:
        return _date_iso(match.group(1))
    match = re.search(patterns[1], text)
    if not match:
        return None
    day, month, year = match.groups()
    year = f"20{year}" if len(year) == 2 else year
    return _date_iso(f"{year}-{int(month):02d}-{int(day):02d}")


def _programme_week_date(month, week):
    return (
        _date_iso(week.get("date"))
        or _week_date_from_title(week.get("matchedBy"))
        or _week_date_from_title(week.get("week"))
        or _date_iso(month.get("date"))
    )


def _normalize_programme_component(component, week, month, component_index):
    relevant_date = _programme_week_date(month, week)
    kind = _text(component.get("kind") or component.get("materialType") or component.get("postType")) or "LMS component"
    title = _text(component.get("title")) or _text(week.get("week")) or "LMS activity"
    completed = bool(component.get("completed") or component.get("passed") or component.get("attempted"))
    status = "Completed" if completed else "Not started"
    source_id = _text(component.get("componentId") or component.get("id") or component_index)
    score = _number(component.get("bestScorePercent") or component.get("score") or component.get("scorePercent"))
    return {
        "id": f"lms-programme:{week.get('sectionId') or week.get('week') or 'week'}:{source_id}:{component_index}",
        "source": "LMS",
        "source_id": source_id,
        "course_module": _text(week.get("course")) or _text(month.get("month")) or "LMS",
        "component_name": title,
        "component_type": kind,
        "completion_status": status,
        "tracked_seconds": None,
        "quiz_attempts": 1 if component.get("attempted") else 0 if kind.lower() == "quiz" else None,
        "quiz_score": score,
        "tutor": "",
        "course_started_at": None,
        "course_completed_at": relevant_date if completed else None,
        "relevant_date": relevant_date,
        "date_source": "Audit.learner_match.programme_structure.months[].weeks[]",
        "match_status": "Matched",
        "match_reason": _text(week.get("matchedBy")) or "Matched from learner_match programme structure.",
        "matched_source_ids": [],
        "warning_codes": [],
        "warnings": [],
        "raw": component,
    }


def _programme_week_shell(month, week, index):
    week_date = _programme_week_date(month, week)
    week_parts = _week_key(week_date) if week_date else None
    if week_parts:
        week_key, start, end, label = week_parts
    else:
        month_key = _month_key(month.get("date")) or "undated"
        week_key = f"{month_key}:programme-week-{index + 1}"
        start = _date_iso(month.get("date"))
        end = start
        label = _text(week.get("week")) or f"Week {index + 1}"
    return {
        "week_key": week_key,
        "label": _text(week.get("week")) or label,
        "start_date": start,
        "end_date": end,
        "aptem_items": [],
        "lms_items": [],
        "source_column": "Audit.learner_match.programme_structure",
        "source_note": _text(week.get("matchedBy")),
        "source_modules": [_text(week.get("course"))] if _text(week.get("course")) else [],
    }


def _item_in_week(item, week):
    item_date = _date(item.get("relevant_date"))
    start = _date(week.get("start_date"))
    end = _date(week.get("end_date"))
    return bool(item_date and start and end and start <= item_date <= end)


def _append_week_items(week, attendance_items, assignment_items):
    used_attendance = []
    used_assignments = []
    for item in attendance_items:
        if _item_in_week(item, week):
            week["aptem_items"].append(item)
            used_attendance.append(item.get("id"))
    for item in assignment_items:
        if _item_in_week(item, week):
            week["aptem_items"].append(item)
            used_assignments.append(item.get("id"))
    return set(used_attendance), set(used_assignments)


def _append_item_date_weeks(month, month_key, candidate_items, today):
    by_week = {week["week_key"]: week for week in month["weeks"]}
    used_ids = set()
    for item in sorted(candidate_items, key=lambda entry: (entry.get("relevant_date") or "", entry.get("id") or "")):
        if _month_key(item.get("relevant_date")) != month_key or _is_future_date(item.get("relevant_date"), today):
            continue
        week_parts = _week_key(item.get("relevant_date"))
        if not week_parts:
            continue
        week_key, start, end, label = week_parts
        week = by_week.get(week_key)
        if week is None:
            week = {
                "week_key": week_key,
                "label": label,
                "start_date": start,
                "end_date": end,
                "aptem_items": [],
                "lms_items": [],
                "source_column": "KBCDATABASE.public.kbc_attendance.date",
                "source_note": "Week created from dated activity rows for display.",
                "source_modules": [],
            }
            by_week[week_key] = week
            month["weeks"].append(week)
        if item.get("source") == "LMS":
            week["lms_items"].append(item)
        else:
            week["aptem_items"].append(item)
        used_ids.add(item.get("id"))
    month["weeks"] = sorted(month["weeks"], key=lambda week: week["week_key"])
    return used_ids


def _month_summary_from_weeks(month, monthly_hours=None):
    items = [item for week in month["weeks"] for item in week["aptem_items"] + week["lms_items"]] + month["undated_items"]
    aptem_items = [item for item in items if item.get("source") == "Aptem"]
    lms_items = [item for item in items if item.get("source") == "LMS"]
    statuses = [_status_bucket(item.get("status") or item.get("completion_status")) for item in items]
    month_key = month.get("month_key")
    planned_from_table = (monthly_hours or {}).get("planned", {}).get(month_key)
    completed_from_table = (monthly_hours or {}).get("completed", {}).get(month_key)
    month["summary"] = {
        "actual_hours": completed_from_table,
        "planned_hours": planned_from_table,
        "aptem_items": len(aptem_items),
        "lms_items": len(lms_items),
        "completed": statuses.count("completed"),
        "in_progress": statuses.count("in_progress"),
        "not_started": statuses.count("not_started"),
        "warnings": sum(len(item.get("warnings") or []) for item in items),
    }
    return month


def _group_programme_structure_months(programme_structure, attendance_items=None, assignment_items=None, monthly_hours=None, today=None):
    if not isinstance(programme_structure, dict):
        return []
    today = today or _today()
    attendance_items = attendance_items or []
    assignment_items = assignment_items or []
    used_attendance_ids = set()
    used_assignment_ids = set()
    months = []
    for month_index, source_month in enumerate(programme_structure.get("months") or []):
        if not isinstance(source_month, dict):
            continue
        month_key = _month_key(source_month.get("date")) or _month_key(_programme_week_date(source_month, {})) or "undated"
        if _is_future_date(source_month.get("date"), today):
            continue
        month = {
            "month_key": month_key,
            "label": _text(source_month.get("month")) or _month_label(month_key),
            "summary": {},
            "weeks": [],
            "undated_items": [],
            "signoffs": {"learner": None, "coach": None},
        }
        for week_index, source_week in enumerate(source_month.get("weeks") or []):
            if not isinstance(source_week, dict):
                continue
            week = _programme_week_shell(source_month, source_week, week_index)
            if _is_future_date(week.get("start_date"), today):
                continue
            for component_index, component in enumerate(source_week.get("components") or []):
                if isinstance(component, dict):
                    week["lms_items"].append(_normalize_programme_component(component, source_week, source_month, component_index))
            attendance_ids, assignment_ids = _append_week_items(week, attendance_items, assignment_items)
            used_attendance_ids.update(attendance_ids)
            used_assignment_ids.update(assignment_ids)
            month["weeks"].append(week)
        dated_month_items = [
            item
            for item in attendance_items + assignment_items
            if item.get("id") not in used_attendance_ids
            and item.get("id") not in used_assignment_ids
            and month_key != "undated"
            and _month_key(item.get("relevant_date")) == month_key
            and item.get("relevant_date")
        ]
        dated_item_ids = _append_item_date_weeks(month, month_key, dated_month_items, today)
        for item_id in dated_item_ids:
            if _text(item_id).startswith("attendance:"):
                used_attendance_ids.add(item_id)
            else:
                used_assignment_ids.add(item_id)
        for item in attendance_items + assignment_items:
            if item.get("id") in used_attendance_ids or item.get("id") in used_assignment_ids:
                continue
            if month_key != "undated" and _month_key(item.get("relevant_date")) == month_key:
                month["undated_items"].append(item)
                if item.get("id", "").startswith("attendance:"):
                    used_attendance_ids.add(item.get("id"))
                else:
                    used_assignment_ids.add(item.get("id"))
        months.append(_month_summary_from_weeks(month, monthly_hours))
    remaining_items = [
        item
        for item in attendance_items + assignment_items
        if item.get("id") not in used_attendance_ids and item.get("id") not in used_assignment_ids
    ]
    if remaining_items:
        months.append(_month_summary_from_weeks({
            "month_key": "undated",
            "label": "Undated / Needs Review",
            "summary": {},
            "weeks": [],
            "undated_items": remaining_items,
            "signoffs": {"learner": None, "coach": None},
        }, monthly_hours))
    if not months:
        return _group_months(attendance_items + assignment_items, [], monthly_hours=monthly_hours)
    return sorted(months, key=lambda month: month["month_key"], reverse=True)


def _sum_unique_planned_hours(aptem_items, until_month=None, only_month=None):
    seen = set()
    total = decimal.Decimal("0")
    for item in aptem_items:
        planned = item.get("planned_hours")
        if planned is None:
            continue
        month = _month_key(item.get("relevant_date"))
        if only_month and month != only_month:
            continue
        if until_month and (not month or month > until_month):
            continue
        key = (item.get("source_id"), item.get("activity_name"), item.get("start_date"), item.get("end_date"))
        if key in seen:
            continue
        seen.add(key)
        total += decimal.Decimal(str(planned))
    return float(total)


def _group_months(aptem_items, lms_items, monthly_hours=None, today=None):
    today = today or _today()
    month_map = {}

    def ensure_month(key):
        if key not in month_map:
            month_map[key] = {
                "month_key": key,
                "label": _month_label(key),
                "summary": {
                    "actual_hours": 0,
                    "planned_hours": 0,
                    "aptem_items": 0,
                    "lms_items": 0,
                    "completed": 0,
                    "in_progress": 0,
                    "not_started": 0,
                    "warnings": 0,
                },
                "weeks": [],
                "undated_items": [],
                "signoffs": {"learner": None, "coach": None},
            }
        return month_map[key]

    week_maps = defaultdict(dict)
    all_items = [(item, "aptem_items") for item in aptem_items] + [(item, "lms_items") for item in lms_items]
    for item, list_key in all_items:
        relevant = item.get("relevant_date")
        if _is_future_date(relevant, today):
            continue
        month = _month_key(relevant)
        if not month:
            ensure_month("undated")["undated_items"].append(item)
            continue
        month_entry = ensure_month(month)
        week_parts = _week_key(relevant)
        if not week_parts:
            month_entry["undated_items"].append(item)
            continue
        week_key, start, end, label = week_parts
        if week_key not in week_maps[month]:
            week_maps[month][week_key] = {
                "week_key": week_key,
                "label": label,
                "start_date": start,
                "end_date": end,
                "aptem_items": [],
                "lms_items": [],
            }
        week_maps[month][week_key][list_key].append(item)

    for key, month in month_map.items():
        if key != "undated":
            month["weeks"] = sorted(week_maps[key].values(), key=lambda week: week["week_key"])
        month_aptem = [item for week in month["weeks"] for item in week["aptem_items"]]
        month_lms = [item for week in month["weeks"] for item in week["lms_items"]]
        for item in month["undated_items"]:
            (month_aptem if item.get("source") == "Aptem" else month_lms).append(item)
        statuses = [_status_bucket(item.get("status") or item.get("completion_status")) for item in month_aptem + month_lms]
        planned_from_table = (monthly_hours or {}).get("planned", {}).get(key)
        completed_from_table = (monthly_hours or {}).get("completed", {}).get(key)
        month["summary"] = {
            "actual_hours": completed_from_table,
            "planned_hours": planned_from_table,
            "aptem_items": len(month_aptem),
            "lms_items": len(month_lms),
            "completed": statuses.count("completed"),
            "in_progress": statuses.count("in_progress"),
            "not_started": statuses.count("not_started"),
            "warnings": sum(len(item.get("warnings") or []) for item in month_aptem + month_lms),
        }
    return sorted(month_map.values(), key=lambda month: month["month_key"], reverse=True)


def _apply_monthly_planned_totals(payload, monthly_hours=None):
    for month in payload["months"]:
        if month["month_key"] == "undated":
            continue
        planned_from_table = (monthly_hours or {}).get("planned", {}).get(month["month_key"])
        completed_from_table = (monthly_hours or {}).get("completed", {}).get(month["month_key"])
        month["summary"]["planned_hours"] = planned_from_table
        month["summary"]["actual_hours"] = completed_from_table
    if payload["months"]:
        first_month = payload["months"][0]["month_key"]
        if first_month != "undated":
            payload["summary"]["planned_hours_month"] = (monthly_hours or {}).get("planned", {}).get(first_month)
            payload["summary"]["planned_hours_to_date"] = _round_hours(
                sum(
                    value
                    for month_key, value in (monthly_hours or {}).get("planned", {}).items()
                    if month_key <= first_month
                )
            ) if (monthly_hours or {}).get("planned") else None
        else:
            payload["summary"]["planned_hours_month"] = None
            payload["summary"]["planned_hours_to_date"] = None


def _snapshot_hash(payload):
    snapshot = {
        "learner": payload["learner"],
        "summary": payload["summary"],
        "months": [
            {key: value for key, value in month.items() if key != "signoffs"}
            for month in payload["months"]
        ],
        "warnings": payload["warnings"],
        "audit_version": AUDIT_VERSION,
    }
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _empty_signoffs_by_month(months):
    return {month["month_key"]: {"learner": None, "coach": None} for month in months}


def _field_sources():
    return {
        "learner.id": {"table": "Audit.learner_match", "column": "aptem_id", "join_key": "primary row", "fallback": None},
        "learner.name": {"table": "Audit.learner_match", "column": "learner_name", "join_key": "primary row", "fallback": None},
        "learner.programme_name": {"table": "Audit.learner_match", "column": "programme", "join_key": "primary row", "fallback": None},
        "learner.programme_start_date": {"table": None, "column": None, "join_key": None, "fallback": None},
        "learner.employer": {"table": None, "column": None, "join_key": None, "fallback": None},
        "learner.epa": {"table": None, "column": None, "join_key": None, "fallback": None},
        "learner.epao": {"table": None, "column": None, "join_key": None, "fallback": None},
        "summary.completed_otjh": {"table": "fetching_evidence.learner_hours_monthly", "column": "completed_hours_monthly", "join_key": "Learner_ID -> learner_id", "fallback": None},
        "summary.approved_hours": {"table": None, "column": None, "join_key": None, "fallback": None},
        "summary.ksb_progression": {"table": None, "column": None, "join_key": None, "fallback": None},
        "summary.planned_hours": {"table": "fetching_evidence.learner_hours_monthly", "column": "planned_hours_monthly", "join_key": "Learner_ID -> learner_id", "fallback": None},
        "summary.lms": {"table": "Audit.learner_match", "column": "programme_structure", "join_key": "Learner_ID -> aptem_id", "fallback": None},
        "summary.quiz": {"table": "Audit.learner_match", "column": "programme_structure.months[].weeks[].components[kind=quiz]", "join_key": "Learner_ID -> aptem_id", "fallback": None},
        "programme.months_weeks": {"table": "Audit.learner_match", "column": "programme_structure", "join_key": "Learner_ID -> aptem_id", "fallback": None},
        "attendance.sessions": {"table": "KBCDATABASE.public.kbc_attendance", "column": "ID/date/Attendance/module", "join_key": "Learner_ID -> ID/aptem_id", "fallback": None},
        "assignments.evidence": {"table": "fetching_attendence.public.assessment_fetch", "column": "learner_id/programme/assignments", "join_key": "Learner_ID -> learner_id", "fallback": None},
        "source_data.combined": {"table": "Audit.learner_match", "column": "programme_structure", "join_key": "Learner_ID -> aptem_id", "fallback": None},
        "company.logo": {"table": "environment", "column": "AUDIT_COMPANY_LOGO_URL", "join_key": None, "fallback": None},
    }
