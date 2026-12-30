"""Read a coach's Aptem progress reviews as calendar events, and which profiles have an
Aptem MCM.
"""
import re
from coach_api.models import CoachCalendarEvent
from coach_api.reviews.application.imported import _imported_review_has_usable_form
from coach_api.reviews.domain.types import EVENT_TYPE_FALLBACK_TITLES
from coach_api.shared.domain.dates import parse_schedule_date
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.databases import get_learner_db_alias
from coach_api.shared.infrastructure.log import logger
from datetime import date

from coach_api.timetable.application.events import generated_event_priority
from django.conf import settings
from django.db import connections
from learner_api.aptem_review_visibility import ABSENT, UNKNOWN, modern_review_state
from learner_api.models import LearnerProfile
from learner_api.review_history import REVIEW_TYPES, _serialize_review


def fetch_aptem_review_events(
    learners: list[LearnerProfile],
    aptem_by_profile: dict[int, int],
    *,
    owner_email: str,
    owner_name: str,
    start_date: date | None = None,
    end_date: date | None = None,
    projection_month: str | None = None,
    projection_review_ids: list | None = None,
    projection_event_keys: list | None = None,
    calendar_window: tuple[date, date] | None = None,
) -> tuple[list[dict], set[int]]:
    """Shape verified Aptem rows as the common coach calendar event contract."""
    from coach_api.review_sources import imported_identity, imported_learner_identity, number_imported_events
    if not aptem_by_profile:
        return [], set()

    profiles_by_aptem: dict[str, LearnerProfile] = {}
    duplicate_aptem_ids: set[str] = set()
    learners_by_profile = {int(row.id): row for row in learners}
    for profile_id, aptem_id in aptem_by_profile.items():
        key = str(aptem_id)
        if key in profiles_by_aptem:
            duplicate_aptem_ids.add(key)
            continue
        learner = learners_by_profile.get(profile_id)
        if learner is not None:
            profiles_by_aptem[key] = learner
    for key in duplicate_aptem_ids:
        profiles_by_aptem.pop(key, None)
    if not profiles_by_aptem:
        return [], set()

    profile_ids = sorted(int(row.id) for row in profiles_by_aptem.values())
    window = None
    if calendar_window is not None:
        from coach_api.calendar_review_window import imported_review_window
        window = imported_review_window(list(profiles_by_aptem.values()),
            {pk: aptem_by_profile[pk] for pk in profile_ids},
            start=calendar_window[0], end=calendar_window[1], using=get_learner_db_alias())
        if not window.sequences:
            return [], window.contributors
    source_identities = {row.id: imported_learner_identity(row) for row in profiles_by_aptem.values()}
    query_params: list = [profile_ids]
    monthly_types = {clean_text(value).casefold() for value in REVIEW_TYPES["monthly-coaching"]}
    # Number the complete imported plan before applying a role's display window.
    query = f"""
        SELECT lr.learner_id, lr.id, lr.aptem_review_id, lr.review_name,
               lr.review_type, lr.reviewer_name, lr.learner_name,
               lr.planned_scheduled_date, lr.completed_date, lr.status,
               jsonb_build_object(
                   'aptem_learner_id', lr.review_data ->> 'aptem_learner_id',
                   'source_metadata', jsonb_build_object(
                       'Planned / Scheduled Date', lr.review_data #>> '{{source_metadata,Planned / Scheduled Date}}',
                       'Completed Date', lr.review_data #>> '{{source_metadata,Completed Date}}',
                       'Reviewer', lr.review_data #>> '{{source_metadata,Reviewer}}',
                       'Status', lr.review_data #>> '{{source_metadata,Status}}'
                   ),
                    'aptem_modern', lr.review_data -> 'aptem_modern',
                    'live_odata', jsonb_build_object(
                        'PlannedDate', lr.review_data #>> '{{live_odata,PlannedDate}}'
                    )
               ) AS review_data,
               lr.extraction_status, lr.last_error,
               (
                   EXISTS (
                       SELECT 1
                       FROM "Learner".review_sections section
                       WHERE section.review_id = lr.id
                   )
                   OR EXISTS (
                       SELECT 1
                       FROM jsonb_array_elements(
                           CASE
                               WHEN jsonb_typeof(lr.review_data -> 'sections') = 'array'
                               THEN lr.review_data -> 'sections'
                               ELSE '[]'::jsonb
                           END
                       ) embedded
                       WHERE (
                           jsonb_typeof(embedded -> 'fields') = 'array'
                           AND jsonb_array_length(embedded -> 'fields') > 0
                       ) OR (
                           jsonb_typeof(embedded -> 'tables') = 'array'
                           AND jsonb_array_length(embedded -> 'tables') > 0
                       ) OR NULLIF(BTRIM(COALESCE(
                           embedded ->> 'raw_text', embedded ->> 'rawText', ''
                       )), '') IS NOT NULL
                   )
               ) AS has_review_sections,
               lr.review_data ->> 'aptem_learner_id' AS source_learner_id
        FROM "Learner".reviews lr
        WHERE lr.learner_id = ANY(%s)
          AND NULLIF(BTRIM(lr.aptem_review_id), '') IS NOT NULL
          AND NULLIF(BTRIM(lr.review_type), '') IS NOT NULL
        ORDER BY COALESCE(lr.completed_date, lr.planned_scheduled_date), lr.id
    """
    if window is not None:
        query, ordering = query.rsplit('ORDER BY', 1)
        query += ' AND lr.id=ANY(%s) ORDER BY' + ordering
        query_params.append(sorted(window.sequences))
    if projection_month:
        # Monthly Focus does not render sequence numbers. Keep legacy raw date
        # formats as candidates for the shared parser; indexed ISO rows and
        # explicitly moved bookings can be bounded before serialization.
        query, ordering = query.rsplit('ORDER BY', 1)
        planned = "coalesce(nullif(lr.planned_scheduled_date::text,''),lr.review_data #>> '{source_metadata,Planned / Scheduled Date}','')"
        completed = "coalesce(nullif(lr.completed_date::text,''),lr.review_data #>> '{source_metadata,Completed Date}','')"
        query += f''' AND (
            left({planned},7)=%s
            OR left({completed},7)=%s
            OR ({planned}<>'' AND {planned} !~ '^[0-9]{{4}}-[0-9]{{2}}-')
            OR ({completed}<>'' AND {completed} !~ '^[0-9]{{4}}-[0-9]{{2}}-')
            OR (LOWER(BTRIM(lr.review_type)) = ANY(%s)
                AND (
                    TO_CHAR((lr.review_data #>> '{{live_odata,PlannedDate}}')::timestamptz
                        AT TIME ZONE %s, 'YYYY-MM') = %s
                    OR (LOWER(BTRIM(lr.status)) IN ('scheduled', 'in progress', 'in-progress')
                        AND lr.review_data #>> '{{aptem_modern,current}}' = 'true'
                        AND lr.review_data #>> '{{aptem_modern,verified}}' = 'true'
                        AND lr.review_data #>> '{{aptem_modern,date_semantics}}' = 'source_wall_clock'
                        AND LEFT(lr.review_data #>> '{{aptem_modern,planned_at}}', 7) = %s)
                ))
            OR lr.id=ANY(%s) OR ('imported-review:' || lr.aptem_review_id)=ANY(%s))'''
        query_params.extend([projection_month, projection_month, sorted(monthly_types), settings.TIME_ZONE,
                             projection_month, projection_month,
                             projection_review_ids or [], projection_event_keys or []])
        query += ' ORDER BY' + ordering
    connection = connections[get_learner_db_alias()]
    with connection.cursor() as cursor:
        cursor.execute(query, query_params)
        columns = [column[0] for column in cursor.description]
        rows = [dict(zip(columns, row)) for row in cursor.fetchall()]

    events: list[dict] = []
    contributing_profiles: set[int] = set()
    seen_review_ids: set[str] = set()
    unknown_visibility = 0
    for row in rows:
        try:
            profile_id = int(row.get("learner_id"))
        except (TypeError, ValueError):
            continue
        learner = learners_by_profile.get(profile_id)
        aptem_review_id = clean_text(row.get("aptem_review_id"))
        if learner is None or not aptem_review_id or aptem_review_id in seen_review_ids:
            continue
        effective_aptem_id = aptem_by_profile.get(profile_id)
        source_learner_id = clean_text(row.get("source_learner_id"))
        # New reporting rows carry their Aptem learner id and must agree with
        # the stable effective identity. Older imported review kinds predate
        # that reporting projection; their ownership remains the stable
        # Learner.reviews.learner_id -> profile -> effective Aptem bridge.
        if source_learner_id and source_learner_id != str(effective_aptem_id):
            continue
        visibility = modern_review_state(row)
        if visibility == ABSENT:
            continue
        if visibility == UNKNOWN:
            unknown_visibility += 1
        review = _serialize_review(row, {})
        review_type = clean_text(review.get("type"))
        event_type = "mcr" if review_type.casefold() in monthly_types else "progress-review"
        planned_date = parse_schedule_date(review.get("plannedDate"))
        completed_date = parse_schedule_date(review.get("completedDate"))
        source_status = clean_text(review.get("status"))
        source_scheduled = event_type == "mcr" and source_status in {
            CoachCalendarEvent.STATUS_SCHEDULED, CoachCalendarEvent.STATUS_IN_PROGRESS
        } and completed_date is None and review.get("aptemDateVerified") is True
        target_date = (parse_schedule_date(review.get("targetDate")) if event_type == "mcr" else None)
        target_date = target_date or planned_date or completed_date
        display_date = completed_date or (planned_date if source_scheduled else target_date)
        if display_date is None:
            continue
        seen_review_ids.add(aptem_review_id)
        contributing_profiles.add(profile_id)
        status = source_status
        if completed_date is not None:
            status = CoachCalendarEvent.STATUS_COMPLETED
        if status not in {
            CoachCalendarEvent.STATUS_NOT_SCHEDULED,
            CoachCalendarEvent.STATUS_SCHEDULED,
            CoachCalendarEvent.STATUS_IN_PROGRESS,
            CoachCalendarEvent.STATUS_AWAITING_SIGNATURE,
            CoachCalendarEvent.STATUS_COMPLETED,
            CoachCalendarEvent.STATUS_CANCELLED,
            "confirmed",
            "pending",
        }:
            status = CoachCalendarEvent.STATUS_NOT_SCHEDULED
        has_source_appointment = event_type != "mcr" or source_scheduled or status in {
            CoachCalendarEvent.STATUS_COMPLETED, CoachCalendarEvent.STATUS_AWAITING_SIGNATURE,
            CoachCalendarEvent.STATUS_CANCELLED,
        }
        event_key = f"imported-review:{aptem_review_id}"
        planned_time = clean_text(review.get("plannedTime"))
        raw_planned = target_date if event_type == "mcr" else planned_date
        start_hour = 9
        if planned_time and re.match(r"^\d{2}:\d{2}$", planned_time):
            hour, minute = (int(part) for part in planned_time.split(":"))
            start_hour = hour + (minute / 60)
        events.append({
            **imported_identity(review, profile_id),
            "sourcePlannedDate": target_date.isoformat() if event_type == "mcr" else review.get("plannedDate"),
            "eventKey": event_key,
            "id": event_key,
            "ownerEmail": owner_email,
            "ownerName": owner_name,
            "learnerId": str(profile_id),
            **source_identities[profile_id],
            "learner": clean_text(getattr(learner, "username", None)) or clean_text(row.get("learner_name")) or "Unknown learner",
            "email": clean_text(getattr(learner, "email", None)) or None,
            "programme": clean_text(getattr(learner, "programme", None)) or "--",
            "cohort": clean_text(getattr(learner, "cohort", None)) or "--",
            "group": clean_text(getattr(learner, "group_name", None)) or "--",
            "source": event_type,
            "reviewSource": "aptem",
            "aptemReviewId": aptem_review_id,
            "reviewerName": clean_text(review.get("reviewerName")) or None,
            "reviewCompletedAt": completed_date.isoformat() if completed_date else None,
            "hasReviewForm": _imported_review_has_usable_form(
                review,
                has_normalized_sections=bool(row.get("has_review_sections")),
            ),
            "sequence": 1,
            "title": clean_text(review.get("name")) or review_type or EVENT_TYPE_FALLBACK_TITLES.get(event_type, "Review"),
            "type": "coaching" if event_type == "mcr" else "review",
            "targetDate": target_date.isoformat(),
            "date": display_date.isoformat(),
            "year": display_date.year,
            "month": display_date.month - 1,
            "dayOfMonth": display_date.day,
            "dayOfWeek": display_date.weekday(),
            "startHour": start_hour,
            "endHour": start_hour + 1,
            "durationMinutes": 60,
            "timeLabel": f"{planned_time} - 60 min" if planned_time else "Time TBC",
            "isTimeEstimated": not bool(planned_time),
            "priority": generated_event_priority(status, target_date, display_date),
            "status": status,
            "sourceStatus": review.get("status"),
            "rawPlanned": raw_planned.isoformat() if raw_planned else None,
            "rawStatus": clean_text(row.get("status")),
            "notes": f"Reviewer: {clean_text(review.get('reviewerName'))}" if clean_text(review.get("reviewerName")) else "",
            "scheduledDate": planned_date.isoformat() if planned_date and has_source_appointment else None,
            "scheduledTime": (planned_time or None) if has_source_appointment else None,
            "meetingProvider": "",
            "meetingLink": "",
            "graphWebLink": "",
            "platform": "--",
            "location": "--",
        })
    if unknown_visibility:
        logger.info("aptem_modern_visibility_unknown source=calendar count=%s", unknown_visibility)
    numbered = number_imported_events(events)
    if window is not None:
        for event in numbered:
            event['sequence'] = window.sequences[int(event['reviewId'])]
        contributing_profiles = window.contributors
    return [event for event in numbered
            if (not start_date or event["date"] >= start_date.isoformat())
            and (not end_date or event["date"] <= end_date.isoformat())], contributing_profiles


def fetch_aptem_mcm_profile_ids(aptem_by_profile: dict[int, int]) -> set[int]:
    """Profiles with any verified Aptem MCM, without loading full review history."""
    if not aptem_by_profile:
        return set()
    monthly_types = sorted({clean_text(value).casefold() for value in REVIEW_TYPES["monthly-coaching"]})
    query = """
        SELECT DISTINCT lr.learner_id,
               lr.review_data ->> 'aptem_learner_id' AS source_learner_id
        FROM "Learner".reviews lr
        WHERE lr.learner_id = ANY(%s)
          AND LOWER(BTRIM(lr.review_type)) = ANY(%s)
          AND NULLIF(BTRIM(lr.aptem_review_id), '') IS NOT NULL
    """
    with connections[get_learner_db_alias()].cursor() as cursor:
        cursor.execute(query, [sorted(aptem_by_profile), monthly_types])
        rows = cursor.fetchall()
    matches = set()
    for profile_id, source_learner_id in rows:
        profile_id = int(profile_id)
        effective_aptem_id = aptem_by_profile.get(profile_id)
        source_id = clean_text(source_learner_id)
        if effective_aptem_id and (not source_id or source_id == str(effective_aptem_id)):
            matches.add(profile_id)
    return matches
