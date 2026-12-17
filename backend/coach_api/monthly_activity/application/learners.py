"""Monthly activity rows per learner."""

from coach_api.caseload.application.ksb_details import completed_ksb_codes
from coach_api.caseload.application.metrics import learner_activity_feed_entries
from coach_api.caseload.application.otjh import monthly_target_training_plan
from coach_api.caseload.domain.ksb_progress import is_evidence_entry
from coach_api.models import CoachCalendarEvent
from coach_api.monthly_activity.application.labels import monthly_event_type_label
from coach_api.monthly_activity.domain.entries import build_monthly_activity_item
from coach_api.monthly_activity.domain.entries import entry_activity_date
from coach_api.monthly_activity.domain.entries import entry_is_between
from coach_api.monthly_activity.domain.entries import format_hours_number
from coach_api.monthly_activity.domain.entries import monthly_activity_dedupe_identity
from coach_api.monthly_activity.domain.entries import monthly_activity_identity
from coach_api.monthly_activity.domain.entries import monthly_event_display_date
from coach_api.monthly_activity.domain.entries import monthly_event_matches_learner
from coach_api.monthly_activity.domain.entries import monthly_learning_detail
from coach_api.monthly_activity.domain.entries import monthly_learning_title
from coach_api.monthly_activity.domain.entries import monthly_learning_tone
from coach_api.monthly_activity.domain.entries import monthly_learning_type
from coach_api.monthly_activity.domain.entries import reported_minutes
from coach_api.monthly_activity.domain.targets import curriculum_monthly_target_hours
from coach_api.monthly_activity.domain.targets import monthly_target_start_date
from coach_api.review_categories import review_event_category
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import list_or_empty
from coach_api.shared.domain.values import percentage
from coach_api.timetable.domain.events import CATCH_UP_EVENT_TYPE
from collections import defaultdict
from datetime import date
from django.db.models import Q
from learner_api.active_users import dedupe_otjh_progress_records
from learner_api.models import LearnerProfile
from learner_api.models import LearnerProgressEntry
from types import SimpleNamespace


def monthly_status_label(status: str) -> str:
    value = clean_text(status).lower()
    if value == CoachCalendarEvent.STATUS_NOT_SCHEDULED:
        return "Not Scheduled"
    if value == CoachCalendarEvent.STATUS_IN_PROGRESS:
        return "In progress"
    return value.replace("-", " ").title() if value else "--"


def monthly_event_is_unscheduled(status: str) -> bool:
    value = clean_text(status).lower().replace("_", "-")
    return value in {
        CoachCalendarEvent.STATUS_NOT_SCHEDULED,
        "needs-schedule",
        "need-schedule",
    } or value.replace("-", " ") in {"needs schedule", "need schedule"}


def monthly_event_tone(event: dict) -> str:
    status = clean_text(event.get("status")).lower()
    if status == CoachCalendarEvent.STATUS_COMPLETED:
        return "emerald"
    if status == CoachCalendarEvent.STATUS_NOT_SCHEDULED:
        return "amber"
    if status == CoachCalendarEvent.STATUS_CANCELLED:
        return "red"
    return "primary"


def build_monthly_activity_learner(
    row: LearnerProfile | SimpleNamespace,
    learner: dict,
    events: list[dict],
    start_date: date,
    end_date: date,
    attendance_rows: list[dict] | None = None,
    expected_otjh_by_component_id: dict[str, float] | None = None,
) -> dict:
    progress_entries = [
        entry for entry in list_or_empty(
            getattr(row, "_monthly_activity_progress", None)
            if hasattr(row, "_monthly_activity_progress") else row.training_plan_progress
        ) if isinstance(entry, dict)
    ]
    activity_entries = learner_activity_feed_entries(row)
    monthly_progress = [entry for entry in progress_entries if entry_is_between(entry, start_date, end_date)]
    monthly_feed = [entry for entry in activity_entries if entry_is_between(entry, start_date, end_date)]
    learner_events = [
        event
        for event in events
        if monthly_event_matches_learner(event, learner)
    ]

    deduped_monthly_progress = dedupe_otjh_progress_records(monthly_progress)
    monthly_hours = round(sum(reported_minutes(entry.get("reportedTime")) for entry in deduped_monthly_progress) / 60, 1)
    quizzes = sum(1 for entry in deduped_monthly_progress if clean_text(entry.get("kind")).lower() == "quiz")
    videos = sum(1 for entry in deduped_monthly_progress if clean_text(entry.get("kind")).lower() == "video")
    components = sum(1 for entry in deduped_monthly_progress if clean_text(entry.get("kind")).lower() == "component")
    reflections = sum(1 for entry in deduped_monthly_progress if clean_text(entry.get("feedback")))
    evidence_keys = {
        monthly_activity_dedupe_identity(entry, index)
        for index, entry in enumerate([*monthly_progress, *monthly_feed])
        if is_evidence_entry(entry)
    }
    monthly_ksb_codes = completed_ksb_codes(deduped_monthly_progress, [])

    active_learner_events = [
        event
        for event in learner_events
        if clean_text(event.get("status")).lower() != CoachCalendarEvent.STATUS_CANCELLED
    ]
    event_sources = [review_event_category(event) for event in active_learner_events]
    mcm_count = event_sources.count("mcr")
    review_count = event_sources.count("progress-review")
    catchup_count = event_sources.count(CATCH_UP_EVENT_TYPE)
    needs_schedule_count = sum(
        1 for event in learner_events if monthly_event_is_unscheduled(event.get("status"))
    )
    booked_count = sum(
        1
        for event in learner_events
        if clean_text(event.get("status")).lower()
        in {CoachCalendarEvent.STATUS_SCHEDULED, CoachCalendarEvent.STATUS_IN_PROGRESS, CoachCalendarEvent.STATUS_COMPLETED, "confirmed"}
    )

    activities: list[dict] = []
    seen_activity_keys: set[str] = set()
    credited_progress_keys: set[str] = set()

    for index, event in enumerate(learner_events):
        event_status = clean_text(event.get("status")).lower()
        if event_status == CoachCalendarEvent.STATUS_CANCELLED:
            continue
        event_date = monthly_event_display_date(event)
        if not event_date:
            continue
        activity_key = f"event:{clean_text(event.get('eventKey') or event.get('id')) or index}"
        seen_activity_keys.add(activity_key)
        activities.append(
            build_monthly_activity_item(
                item_id=activity_key,
                item_date=event_date,
                item_type=monthly_event_type_label(event),
                title=clean_text(event.get("title")) or monthly_event_type_label(event),
                detail=f"{monthly_status_label(clean_text(event.get('status')))} - {clean_text(event.get('timeLabel')) or 'Time TBC'}",
                tone=monthly_event_tone(event),
                source="calendar",
                status=clean_text(event.get("status")),
                time_label=clean_text(event.get("timeLabel")) or "Time TBC",
            )
        )

    # The journal and Actual hours must use the same credited records. Rendering
    # the raw activity feed first showed repeat submissions that OTJH
    # deduplication correctly counted once, making the visible rows disagree
    # with the headline total.
    for index, entry in enumerate(deduped_monthly_progress):
        identity = monthly_activity_identity(entry, index)
        dedupe_key = f"learning:{monthly_activity_dedupe_identity(entry, index)}"
        if dedupe_key in seen_activity_keys:
            continue
        seen_activity_keys.add(dedupe_key)
        credited_progress_keys.add(dedupe_key)
        entry_date = entry_activity_date(entry)
        if not entry_date:
            continue
        activities.append(
            build_monthly_activity_item(
                item_id=f"progress:{identity}",
                item_date=entry_date,
                item_type=monthly_learning_type(entry),
                title=monthly_learning_title(entry),
                detail=monthly_learning_detail(entry),
                tone=monthly_learning_tone(entry),
                source="training-plan-progress",
            )
        )

    # Keep standalone feed entries that have no matching credited progress
    # record. Multiple quiz attempts remain distinct audit rows.
    for index, entry in enumerate(monthly_feed):
        activity_key = f"feed:{monthly_activity_identity(entry, index)}"
        dedupe_key = f"learning:{monthly_activity_dedupe_identity(entry, index)}"
        if activity_key in seen_activity_keys or dedupe_key in credited_progress_keys:
            continue
        seen_activity_keys.add(activity_key)
        entry_date = entry_activity_date(entry)
        if not entry_date:
            continue
        activities.append(
            build_monthly_activity_item(
                item_id=activity_key,
                item_date=entry_date,
                item_type=monthly_learning_type(entry),
                title=monthly_learning_title(entry),
                detail=monthly_learning_detail(entry),
                tone=monthly_learning_tone(entry),
                source="activity-feed",
            )
        )

    for index, attendance_row in enumerate(attendance_rows or []):
        session_date = attendance_row.get("session_date")
        if not isinstance(session_date, date) or not (start_date <= session_date <= end_date):
            continue
        status = clean_text(attendance_row.get("attendance_status")).lower()
        activities.append(
            build_monthly_activity_item(
                item_id=f"attendance:{attendance_row.get('session_id')}:{index}",
                item_date=session_date,
                item_type="Attendance",
                title=clean_text(attendance_row.get("session_title")) or "Live session",
                detail="Present" if status == "present" else "Absent",
                tone="emerald" if status == "present" else "red",
                source="attendance",
                status=status,
            )
        )

    activities.sort(key=lambda item: (item["date"], item["title"]), reverse=True)

    needs_action: list[str] = []
    if not monthly_progress:
        needs_action.append("No learning activity this month")
    if mcm_count == 0:
        needs_action.append("Need MCM schedule")
    if review_count == 0:
        needs_action.append("Need PR schedule")
    if not evidence_keys:
        needs_action.append("No evidence this month")
    if monthly_hours <= 0:
        needs_action.append("No OTJH logged")
    if needs_schedule_count:
        needs_action.append(f"{needs_schedule_count} session{'s' if needs_schedule_count != 1 else ''} need schedule")

    otjh_status = clean_text(learner.get("otjhStatus")).lower()
    if otjh_status == "at risk" or len(needs_action) >= 3:
        monthly_status = "at-risk"
    elif needs_action:
        monthly_status = "need-attention"
    else:
        monthly_status = "on-track"

    last_activity = activities[0] if activities else None
    target_training_plan = monthly_target_training_plan(row)
    monthly_target_hours = curriculum_monthly_target_hours(
        target_training_plan,
        monthly_target_start_date(row),
        start_date,
        end_date,
        expected_otjh_by_component_id or {},
    )

    return {
        "id": learner["id"],
        "name": learner["name"],
        "initials": learner["initials"],
        "learnerType": learner.get("learnerType"),
        "enrolmentId": learner.get("enrolmentId"),
        "currentModule": learner.get("currentModule"),
        "currentWeek": learner.get("currentWeek"),
        "componentsTargetToDate": learner.get("componentsTargetToDate"),
        "email": learner.get("email"),
        "cohortName": learner.get("cohortName") or "--",
        "group": learner.get("group") or "--",
        "programme": clean_text(getattr(row, "programme", "")) or learner.get("cohortName") or "--",
        "status": monthly_status,
        "otjhStatus": learner.get("otjhStatus") or "--",
        "lastActivityDate": last_activity["date"] if last_activity else None,
        "lastActivityLabel": last_activity["title"] if last_activity else "--",
        "learning": {
            "total": len(deduped_monthly_progress),
            "quizzes": quizzes,
            "videos": videos,
            "components": components,
            "reflections": reflections,
        },
        "coaching": {
            "total": len(active_learner_events),
            "booked": booked_count,
            "needsSchedule": needs_schedule_count,
            "mcm": mcm_count,
            "progressReviews": review_count,
            "catchups": catchup_count,
        },
        "evidence": {
            "submitted": len(evidence_keys),
            "latestDate": next((item["date"] for item in activities if item["type"].lower() == "evidence"), None),
        },
        "ksb": {
            "touched": len(monthly_ksb_codes),
            "codes": sorted(monthly_ksb_codes),
        },
        "otjh": {
            "monthlyHours": monthly_hours,
            "monthlyHoursLabel": f"{format_hours_number(monthly_hours)}h",
            "monthlyTarget": monthly_target_hours,
            "progress": percentage(monthly_hours, monthly_target_hours),
            "completed": learner.get("otjhCompleted") or 0,
            "target": learner.get("otjhTarget") or 0,
        },
        "needsAction": needs_action[:5],
        "activities": activities,
    }


def monthly_activity_progress_by_profile(rows) -> dict[int, list[dict]]:
    """Read only normalized progress facts consumed by Monthly Activity."""
    profile_ids = [int(row.id) for row in rows if getattr(row, "id", None)]
    result: dict[int, list[dict]] = defaultdict(list)
    if not profile_ids:
        return result
    entries = (
        LearnerProgressEntry.objects.filter(
            learner_id__in=profile_ids, deleted_at__isnull=True,
        ).exclude(kind="activity_event").filter(
            Q(free_course_ref__isnull=True) | Q(free_course_ref=""),
            Q(free_component_ref__isnull=True) | Q(free_component_ref=""),
        ).prefetch_related("ksb_links").order_by("learner_id", "submitted_at", "id")
    )
    for entry in entries:
        result[int(entry.learner_id)].append({
            "id": str(entry.id),
            "kind": entry.kind,
            "moduleId": entry.module_ref,
            "moduleTitle": entry.module_title,
            "weekId": entry.week_ref,
            "weekTitle": entry.week_title,
            "componentId": entry.component_ref,
            "componentTitle": entry.component_title,
            "componentType": entry.component_type,
            "quizId": entry.quiz_ref,
            "passed": entry.passed,
            "feedback": entry.feedback,
            "reportedTime": entry.reported_time,
            "claimedSeconds": entry.claimed_seconds,
            "verifiedSeconds": entry.verified_seconds,
            "startedAt": entry.started_at.isoformat() if entry.started_at else "",
            "submittedAt": entry.submitted_at.isoformat() if entry.submitted_at else "",
            "declaredCompletedAt": (
                entry.declared_completed_at.isoformat() if entry.declared_completed_at else ""
            ),
            "ksbs": [link.ksb_code for link in entry.ksb_links.all()],
        })
    return result
