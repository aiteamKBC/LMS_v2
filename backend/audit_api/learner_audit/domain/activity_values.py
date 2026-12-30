"""Activity categories, compact activity rows, activity stats and learner list summaries; no I/O.

Moved from audit_api/views.py unchanged.
"""
from audit_api.learner_audit.domain.audit_dates import _date_iso, _is_future_date
from audit_api.learner_audit.domain.item_normalisation import (
    _aptem_components,
    _lms_items,
    _status_bucket,
)
from audit_api.learner_audit.domain.value_parsing import (
    _dedupe_warnings,
    _integer,
    _number,
    _parse_json_value,
    _round_hours,
    _text,
)


def _activity_category(item):
    raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
    if item.get("source") == "Aptem" and item.get("type") == "Attendance" and ("Attendance" in raw or "attendance" in raw):
        return "live_session"
    text = (
        f"{item.get('type')} {item.get('activity_name')}"
        if item.get("source") == "Aptem"
        else f"{item.get('component_type')} {item.get('component_name')} {item.get('course_module')}"
    )
    normalized = text.lower().replace("-", "_").replace(" ", "_")
    if "quiz" in normalized or "reading" in normalized or "material" in normalized:
        return "quiz_reading"
    if "video" in normalized or "recording" in normalized:
        return "video"
    if "assignment" in normalized or "evidence" in normalized or "portfolio" in normalized:
        return "assignment"
    if "self_study" in normalized or "podcast" in normalized or "powerpoint" in normalized:
        return "self_study"
    if "assessment" in normalized or "reflection" in normalized:
        return "assessment"
    return "other"


def _compact_activity(item):
    source = item.get("source")
    if source == "Aptem":
        planned_hours = _number(item.get("planned_hours")) or 0
        actual_hours = _number(item.get("actual_hours")) or 0
        status = _text(item.get("status"))
        title = _text(item.get("activity_name") or item.get("type")) or "Programme activity"
        if _activity_category(item) == "live_session":
            attendance_value = ""
            raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
            if "Attendance" in raw:
                attendance_value = _text(raw.get("Attendance"))
            elif "attendance" in raw:
                attendance_value = _text(raw.get("attendance"))
            subtitle_parts = [_text(item.get("relevant_date")), f"Attendance {attendance_value}" if attendance_value else "", status]
            subtitle = " - ".join(part for part in subtitle_parts if part)
        else:
            subtitle = _text(item.get("type") or item.get("match_status"))
    else:
        planned_hours = 0
        actual_hours = (_integer(item.get("tracked_seconds")) or 0) / 3600
        status = _text(item.get("completion_status"))
        title = _text(item.get("component_name") or item.get("course_module")) or "Online learning"
        subtitle = _text(item.get("course_module") or item.get("component_type") or item.get("match_status"))
    return {
        "id": item.get("id"),
        "source": source,
        "sourceId": item.get("source_id"),
        "title": title,
        "subtitle": subtitle,
        "category": _activity_category(item),
        "relevantDate": item.get("relevant_date"),
        "plannedHours": _round_hours(planned_hours),
        "actualHours": _round_hours(actual_hours),
        "done": _status_bucket(status) == "completed",
    }


def _activity_sources_for_category(category):
    if category in {"quiz_reading", "quiz", "reading", "video", "self_study"}:
        return {"LMS"}
    if category == "live_session":
        return {"Aptem"}
    return {"Aptem", "LMS"}


def _activity_matches_category(activity, category_filter):
    return (
        not category_filter
        or activity["category"] == category_filter
        or (category_filter == "quiz_reading" and activity["category"] in {"quiz", "reading"})
    )


def _sort_activity_summaries(activities):
    return sorted(
        activities,
        key=lambda item: (
            item.get("relevantDate") or "9999-12-31",
            _text(item.get("title")).lower(),
            _text(item.get("subtitle")).lower(),
            _text(item.get("id")),
        ),
    )


def _activity_stats_from_results(results, learner_count):
    stats = _empty_activity_stats()
    for learner in results:
        for activity in learner.get("activities") or []:
            _add_activity_stat(stats, activity)
    total_activities = sum(bucket["activities"] for bucket in stats.values())
    total_actual_hours = _round_hours(sum(bucket["actualHours"] for bucket in stats.values()))
    total_planned_hours = _round_hours(sum(bucket["plannedHours"] for bucket in stats.values()))
    total_done = sum(bucket["done"] for bucket in stats.values())
    return {
        "learners": learner_count,
        "activities": total_activities,
        "actualHours": total_actual_hours,
        "plannedHours": total_planned_hours,
        "done": total_done,
        "categories": stats,
    }


def _empty_activity_stats():
    return {
        "live_session": {"activities": 0, "actualHours": 0, "plannedHours": 0, "done": 0},
        "quiz_reading": {"activities": 0, "actualHours": 0, "plannedHours": 0, "done": 0},
        "video": {"activities": 0, "actualHours": 0, "plannedHours": 0, "done": 0},
        "assignment": {"activities": 0, "actualHours": 0, "plannedHours": 0, "done": 0},
        "self_study": {"activities": 0, "actualHours": 0, "plannedHours": 0, "done": 0},
        "assessment": {"activities": 0, "actualHours": 0, "plannedHours": 0, "done": 0},
        "other": {"activities": 0, "actualHours": 0, "plannedHours": 0, "done": 0},
    }


def _add_activity_stat(stats, activity):
    category = activity.get("category") or "other"
    if category in {"quiz", "reading"}:
        category = "quiz_reading"
    if category not in stats:
        category = "other"
    bucket = stats[category]
    bucket["activities"] += 1
    bucket["actualHours"] = _round_hours(bucket["actualHours"] + (activity.get("actualHours") or 0))
    bucket["plannedHours"] = _round_hours(bucket["plannedHours"] + (activity.get("plannedHours") or 0))
    if activity.get("done"):
        bucket["done"] += 1


def _raw_activity_stats(row):
    warnings = []
    activities = []
    aptem_components = _parse_json_value(row.get("Aptem_components"), "Aptem_components", warnings)
    aptem_items = aptem_components.get("components") if isinstance(aptem_components, dict) else aptem_components
    if isinstance(aptem_items, list):
        for index, component in enumerate(aptem_items):
            if not isinstance(component, dict):
                continue
            item = {
                "id": f"aptem:{_text(component.get('id') or component.get('component_id') or index)}",
                "source": "Aptem",
                "source_id": _text(component.get("id") or component.get("component_id") or index),
                "activity_name": _text(component.get("name")) or "Programme activity",
                "type": _text(component.get("type")),
                "status": _text(component.get("status")),
                "actual_hours": _number(component.get("hours")) or 0,
                "planned_hours": _number(component.get("planned_hours")) or 0,
                "relevant_date": _date_iso(component.get("end_date") or component.get("start_date")),
            }
            if not _is_future_date(item["relevant_date"]):
                activities.append(_compact_activity(item))

    lms_modules = _parse_json_value(row.get("LMS_modules_details"), "LMS_modules_details", warnings)
    lms_items = lms_modules.get("items") if isinstance(lms_modules, dict) else lms_modules
    if isinstance(lms_items, list):
        for index, source_item in enumerate(lms_items):
            if not isinstance(source_item, dict):
                continue
            item = {
                "id": f"lms:{_text(source_item.get('Course ID') or source_item.get('row_number') or index)}:{index}",
                "source": "LMS",
                "source_id": _text(source_item.get("Course ID") or source_item.get("row_number") or index),
                "course_module": _text(source_item.get("Module/Course") or source_item.get("Course")),
                "component_name": _text(source_item.get("Latest Quiz Title") or source_item.get("Completed Material Titles") or source_item.get("Module/Course") or source_item.get("Course")),
                "component_type": _text(source_item.get("from") or "LMS module"),
                "completion_status": _text(source_item.get("Course Status") or source_item.get("Latest Quiz Status")),
                "tracked_seconds": _integer(source_item.get("Total Tracked Time Seconds") or source_item.get("Course Elapsed Seconds") or source_item.get("Material Time Seconds")) or 0,
                "relevant_date": _date_iso(
                    source_item.get("Course Completed At")
                    or source_item.get("Latest Quiz Submitted At")
                    or source_item.get("Course Started At")
                    or source_item.get("Registered At")
                ),
            }
            if not _is_future_date(item["relevant_date"]):
                activities.append(_compact_activity(item))
    return activities


def _learner_summary(row):
    warnings = []
    aptem_components = _aptem_components(row, warnings)
    component_count = len(aptem_components)
    lms_items = _lms_items(row, warnings)
    return {
        "learnerId": str(row.get("Learner_ID") or ""),
        "fullName": row.get("Learner_name") or "",
        "programName": row.get("Programme_name") or "",
        "completedOtjh": row.get("Completed_OTJH"),
        "aptemComponentCount": component_count if aptem_components else None,
        "hasAptemData": bool(aptem_components),
        "hasLmsData": bool(lms_items) or bool(_text(row.get("LMS_Summary"))),
        "warnings": _dedupe_warnings(warnings),
    }


def _learner_list_summary(row):
    return {
        "learnerId": str(row.get("Learner_ID") or ""),
        "fullName": row.get("Learner_name") or "",
        "programName": row.get("Programme_name") or "",
        "completedOtjh": row.get("Completed_OTJH"),
        "aptemComponentCount": row.get("aptem_component_count"),
        "hasAptemData": bool(row.get("has_aptem_data")),
        "hasLmsData": bool(row.get("has_lms_data")),
        "warnings": [],
    }
