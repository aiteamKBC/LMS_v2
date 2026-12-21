"""Build a learner's student source data (programme tree, modules and months); no I/O.

Moved from audit_api/views.py unchanged.
"""
import datetime

from audit_api.learner_audit.domain.audit_dates import (
    _date,
    _date_iso,
    _last_day_of_month,
    _month_key,
    _month_label,
    _week_key,
)
from audit_api.learner_audit.domain.audit_values import SOURCE_DATA_SUMMARY_LIMIT
from audit_api.learner_audit.domain.value_parsing import (
    _dedupe_warnings,
    _integer,
    _number,
    _parse_json_value,
    _text,
)


def _build_student_source_data(row):
    warnings = []
    aptem_components = _parse_json_value(row.get("Aptem_components"), "Aptem_components", warnings)
    lms_modules_details = _parse_json_value(row.get("LMS_modules_details"), "LMS_modules_details", warnings)
    aptem_items = aptem_components.get("components") if isinstance(aptem_components, dict) else aptem_components
    lms_items = lms_modules_details.get("items") if isinstance(lms_modules_details, dict) else lms_modules_details
    if not isinstance(aptem_items, list):
        aptem_items = []
    if not isinstance(lms_items, list):
        lms_items = []

    return {
        "schema_version": "learner-source-data-v6",
        "programme": _programme_tree(row, aptem_items, lms_items),
        "aptem": {
            "months_source": "Aptem_components grouped by component end_date/start_date",
        },
        "lms": {
            "weeks_source": "LMS_modules_details grouped by Course Completed At/Course Started At",
            "modules_source": "LMS_modules_details.items[].Module/Course",
            "components_or_lecture_summaries_source": "LMS_modules_details.items[].Completed Material Titles split by |, plus Latest Quiz Title",
            "summary": row.get("LMS_Summary"),
            "quiz_summary": row.get("Quiz_summary"),
        },
        "warnings": _dedupe_warnings(warnings),
        "source_columns": {
            "programme": ["Programme_name", "Aptem_components"],
            "months": ["Aptem_components"],
            "weeks": ["LMS_modules_details"],
            "modules": ["LMS_modules_details"],
            "components_or_lecture_summaries": ["LMS_modules_details"],
        },
    }


def _programme_tree(row, aptem_items, lms_items):
    programme = _aptem_programme(row, aptem_items)
    programme["learner"] = {
        "id": row.get("Learner_ID"),
        "name": row.get("Learner_name"),
        "completed_otjh": row.get("Completed_OTJH"),
    }
    programme["modules"] = _programme_modules(aptem_items, lms_items)
    return programme


def _aptem_programme(row, aptem_items):
    dates = [_date(item.get("start_date")) for item in aptem_items if isinstance(item, dict) and _date(item.get("start_date"))]
    end_dates = [_date(item.get("end_date")) for item in aptem_items if isinstance(item, dict) and _date(item.get("end_date"))]
    return {
        "name": row.get("Programme_name"),
        "source": "Aptem",
        "start_date": min(dates).isoformat() if dates else None,
        "end_date": max(end_dates).isoformat() if end_dates else None,
        "components_count": len(aptem_items),
    }


def _programme_modules(aptem_items, lms_items):
    aptem_months = _aptem_month_map(aptem_items)
    modules = {}
    for item in lms_items:
        if not isinstance(item, dict):
            continue
        name = _text(item.get("Module/Course") or item.get("Course")) or "Not available"
        module = modules.setdefault(name, {
            "name": name,
            "source": "LMS",
            "course_id": item.get("Course ID"),
            "category": item.get("Course Category"),
            "status": item.get("Course Status") or item.get("Latest Quiz Status"),
            "progress_percent": _number(item.get("Progress (%)")),
            "components_total": _integer(item.get("Components Total")),
            "components_completed": _integer(item.get("Components Completed")),
            "months": {},
        })
        weeks = _lms_weeks_for_item(item)
        month_key = _month_key(weeks[0].get("date")) if weeks else "undated"
        month = module["months"].setdefault(month_key, {
            "month_key": month_key,
            "label": _month_label(month_key),
            "source": "Aptem",
            "aptem_components": aptem_months.get(month_key, []),
            "weeks": {},
        })
        summaries = _lms_components_or_lecture_summaries(item)
        for week, week_summaries in zip(weeks, _split_across_weeks(summaries, weeks)):
            week_entry = month["weeks"].setdefault(week["week_key"], {
                **week,
                "lectures_or_components": [],
                "lectures_or_components_count": 0,
                "allocation_note": "LMS does not provide per-lecture dates; completed material titles are distributed across the LMS month weeks in source order.",
            })
            for component in week_summaries:
                if component not in week_entry["lectures_or_components"]:
                    week_entry["lectures_or_components"].append(component)
            week_entry["lectures_or_components_count"] = len(week_entry["lectures_or_components"])
            week_entry["lectures_or_components"] = week_entry["lectures_or_components"][:SOURCE_DATA_SUMMARY_LIMIT]

    result = []
    for module in modules.values():
        months = []
        for month in module["months"].values():
            month["weeks"] = sorted(month["weeks"].values(), key=lambda week: week["week_key"])
            months.append(month)
        module["months"] = sorted(months, key=lambda month: month["month_key"], reverse=True)
        result.append(module)
    return sorted(result, key=lambda module: module["name"])


def _aptem_month_map(aptem_items):
    months = {}
    for component in aptem_items:
        if not isinstance(component, dict):
            continue
        month_key = _month_key(component.get("end_date") or component.get("start_date")) or "undated"
        months.setdefault(month_key, []).append(_aptem_month_component(component))
    return months


def _source_data_months(aptem_items, lms_items):
    month_map = {}
    for component in aptem_items:
        if not isinstance(component, dict):
            continue
        month_key = _month_key(component.get("end_date") or component.get("start_date")) or "undated"
        month = month_map.setdefault(month_key, {
            "month_key": month_key,
            "label": _month_label(month_key),
            "source": "Aptem",
            "aptem_month_components": [],
            "lms_weeks": [],
        })
        month["aptem_month_components"].append(_aptem_month_component(component))

    for item in lms_items:
        if not isinstance(item, dict):
            continue
        week = _lms_week(item)
        month_key = _month_key(week.get("date")) if week else None
        month_key = month_key or "undated"
        month = month_map.setdefault(month_key, {
            "month_key": month_key,
            "label": _month_label(month_key),
            "source": "Aptem",
            "aptem_month_components": [],
            "lms_weeks": [],
        })
        if week:
            week["modules"] = [_lms_module_summary(item)]
            summaries = _lms_components_or_lecture_summaries(item)
            week["components_or_lecture_summaries_count"] = len(summaries)
            week["components_or_lecture_summaries"] = summaries[:SOURCE_DATA_SUMMARY_LIMIT]
            month["lms_weeks"].append(week)

    return sorted(month_map.values(), key=lambda month: month["month_key"], reverse=True)


def _aptem_month_component(component):
    return {
        "name": component.get("name"),
        "type": component.get("type"),
        "status": component.get("status"),
        "hours": _number(component.get("hours")),
        "planned_hours": _number(component.get("planned_hours")),
        "start_date": _date_iso(component.get("start_date")),
        "end_date": _date_iso(component.get("end_date")),
    }


def _lms_week(item):
    date_value = (
        item.get("Course Completed At")
        or item.get("Latest Quiz Submitted At")
        or item.get("Course Started At")
        or item.get("Registered At")
    )
    week_parts = _week_key(date_value)
    if not week_parts:
        return None
    week_key, start, end, label = week_parts
    return {
        "week_key": week_key,
        "label": label,
        "date": _date_iso(date_value),
        "start_date": start,
        "end_date": end,
        "source": "LMS",
    }


def _lms_weeks_for_item(item):
    date_value = (
        item.get("Course Completed At")
        or item.get("Latest Quiz Submitted At")
        or item.get("Course Started At")
        or item.get("Registered At")
    )
    parsed = _date(date_value)
    if not parsed:
        return [{
            "week_key": "undated",
            "label": "Undated / Needs Review",
            "date": None,
            "start_date": None,
            "end_date": None,
            "source": "LMS",
        }]

    first_day = parsed.replace(day=1)
    last_day = _last_day_of_month(parsed)
    weeks = []
    start = first_day
    while start <= last_day:
        end = min(start + datetime.timedelta(days=6), last_day)
        weeks.append({
            "week_key": start.isoformat(),
            "label": f"{start.day}-{end.day} {start.strftime('%b')}",
            "date": parsed.isoformat(),
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "source": "LMS",
        })
        start = end + datetime.timedelta(days=1)
    return weeks


def _split_across_weeks(items, weeks):
    if not weeks:
        return []
    buckets = [[] for _ in weeks]
    if not items:
        return buckets
    for index, item in enumerate(items):
        bucket_index = min((index * len(weeks)) // len(items), len(weeks) - 1)
        buckets[bucket_index].append(item)
    return buckets


def _lms_module_summary(item):
    return {
        "name": _text(item.get("Module/Course") or item.get("Course")) or "Not available",
        "course_id": item.get("Course ID"),
        "status": item.get("Course Status") or item.get("Latest Quiz Status"),
        "progress_percent": _number(item.get("Progress (%)")),
        "components_total": _integer(item.get("Components Total")),
        "components_completed": _integer(item.get("Components Completed")),
        "materials_completed": _integer(item.get("Materials Completed")),
        "quizzes_attempted": _integer(item.get("Quizzes Attempted") or item.get("Quiz Attempts Count")),
    }


def _lms_components_or_lecture_summaries(item):
    values = []
    completed_titles = _text(item.get("Completed Material Titles"))
    if completed_titles:
        values.extend(title.strip() for title in completed_titles.split("|") if title.strip())
    latest_quiz = _text(item.get("Latest Quiz Title"))
    if latest_quiz:
        values.append(latest_quiz)
    seen = set()
    result = []
    for value in values:
        key = value.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(value)
    return result
