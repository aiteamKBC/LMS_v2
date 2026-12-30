"""Flatten one learner_match programme_structure into activity, month-hours and OTJH rows; no I/O.

Moved from audit_api/learner_match_ledger_views.py unchanged.
"""
import collections

from audit_api.match_ledger.domain.session_matching import _norm_group, _parse_attendance_key
from audit_api.match_ledger.domain.value_parsing import (
    _clock,
    _completion_records,
    _iso_date,
    _lms_category,
    _normalize_ksbs,
    _period_of,
    _stamp_parts,
    _time_from_to,
    _to_float,
)


def _reading_quiz_rows(aptem_id, learner_name, month_no, month_unit, month_date,
                       planned_month_period, wrapper):
    """Turn a ``kind: "reading+quiz"`` week-group wrapper into ONE bundle activity
    row. The wrapper's nested materials (readings, quizzes, pdfs) are returned as
    a ``components`` list on that single row — so the group shows as one entry in
    the ledger and its detailed contents are revealed on the activity page. The
    group's ``week`` and ``KSBs`` describe the whole bundle."""
    items = [item for item in (wrapper.get("items") or []) if isinstance(item, dict)]
    if not items:
        return []
    group_week = wrapper.get("week") or None
    group_ksbs = _normalize_ksbs(wrapper.get("KSBs"))

    components = []
    planned_seconds_total = 0.0
    actual_seconds_total = 0.0
    completed_count = 0
    last_date = None
    # Earliest start / latest finish across the bundle's materials, each kept as
    # a (date, HH:MM) pair so the span can be rejected when it crosses days.
    first_start = None
    last_end = None
    category_counts = collections.Counter()
    for item in items:
        act = item.get("activity") if isinstance(item.get("activity"), dict) else {}
        duration = act.get("content_duration") if isinstance(act.get("content_duration"), dict) else {}
        planned_seconds = duration.get("seconds")
        if isinstance(planned_seconds, (int, float)):
            planned_seconds_total += planned_seconds
        # Actual = engineered OTJH-credited seconds (activity["otjh"]), not raw time.
        item_otjh = act.get("otjh") if isinstance(act.get("otjh"), dict) else {}
        otjh_seconds = _to_float(item_otjh.get("seconds"))
        spent = otjh_seconds if otjh_seconds is not None else act.get("time_spent_seconds")
        if isinstance(spent, (int, float)):
            actual_seconds_total += spent
        done = bool(act.get("completed"))
        if done:
            completed_count += 1
        item_date = _iso_date(act.get("completed_at")) or _iso_date(act.get("started_at"))
        if item_date and (last_date is None or item_date > last_date):
            last_date = item_date
        started = _stamp_parts(act.get("started_at"))
        if started and (first_start is None or started < first_start):
            first_start = started
        ended = _stamp_parts(act.get("completed_at"))
        if ended and (last_end is None or ended > last_end):
            last_end = ended
        material = (item.get("material_type") or "").strip() or "reading"
        category_counts[material] += 1
        attempt_records = act.get("quiz_attempt_records") or 0
        components.append({
            "component_id": item.get("component_id"),
            "title": item.get("title") or "Untitled material",
            "material_type": material,
            "material_format": act.get("material_format") or None,
            "iframe_url": item.get("iframe_url") or None,
            "status": act.get("status") or None,
            "done": done,
            "activity_date": item_date,
            "planned_hours": round(planned_seconds / 3600, 2) if isinstance(planned_seconds, (int, float)) and planned_seconds else None,
            "time_spent_formatted": item_otjh.get("logged_time") or act.get("time_spent_formatted") or None,
            "otjh_hours": _to_float(item_otjh.get("hours")),
            "otjh_credited": bool(item_otjh.get("credited")) if item_otjh else None,
            "attempt_number": act.get("attempt_number"),
            "highest_score": act.get("highest_score"),
            # Quiz result fields (null for readings/pdfs).
            "score_percent": act.get("score_percent"),
            "answered_questions": act.get("answered_questions"),
            "correct_answers": act.get("correct_answers"),
            "incorrect_answers": act.get("incorrect_answers"),
            # Whether a graded body exists to open (from the quiz_attempts column).
            "has_body": material == "quiz" and bool(attempt_records),
        })

    total = len(components)
    month_period = _period_of(last_date) or planned_month_period
    # A bundle spans several materials, so its span is only meaningful when they
    # were all worked on the same day — otherwise "19:04 – 21:30" would silently
    # hide a multi-day gap.
    same_day_span = (
        (first_start[1], last_end[1])
        if first_start and last_end and first_start[0] == last_end[0]
        else None
    )
    # Bundle id is stable across learners for the same week group, so the
    # cross-learner "who has this" view lines them up.
    week_slug = _norm_group(group_week).replace(" ", "-") if group_week else f"m{month_no}"
    bundle_id = f"rqb:{week_slug}"
    # A concise "quizzes / readings / pdfs" descriptor for the ledger row.
    breakdown = ", ".join(f"{count} {name}" for name, count in category_counts.most_common())
    return [{
        "id": f"{aptem_id}:{month_no}:rqb:{week_slug}",
        "mre_id": bundle_id,
        "learner": learner_name,
        "plan_id": bundle_id,
        "month_no": month_no,
        "month_unit": month_unit,
        "unit_planned_date": month_date,
        "activity_date": last_date,
        "learner_activity_date": last_date,
        "activity_period": month_period,
        "time_from_to": (
            f"{same_day_span[0]} – {same_day_span[1]}" if same_day_span else None
        ),
        "time_from": same_day_span[0] if same_day_span else None,
        "time_to": same_day_span[1] if same_day_span else None,
        "actual_lms_hours": round(actual_seconds_total / 3600, 2) if actual_seconds_total else None,
        "activity_category": "reading+quiz",
        "activity_unit": group_week or "Readings & quizzes",
        "section_title": group_week or None,
        # Completion counts are intentionally omitted for now — just the make-up.
        "activity_description": breakdown or None,
        "delivery_method": f"Readings & quizzes ({total} items)",
        "planned_hours": round(planned_seconds_total / 3600, 2) if planned_seconds_total else None,
        "source_course": None,
        "source_url": None,
        "source_basis": "reading+quiz",
        "created_at": None,
        "configured_duration": None,
        "week": group_week,
        "ksbs": group_ksbs,
        "components": components,
        "completed_count": completed_count,
        "component_total": total,
        "done": total > 0 and completed_count == total,
    }]


def _activities_for_row(aptem_id, learner_name, structure):
    """Flatten one learner's programme_structure into activity dicts matching
    the copy UI's ``LearnerActivity`` type (minus the removed KSB / evidence /
    week_sequence fields)."""
    activities = []
    months = structure.get("months") if isinstance(structure, dict) else None
    if not isinstance(months, list):
        return activities

    for month_index, month in enumerate(months):
        if not isinstance(month, dict):
            continue
        month_no = month_index + 1
        month_unit = month.get("month") or ""
        month_date = _iso_date(month.get("date"))
        planned_month_period = _period_of(month_date)

        # 1) LMS activities (videos, pdfs, quizzes, live lessons, ...)
        for index, item in enumerate(month.get("LMS activities") or []):
            if not isinstance(item, dict):
                continue
            # Week-group wrapper (shape: kind/week/items/_meta, no component_id at
            # the top level). "reading+quiz" groups nest their real materials under
            # `items`, each with its own per-learner `activity` — expand those into
            # rows instead of dropping the whole wrapper.
            if item.get("component_id") is None:
                if isinstance(item.get("items"), list):
                    activities.extend(_reading_quiz_rows(
                        aptem_id, learner_name, month_no, month_unit, month_date,
                        planned_month_period, item,
                    ))
                continue
            component_id = item.get("component_id")
            activity_date = _iso_date(item.get("completed_at")) or _iso_date(item.get("started_at"))
            # An activity's "period" is the month it actually happened; if it was
            # never started, bucket it under its planned month.
            month_period = _period_of(activity_date) or planned_month_period
            # Actual = the engineered OTJH-credited hours for this activity
            # (item["otjh"]["hours"]); fall back to raw tracked time when absent.
            otjh = item.get("otjh") if isinstance(item.get("otjh"), dict) else {}
            otjh_hours = _to_float(otjh.get("hours"))
            seconds = item.get("time_spent_seconds")
            actual_hours = otjh_hours if otjh_hours is not None else (
                round(seconds / 3600, 2) if isinstance(seconds, (int, float)) and seconds else None
            )
            planned_seconds = item.get("configured_duration_seconds")
            planned_hours = round(planned_seconds / 3600, 2) if isinstance(planned_seconds, (int, float)) and planned_seconds else None
            activities.append({
                "id": f"{aptem_id}:{month_no}:lms:{component_id}:{index}",
                "mre_id": str(component_id) if component_id is not None else "",
                "learner": learner_name,
                "plan_id": str(component_id) if component_id is not None else "",
                "month_no": month_no,
                "month_unit": month_unit,
                "unit_planned_date": month_date,
                "activity_date": activity_date,
                "learner_activity_date": activity_date,
                "activity_period": month_period,
                "time_from_to": _time_from_to(item.get("started_at"), item.get("completed_at")),
                # Same span split out, for the two-column "From / To" header.
                "time_from": _clock(item.get("started_at")),
                "time_to": _clock(item.get("completed_at")),
                "actual_lms_hours": actual_hours,
                "otjh_credited": bool(otjh.get("credited")) if otjh else None,
                "activity_category": _lms_category(item),
                "activity_unit": item.get("title") or "Untitled activity",
                "section_title": item.get("section_title") or item.get("section") or item.get("week") or None,
                "activity_description": None,
                "delivery_method": item.get("component_kind") or "",
                "planned_hours": planned_hours,
                "source_course": None,
                "source_url": item.get("preview_url") or None,
                "source_basis": item.get("post_type") or None,
                "created_at": item.get("created_at") or None,
                "configured_duration": item.get("configured_duration") or None,
                "week": item.get("week") or None,
                "ksbs": _normalize_ksbs(item.get("KSBs")),
                "completion_records": _completion_records(item),
                "done": bool(item.get("completed")),
            })

        # 2) Assignments
        for index, item in enumerate(month.get("assignment") or []):
            if not isinstance(item, dict):
                continue
            # Real completion date drives "when it happened"; a due date only
            # helps place an un-submitted assignment into a month bucket.
            activity_date = _iso_date(item.get("completed_date"))
            month_period = _period_of(activity_date) or _period_of(item.get("due_date")) or planned_month_period
            activities.append({
                "id": f"{aptem_id}:{month_no}:asg:{item.get('assignment_id')}:{index}",
                "mre_id": str(item.get("assignment_id") or ""),
                "learner": learner_name,
                "plan_id": str(item.get("assignment_id") or ""),
                "month_no": month_no,
                "month_unit": month_unit,
                "unit_planned_date": month_date,
                "activity_date": activity_date,
                "learner_activity_date": activity_date,
                "activity_period": month_period,
                # Assignments/attendance carry dates only — no time of day.
                "time_from_to": None,
                "time_from": None,
                "time_to": None,
                "actual_lms_hours": _to_float(item.get("actual_hours")),
                "activity_category": "assignment",
                "activity_unit": item.get("name") or "Assignment",
                "section_title": item.get("section_title") or item.get("section") or None,
                "activity_description": item.get("status") or None,
                "delivery_method": "assignment",
                "planned_hours": _to_float(item.get("planned_hours")),
                "source_course": None,
                "source_url": None,
                "source_basis": "assignment",
                "created_at": None,
                "configured_duration": None,
                "week": None,
                "ksbs": _normalize_ksbs(item.get("KSBs")),
                "done": (item.get("status") or "").lower() == "completed",
            })

        # 3) Attendance (live sessions)
        for index, item in enumerate(month.get("attendance") or []):
            if not isinstance(item, dict):
                continue
            activity_date = _iso_date(item.get("date"))
            month_period = _period_of(activity_date) or planned_month_period
            attended = item.get("attended")
            # Session identity from the key (date + normalised group) — lets us
            # gather every learner who attended the same live session.
            parsed_key = _parse_attendance_key(item.get("key"))
            session_date = parsed_key[1] if parsed_key else activity_date
            session_group = _norm_group(parsed_key[2]) if parsed_key else ""
            activities.append({
                "id": f"{aptem_id}:{month_no}:att:{item.get('key')}:{index}",
                "mre_id": str(item.get("key") or ""),
                "learner": learner_name,
                "plan_id": str(item.get("key") or ""),
                "month_no": month_no,
                "month_unit": month_unit,
                "unit_planned_date": month_date,
                "activity_date": activity_date,
                "learner_activity_date": activity_date,
                "activity_period": month_period,
                # Assignments/attendance carry dates only — no time of day.
                "time_from_to": None,
                "time_from": None,
                "time_to": None,
                "actual_lms_hours": _to_float(item.get("actual_hours")),
                "activity_category": "attendance",
                "activity_unit": item.get("module") or "Attendance",
                "section_title": item.get("section_title") or item.get("section") or None,
                "activity_description": None,
                "delivery_method": "attendance",
                "planned_hours": _to_float(item.get("planned_hours")),
                "source_course": None,
                "source_url": None,
                "source_basis": "attendance",
                "created_at": None,
                "configured_duration": None,
                "week": None,
                "ksbs": _normalize_ksbs(item.get("KSBs")),
                "session_date": session_date,
                "session_group": session_group,
                "done": bool(attended),
            })

    return activities


def _month_hours_for_row(structure):
    """Map each month's curated ``hours`` block to its period. These are the
    authoritative planned/completed hour totals (the per-activity ``time_spent``
    tracking in the LMS is noisy, so summaries use these instead)."""
    result = {}
    months = structure.get("months") if isinstance(structure, dict) else None
    if not isinstance(months, list):
        return result
    for month in months:
        if not isinstance(month, dict):
            continue
        period = _period_of(_iso_date(month.get("date")))
        hours = month.get("hours") if isinstance(month.get("hours"), dict) else {}
        if not period:
            continue
        result[period] = {
            "planned": _to_float(hours.get("planned")) or 0.0,
            "completed": _to_float(hours.get("completed")) or 0.0,
        }
    return result


def _otjh_for_row(structure):
    """Pull the off-the-job-hours adjustment data out of a learner's structure:
    the top-level ``otjh_summary`` and a ``{period -> months[].otjh_adjustment}``
    map. These carry the engineered per-month hour breakdown (att/asg/lms vs the
    Aptem actual) and the review ``flagged`` status."""
    summary = structure.get("otjh_summary") if isinstance(structure, dict) else None
    summary = summary if isinstance(summary, dict) else None
    months_map = {}
    months = structure.get("months") if isinstance(structure, dict) else None
    if isinstance(months, list):
        for month in months:
            if not isinstance(month, dict):
                continue
            adjustment = month.get("otjh_adjustment")
            if not isinstance(adjustment, dict):
                continue
            period = _period_of(_iso_date(month.get("date")))
            if period:
                months_map[period] = adjustment
    return summary, months_map
