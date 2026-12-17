"""Attendance rows, review history and latest review dates for the caseload dashboard."""

from learner_api.aptem_review_visibility import ABSENT, UNKNOWN, confirmed_absent_sql, modern_review_state
from coach_api.caseload.application.metrics import caseload_canonical_attendance
from coach_api.caseload.infrastructure.aptem_ids import caseload_aptem_ids
from coach_api.caseload.infrastructure.aptem_ids import resolve_effective_aptem_ids
from coach_api.models import CoachCalendarEvent
from coach_api.review_categories import review_event_category
from coach_api.shared.domain.dates import format_date
from coach_api.shared.domain.dates import format_date_value
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.dates import parse_schedule_date
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.domain.values import to_int
from coach_api.shared.infrastructure.databases import get_learner_db_alias
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.application.events import build_timetable_event_key
from coach_api.timetable.application.events import overlay_calendar_record
from coach_api.timetable.application.review_events import fetch_aptem_review_events
from coach_api.timetable.application.review_events import resolve_coach_review_events
from coach_api.timetable.infrastructure.calendar_records import fetch_calendar_event_records
from datetime import date
from datetime import datetime
from django.db import connections
from django.db.models.functions import Lower
from django.db.models.functions import Trim
from learner_api.models import LearnerProfile
from learner_api.review_history import REVIEW_TYPES
from learner_api.review_history import _serialize_review
import curriculum_api.review_management.domain.occurrence_identity as review_domain_occurrence_identity


def dashboard_attendance_rows(
    rows,
    learners: list[dict],
    *,
    aptem_by_profile: dict[int, int] | None = None,
) -> list[dict]:
    """Dashboard attendance from the same register used by learner pages."""
    if not learners:
        return []
    aptem_by_profile = aptem_by_profile if aptem_by_profile is not None else caseload_aptem_ids(rows)
    summaries = caseload_canonical_attendance(rows)

    payload = []
    for learner in learners:
        learner_id = to_int(learner.get("id"))
        metrics = summaries.get(learner_id)
        # A row with no register behind it carries nothing the client can
        # use -- `mergeAttendanceRates` would read it as "no attendance"
        # either way -- so it is left out rather than padding the payload.
        if metrics is None:
            continue
        # .get, not indexing: this enriches whatever the serializer produced,
        # and must never be the reason the whole dashboard 503s.
        last_session_date = metrics.get("lastSessionDate")
        payload.append({
            "id": learner.get("id"),
            "learner": learner.get("name"),
            "email": learner.get("email"),
            "attendance": metrics.get("rate", metrics.get("attendanceRate")),
            "hasAttendance": True,
            "sessions": metrics["sessions"],
            "present": metrics["present"],
            "absent": metrics["absent"],
            "consecutiveMissed": metrics.get("consecutiveMissed", 0),
            "lastSession": format_date_value(last_session_date),
            "lastSessionDate": last_session_date.isoformat() if hasattr(last_session_date, "isoformat") else last_session_date,
        })
    return payload


def dashboard_review_history(
    rows,
    *,
    aptem_by_profile: dict[int, int] | None = None,
    current_only: bool = False,
    absent_only: bool = False,
    include_sections: bool = True,
) -> dict[int, dict]:
    """Read imported Aptem reviews for the dashboard caseload in one query.

    The learner workspace uses ``Learner.reviews`` for imported history. Keep
    that same source here, while preserving the dashboard's existing
    Curriculum/timetable data for future scheduled reviews. Learners without a
    valid Aptem id are deliberately omitted.
    """
    aptem_by_profile = aptem_by_profile if aptem_by_profile is not None else caseload_aptem_ids(rows)
    if not aptem_by_profile:
        return {}

    profile_ids = sorted(aptem_by_profile)
    placeholders = ", ".join(["%s"] * len(profile_ids))
    absent_condition = f"AND COALESCE({confirmed_absent_sql('reviews')}, FALSE)" if absent_only else ""
    # review_data.sections is the captured review form (~94 KB a review on
    # Dev). Callers that only need dates/status/visibility skip it; the
    # visibility and serializer keys (aptem_modern, source_metadata, ...) stay.
    review_data_sql = (
        "review_data" if include_sections else
        "CASE WHEN jsonb_typeof(review_data) = 'object' THEN review_data - 'sections' "
        "ELSE review_data END AS review_data"
    )
    query = f"""
        SELECT learner_id, id, aptem_review_id, review_name, review_type,
               reviewer_name, learner_name, planned_scheduled_date,
               completed_date, status, {review_data_sql}, extraction_status, last_error
        FROM "Learner".reviews reviews
        WHERE learner_id IN ({placeholders})
          AND NULLIF(BTRIM(review_type), '') IS NOT NULL
          {absent_condition}
        ORDER BY COALESCE(completed_date, planned_scheduled_date) DESC NULLS LAST,
                 id DESC
    """

    try:
        connection = connections[get_learner_db_alias()]
        with connection.cursor() as cursor:
            cursor.execute(query, profile_ids)
            columns = [column[0] for column in cursor.description]
            raw_rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
    except Exception as exc:
        # Review history is an optional enrichment. A missing or unavailable
        # import table must not take the whole coach dashboard down.
        logger.warning("Could not load dashboard review history: %s", exc)
        return {}

    monthly_coaching_types = {
        clean_text(review_type).casefold()
        for review_type in REVIEW_TYPES["monthly-coaching"]
    }
    grouped = {
        profile_id: {
            "id": str(profile_id),
            "aptemId": str(aptem_by_profile[profile_id]),
            "mcm": [],
            "reviews": [],
        }
        for profile_id in profile_ids
    }
    unknown_visibility = 0
    for row in raw_rows:
        try:
            profile_id = int(row.get("learner_id"))
        except (TypeError, ValueError):
            continue
        learner_history = grouped.get(profile_id)
        if learner_history is None:
            continue
        if current_only:
            visibility = modern_review_state(row)
            if visibility == ABSENT:
                continue
            if visibility == UNKNOWN:
                unknown_visibility += 1

        review = _serialize_review(row, {})
        category = (
            "mcm"
            if clean_text(review.get("type")).casefold() in monthly_coaching_types
            else "reviews"
        )
        learner_history[category].append(review)

    if unknown_visibility:
        logger.info("aptem_modern_visibility_unknown source=coach_dashboard count=%s", unknown_visibility)
    return {
        profile_id: history
        for profile_id, history in grouped.items()
        if history["mcm"] or history["reviews"]
    }


def latest_completed_review_dates_from_events(rows, events) -> dict[int, dict[str, str | None]]:
    """Select completed PR/MCM dates by stable profile id from resolved events.

    ``reviewCompletedAt`` is deliberately required. A planned/target/display
    date is never evidence that a Review completed, and confirmed, scheduled
    and in-progress occurrences are never treated as completed.
    """
    profile_ids = {int(row.id) for row in rows or [] if getattr(row, "id", None) is not None}
    latest: dict[int, dict[str, date | None]] = {
        profile_id: {"lastPr": None, "lastMcm": None}
        for profile_id in profile_ids
    }
    for event in events or []:
        if clean_text(event.get("status")).casefold() != CoachCalendarEvent.STATUS_COMPLETED:
            continue
        source = review_event_category(event)
        field = "lastPr" if source == "progress-review" else "lastMcm" if source == "mcr" else None
        if field is None:
            continue
        try:
            profile_id = int(clean_text(event.get("learnerId")))
        except (TypeError, ValueError):
            continue
        target = latest.get(profile_id)
        if target is None:
            continue
        completed_at = parse_date_value(event.get("reviewCompletedAt"))
        if isinstance(completed_at, datetime):
            completed_at = completed_at.date()
        if not isinstance(completed_at, date):
            continue
        if target[field] is None or completed_at > target[field]:
            target[field] = completed_at
    return {
        profile_id: {
            "lastPr": format_date(values["lastPr"]) if values["lastPr"] else None,
            "lastMcm": format_date(values["lastMcm"]) if values["lastMcm"] else None,
        }
        for profile_id, values in latest.items()
    }


def dashboard_imported_completed_review_dates(profile_ids, *, owner_email, owner_name):
    """Repair old Aptem PR snapshot dates with scoped reads, without native planning.

    The date-only dashboard rows do not contain the Aptem identity bridge, so
    load the small set of identity/display fields the imported adapter needs.
    """
    from coach_api.review_sources import enrich_imported_events

    profiles = list(LearnerProfile.objects.annotate(
        coach_email_key=Lower(Trim("coach_email")),
    ).filter(coach_email_key=normalize_email(owner_email), pk__in=profile_ids).only(
        "id", "aptem_id", "enrolment_id", "full_name", "email", "learner_type",
        "programme_id", "cohort_id", "group_id", "programme_record__name",
        "cohort_record__cohort_name", "group_record__group_name",
    ).select_related("programme_record", "cohort_record", "group_record"))
    aptem_by_profile, _conflicts = resolve_effective_aptem_ids(profiles)
    if not aptem_by_profile:
        return {}
    events, _contributors = fetch_aptem_review_events(
        profiles, aptem_by_profile, owner_email=owner_email, owner_name=owner_name,
    )
    return latest_completed_review_dates_from_events(
        [profile for profile in profiles if profile.id in aptem_by_profile],
        enrich_imported_events(events),
    )


def dashboard_latest_completed_review_dates(
    rows,
    *,
    owner_email: str,
    owner_name: str,
) -> dict[int, dict[str, str | None]]:
    """Resolve unbounded completed history with the shared Aptem/native rule."""
    rows = list(rows or [])
    empty = latest_completed_review_dates_from_events(rows, [])
    if not rows:
        return empty
    try:
        resolved = resolve_coach_review_events(owner_email, owner_name, rows)
        events = list(resolved.get("events", []))
        curriculum_events = [event for event in events if event.get("reviewSource") == "curriculum"]
        if curriculum_events:
            legacy_keys = [
                build_timetable_event_key(
                    int(event["learnerId"]),
                    event["source"],
                    event["sequence"],
                    parse_schedule_date(event["targetDate"]),
                )
                for event in curriculum_events
            ]
            legacy_records = fetch_calendar_event_records(owner_email, legacy_keys)
            record_map = review_domain_occurrence_identity.reconcile_review_event_keys(
                curriculum_events,
                list(legacy_records.values()),
            )
            record_map.update(fetch_calendar_event_records(
                owner_email,
                [event["eventKey"] for event in curriculum_events],
            ))
            overlaid = {
                event["eventKey"]: overlay_calendar_record(event, record_map.get(event["eventKey"]))
                for event in curriculum_events
            }
            events = [overlaid.get(event.get("eventKey"), event) for event in events]
        from coach_api.review_sources import enrich_imported_events
        aptem_events = [event for event in events if event.get("reviewSource") == "aptem"]
        enriched = {event["eventKey"]: event for event in enrich_imported_events(aptem_events)}
        events = [enriched.get(event.get("eventKey"), event) for event in events]
        return latest_completed_review_dates_from_events(rows, events)
    except Exception as exc:
        logger.warning("Could not resolve latest completed review dates: %s", exc)
        return empty
