"""Build one learner's audit payload, activity summaries and list detail.

Moved from audit_api/views.py unchanged.
"""
import os

from audit_api.learner_audit.domain.activity_values import (
    _activity_matches_category,
    _activity_sources_for_category,
    _compact_activity,
    _learner_list_summary,
    _learner_summary,
    _sort_activity_summaries,
)
from audit_api.learner_audit.domain.audit_dates import _is_future_date
from audit_api.learner_audit.domain.audit_values import AUDIT_VERSION
from audit_api.learner_audit.domain.item_normalisation import (
    _aptem_components,
    _lms_items,
    _normalize_aptem_item,
    _normalize_lms_item,
    _programme_key,
    _status_bucket,
    _summary_from_lms_items,
    _summary_from_quiz_items,
)
from audit_api.learner_audit.domain.programme_months import (
    _apply_monthly_planned_totals,
    _empty_signoffs_by_month,
    _field_sources,
    _group_programme_structure_months,
    _programme_structure,
    _snapshot_hash,
)
from audit_api.learner_audit.domain.value_parsing import _dedupe_warnings, _round_hours, _warning
from audit_api.learner_audit.infrastructure.assignment_source import _fetch_assignment_items
from audit_api.learner_audit.infrastructure.attendance_source import _fetch_kbc_attendance_items
from audit_api.learner_audit.infrastructure.monthly_hours import _fetch_monthly_hours


def _build_audit_payload(row, monthly_hours=None):
    warnings = []
    programme_structure = _programme_structure(row)
    aptem_components = []
    lms_source_items = []
    aptem_items = _fetch_kbc_attendance_items(row.get("Learner_ID"))
    assignment_items = _fetch_assignment_items(row.get("Learner_ID"))
    monthly_hours = monthly_hours if monthly_hours is not None else _fetch_monthly_hours(row.get("Learner_ID"))
    programme_aptem_items = []
    lms_items = []

    for index, component in enumerate(aptem_components):
        item, item_warnings = _normalize_aptem_item(component, index)
        warnings.extend(item_warnings)
        if item:
            programme_aptem_items.append(item)
            aptem_items.append(item)

    for index, source_item in enumerate(lms_source_items):
        item, item_warnings = _normalize_lms_item(source_item, index)
        warnings.extend(item_warnings)
        if item:
            lms_items.append(item)

    if not isinstance(programme_structure, dict) or not isinstance(programme_structure.get("months"), list):
        warnings.append(_warning("missing_programme_structure", "Audit.learner_match.programme_structure is required for this report.", "Audit.learner_match.programme_structure", "error"))
        months = []
    else:
        months = _group_programme_structure_months(programme_structure, aptem_items, assignment_items, monthly_hours)
    lms_items = [
        item
        for month in months
        for week in month["weeks"]
        for item in week["lms_items"]
    ]
    aptem_items = [
        item
        for month in months
        for week in month["weeks"]
        for item in week["aptem_items"]
    ] + [
        item
        for month in months
        for item in month["undated_items"]
        if item.get("source") == "Aptem"
    ]
    signoffs = _empty_signoffs_by_month(months)
    lms_summary = _summary_from_lms_items(lms_items) or {}
    quiz_summary = _summary_from_quiz_items(lms_items) or {}
    components_completed = sum(1 for item in programme_aptem_items if _status_bucket(item["status"]) == "completed")
    total_planned_hours = _round_hours(sum(monthly_hours.get("planned", {}).values())) if monthly_hours.get("planned") else None
    completed_otjh = _round_hours(sum(monthly_hours.get("completed", {}).values())) if monthly_hours.get("completed") else None
    if not monthly_hours.get("planned"):
        warnings.append(_warning(
            "missing_monthly_planned_hours",
            "Monthly planned hours were not found in fetching_evidence.learner_hours_monthly.planned_hours_monthly for this learner.",
            "fetching_evidence.learner_hours_monthly.planned_hours_monthly",
            "error",
        ))
    if not monthly_hours.get("completed"):
        warnings.append(_warning(
            "missing_monthly_completed_hours",
            "Monthly completed hours were not found in fetching_evidence.learner_hours_monthly.completed_hours_monthly for this learner.",
            "fetching_evidence.learner_hours_monthly.completed_hours_monthly",
            "error",
        ))

    payload = {
        "learnerId": str(row.get("Learner_ID") or ""),
        "learner": {
            "id": row.get("Learner_ID"),
            "name": row.get("Learner_name"),
            "programme_name": row.get("Programme_name"),
            "programme_key": _programme_key(row),
            "programme_start_date": None,
            "employer": None,
            "epa": None,
            "epao": None,
            "company_logo_url": os.environ.get("AUDIT_COMPANY_LOGO_URL") or None,
        },
        "summary": {
            "completed_otjh": completed_otjh,
            "approved_hours": None,
            "planned_hours_month": None,
            "planned_hours_to_date": None,
            "total_programme_planned_hours": total_planned_hours,
            "ksb_progression": None,
            "lms_progress": lms_summary.get("lms_progress"),
            "tracked_seconds": lms_summary.get("tracked_seconds"),
            "components_completed": components_completed,
            "components_total": len(programme_aptem_items) if aptem_components else None,
            "quiz_attempts": quiz_summary.get("quiz_attempts"),
        },
        "months": months,
        "signoffs": signoffs,
        "warnings": _dedupe_warnings(warnings),
        "field_sources": _field_sources(),
        "source_status": {
            "has_aptem_data": bool(programme_aptem_items),
            "has_attendance_data": len(aptem_items) > len(programme_aptem_items),
            "has_assignment_data": bool(assignment_items),
            "has_lms_data": bool(lms_items),
            "has_monthly_planned_hours": bool(monthly_hours.get("planned")),
            "has_monthly_completed_hours": bool(monthly_hours.get("completed")),
            "lms_summary_fallback": False,
            "quiz_summary_fallback": False,
        },
        "audit_version": AUDIT_VERSION,
    }
    _apply_monthly_planned_totals(payload, monthly_hours)
    payload["snapshot_hash"] = _snapshot_hash(payload)
    return payload


def _learner_activity_summaries(row, category_filter="", attendance_items=None, assignment_items=None):
    warnings = []
    activities = []
    programme_structure = _programme_structure(row)
    if isinstance(programme_structure, dict):
        if assignment_items is None:
            assignment_items = _fetch_assignment_items(row.get("Learner_ID")) if category_filter in {"", "assignment", "assessment", "other"} else []
        months = _group_programme_structure_months(programme_structure, attendance_items or [], assignment_items)
        for month in months:
            for week in month["weeks"]:
                for item in week["aptem_items"] + week["lms_items"]:
                    if not _is_future_date(item.get("relevant_date")):
                        compact = _compact_activity(item)
                        if _activity_matches_category(compact, category_filter):
                            activities.append(compact)
            for item in month["undated_items"]:
                if not _is_future_date(item.get("relevant_date")):
                    compact = _compact_activity(item)
                    if _activity_matches_category(compact, category_filter):
                        activities.append(compact)
        return _sort_activity_summaries(activities)
    sources = _activity_sources_for_category(category_filter)
    if "Aptem" in sources:
        for item in attendance_items or []:
            if item and not _is_future_date(item.get("relevant_date")):
                compact = _compact_activity(item)
                if _activity_matches_category(compact, category_filter):
                    activities.append(compact)
        for index, component in enumerate(_aptem_components(row, warnings)):
            item, item_warnings = _normalize_aptem_item(component, index)
            warnings.extend(item_warnings)
            if item and not _is_future_date(item.get("relevant_date")):
                compact = _compact_activity(item)
                if _activity_matches_category(compact, category_filter):
                    activities.append(compact)
    if "LMS" in sources:
        for index, source_item in enumerate(_lms_items(row, warnings)):
            item, item_warnings = _normalize_lms_item(source_item, index)
            warnings.extend(item_warnings)
            if item and not _is_future_date(item.get("relevant_date")):
                compact = _compact_activity(item)
                if _activity_matches_category(compact, category_filter):
                    activities.append(compact)
    return _sort_activity_summaries(activities)


def _learner_list_detail(row, include_audit=False, include_activities=False, activity_category="", attendance_items=None, assignment_items=None):
    summary = _learner_summary(row) if include_audit else _learner_list_summary(row)
    if include_audit:
        summary["audit"] = _build_audit_payload(row)
    if include_activities:
        summary["activities"] = _learner_activity_summaries(row, activity_category, attendance_items, assignment_items)
    return summary
