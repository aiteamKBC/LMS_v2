"""Review events due for a coach's caseload."""

from learner_api.aptem_review_visibility import ABSENT, UNKNOWN, modern_review_state
from django.conf import settings
from coach_api.caseload.infrastructure.aptem_ids import ReviewEnrolmentIdentityUnavailable
from coach_api.caseload.infrastructure.aptem_ids import resolve_effective_aptem_ids
from coach_api.caseload.infrastructure.profiles import fetch_source_schedule_rows
from coach_api.caseload.infrastructure.profiles import resolve_caseload_source_row
from coach_api.models import CoachCalendarEvent
from coach_api.review_categories import review_event_category
from coach_api.reviews.application.imported import _imported_review_has_usable_form
from coach_api.reviews.domain.types import EVENT_TYPE_FALLBACK_TITLES
from coach_api.reviews.domain.types import REVIEW_ANCHOR_INVALID_START
from coach_api.reviews.domain.types import REVIEW_ANCHOR_MISSING_ROW
from coach_api.reviews.domain.types import REVIEW_ANCHOR_MISSING_START
from coach_api.reviews.domain.types import review_event_type_for_type_code
from coach_api.reviews.infrastructure.templates import resolve_curriculum_programme_id
from coach_api.reviews.infrastructure.templates import resolve_curriculum_review_occurrences
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.dates import parse_schedule_date
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import row_value
from coach_api.shared.infrastructure.databases import get_learner_db_alias
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.application.events import build_generated_calendar_event
from coach_api.timetable.application.events import generated_event_priority
from coach_api.timetable.application.events import learner_employer_attendee
from curriculum_api.views import parse_int
from datetime import date
from datetime import datetime
from django.db import DatabaseError
from django.db import connections
from learner_api.models import CommercialUser
from learner_api.models import Employer
from learner_api.models import EnrolmentUser
from learner_api.models import LearnerProfile
from learner_api.review_history import REVIEW_TYPES
from learner_api.review_history import _serialize_review
from types import SimpleNamespace
import curriculum_api.review_management.application.learner_occurrences as review_application_learner_occurrences
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
import re


def resolve_schedule_window(
    learner_id: int,
    commercial_rows: dict[int, CommercialUser],
    enrolment_rows: dict[int, EnrolmentUser],
    learner: LearnerProfile | None = None,
    *,
    prefer_learner_dates: bool = False,
) -> tuple[date | None, date | None]:
    """Resolve bounds, opting native review projections into personal dates.

    Imported reconciliation keeps the general programme window by default.
    Missing personal bounds retain the existing fallback; a supplied invalid
    personal date is parsed as missing, never replaced with a cohort date.
    """
    commercial_row = commercial_rows.get(learner_id)
    if commercial_row:
        start_value = (
            getattr(commercial_row, "start_date", None)
            or getattr(commercial_row, "learner_start_date", None)
        )
        end_value = (
            getattr(commercial_row, "end_date", None)
            or getattr(commercial_row, "learner_end_date", None)
        )
    else:
        enrolment_row = enrolment_rows.get(learner_id)
        start_value = (
            getattr(enrolment_row, "start_date", None)
            or getattr(enrolment_row, "learner_start_date", None)
        ) if enrolment_row else None
        end_value = (
            getattr(enrolment_row, "end_date", None)
            or getattr(enrolment_row, "learner_end_date", None)
            or getattr(enrolment_row, "apprenticeship_end_date", None)
            or getattr(enrolment_row, "practical_period_end_date", None)
        ) if enrolment_row else None

    if prefer_learner_dates:
        source_row = commercial_row or enrolment_rows.get(learner_id)
        start_value = getattr(source_row, "learner_start_date", None) or start_value
        end_value = getattr(source_row, "learner_end_date", None) or end_value

    start_value = start_value or getattr(learner, "start_date", None)
    end_value = end_value or getattr(learner, "end_date", None)
    start_date = parse_date_value(start_value)
    end_date = parse_date_value(end_value)
    if isinstance(start_date, datetime):
        start_date = start_date.date()
    if isinstance(end_date, datetime):
        end_date = end_date.date()
    return start_date, end_date


def resolve_review_anchor_date(
    learner_id: int,
    commercial_rows: dict[int, CommercialUser],
    enrolment_rows: dict[int, EnrolmentUser],
) -> tuple[date | None, str | None]:
    """The anchor Review recurrence counts from -- STRICTLY the learner's own
    enrolment."Created_users"."Learner_start_date", or nothing at all.

    This is a distinct column from "Created_users"."Start_date" (the general
    enrolment/programme start date resolve_schedule_window and other
    scheduling legitimately read) -- the two can and do disagree for real
    learners, and only Learner_start_date is the authoritative business date
    for when Curriculum Review recurrence should count from. Using Start_date
    here was a bug: it produced missing/incorrect anchors for learners whose
    Start_date was blank or predated their actual Learner_start_date.

    Deliberately NOT ``resolve_schedule_window``. That helper ends with

        start_value = start_value or getattr(learner, "start_date", None)

    and "Learner"."learners".start_date is the profile mirror, which
    ``active_users.mirror_learner_placement`` stamps with the COHORT delivery
    window on every placement edit. For a window bound that fallback is
    reasonable -- it only decides how far ahead occurrences are listed. For the
    ANCHOR it is not: it silently turns "we do not know when this learner
    started" into "they started when their cohort did", and every Review date
    downstream inherits that guess with nothing to show it was guessed. A
    learner with no usable Learner_start_date must generate no Reviews,
    loudly -- never Start_date, never the profile mirror, never an Aptem
    column, never a cohort/programme date.

    The source-row preference (commercial first, then enrolment) matches
    ``resolve_schedule_window`` exactly, so no learner whose enrolment row
    carries a usable date sees their anchor move.

    The column is TEXT in Postgres (see EnrolmentUser.learner_start_date), so
    the raw value is always put through ``parse_date_value`` -- never compared
    to a ``date`` directly.

    Returns ``(anchor, None)`` or ``(None, reason)`` where reason is one of the
    REVIEW_ANCHOR_* constants above.
    """
    source_row = commercial_rows.get(learner_id) or enrolment_rows.get(learner_id)
    if source_row is None:
        return None, REVIEW_ANCHOR_MISSING_ROW

    raw_start = getattr(source_row, "learner_start_date", None)
    if not clean_text(raw_start):
        return None, REVIEW_ANCHOR_MISSING_START

    parsed = parse_date_value(raw_start)
    if isinstance(parsed, datetime):
        parsed = parsed.date()
    if parsed is None:
        return None, REVIEW_ANCHOR_INVALID_START
    return parsed, None


def log_review_anchor_skip(
    learner: LearnerProfile | SimpleNamespace,
    reason: str,
    *,
    programme_id: str | None,
    template_cache: dict[str, list[dict]] | None = None,
) -> None:
    """Say which Reviews were NOT generated for this learner, and why.

    One line per Review template the programme would have produced, so the
    message names the actual review_template_id / review_type_code a coach is
    missing rather than only the learner. Identifiers only -- no dates, no
    progress data, nothing beyond what is needed to find and fix the record.
    """
    try:
        templates = review_application_learner_occurrences.programme_review_template_identifiers(
            programme_id, template_cache=template_cache,
        )
    except Exception:  # a diagnostic must never be the thing that breaks a page
        templates = []

    base = (
        "Review generation skipped: no learner-specific start date. "
        "learner_id=%s learner_email=%s learner_name=%s programme_id=%s "
        "review_template_id=%s review_type_code=%s reason=%s"
    )
    learner_id = getattr(learner, "id", None)
    learner_email = clean_text(getattr(learner, "email", ""))
    learner_name = clean_text(getattr(learner, "full_name", "")) or clean_text(getattr(learner, "username", ""))
    if not templates:
        logger.debug(base, learner_id, learner_email, learner_name, programme_id, None, None, reason)
        return
    for template_id, type_code in templates:
        logger.debug(base, learner_id, learner_email, learner_name, programme_id, template_id, type_code, reason)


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


def resolve_coach_review_events(
    owner_email: str,
    owner_name: str,
    learners: list[LearnerProfile],
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    source_schedule_rows: tuple[dict, dict] | None = None,
    imported_window: tuple[date, date] | None = None,
) -> dict:
    """An Aptem identity always owns its imported Review source, even if empty."""
    unavailable_profiles: frozenset[int] = frozenset()
    try:
        aptem_by_profile, identity_conflicts = resolve_effective_aptem_ids(learners, strict=True)
    except ReviewEnrolmentIdentityUnavailable as exc:
        # A missing linked row affects only its learners. Keep them out of both
        # source branches; an unknown identity must never become Native fallback.
        # Real query/connection failures still propagate to the caller.
        unavailable_profiles = exc.profile_ids
        learners = [row for row in learners if int(row.id) not in unavailable_profiles]
        aptem_by_profile, identity_conflicts = resolve_effective_aptem_ids(learners, strict=True)
    aptem_reviews_available = True
    try:
        aptem_events, aptem_contributors = fetch_aptem_review_events(
            learners,
            aptem_by_profile,
            owner_email=owner_email,
            owner_name=owner_name,
            # Window filtering follows local booking enrichment in the timetable.
            start_date=None,
            end_date=None,
            **({'calendar_window': imported_window} if imported_window is not None else {}),
        )
    except DatabaseError as exc:
        # Imported reviews are one source in a mixed timetable. A slow or
        # temporarily unavailable Aptem mirror must not turn Curriculum reviews,
        # catch-ups and the rest of the coach calendar into a 503.
        logger.warning("Could not load Aptem reviews for coach timetable: %s", exc)
        aptem_reviews_available = False
        aptem_events, aptem_contributors = [], set()
    commercial_rows, enrolment_rows = (
        source_schedule_rows if source_schedule_rows is not None else fetch_source_schedule_rows(learners)
    )
    sources_by_learner = {
        str(learner.id): resolve_caseload_source_row(
            learner, commercial_rows=commercial_rows, enrolment_rows=enrolment_rows,
        ) for learner in learners
    }
    native_learners = [
        learner for learner in learners
        if int(learner.id) not in aptem_by_profile and int(learner.id) not in identity_conflicts
    ]
    contact_profiles = {str(row.id) for row in native_learners} | {
        str(event.get('learnerId')) for event in aptem_events if review_event_category(event) == 'progress-review'}
    employer_sources = [
        sources_by_learner[str(learner.id)] or getattr(learner, "_caseload_source", None)
        for learner in learners if str(learner.id) in contact_profiles
    ]
    employer_ids = {parse_int(row_value(source, "employer_id", "Employer_id", "employerId", "EmployerId"), 0)
                    for source in employer_sources}
    employer_ids.discard(0)
    try:
        employers_by_id = {employer.pk: employer for employer in Employer.objects.filter(pk__in=employer_ids).only(
            "id", "first_name", "surname", "email",
        )} if employer_ids else {}
    except DatabaseError:
        # Preserve the contact adapter's best-effort fallback without retrying
        # an unavailable employer table separately for every learner.
        logger.warning('Review employer contacts could not be loaded; using linked source contacts.')
        employers_by_id = {}
    events: list[dict] = list(aptem_events)
    # Imported PRs use the same linked employer as native PR invitations.
    # Resolve once per learner, using the already loaded source identities.
    learners_by_id = {str(learner.id): learner for learner in learners}
    employer_attendees: dict[str, dict[str, str]] = {}
    for index, event in enumerate(events):
        learner_id = str(event.get("learnerId") or "")
        learner = learners_by_id.get(learner_id)
        if learner is None or review_event_category(event) != "progress-review":
            continue
        if learner_id not in employer_attendees:
            source_row = sources_by_learner[learner_id]
            employer_attendees[learner_id] = learner_employer_attendee(
                learner, source_row, employers_by_id=employers_by_id,
            )
        attendee = employer_attendees[learner_id]
        if attendee:
            events[index] = {**event, "employerName": attendee["name"], "employerEmail": attendee["email"]}
    issues: list[dict[str, str]] = [
        {"learnerId": str(profile_id), "code": "aptem_identity_conflict"}
        for profile_id in sorted(identity_conflicts)
    ]
    issues.extend(
        {"learnerId": str(profile_id), "code": "review_identity_unavailable"}
        for profile_id in sorted(unavailable_profiles)
    )
    if not aptem_reviews_available:
        issues.extend(
            {"learnerId": str(profile_id), "code": "aptem_reviews_unavailable"}
            for profile_id in sorted(aptem_by_profile)
        )
    if aptem_reviews_available:
        issues.extend({"learnerId": str(profile_id), "code": "aptem_source_missing"}
                      for profile_id in sorted(set(aptem_by_profile) - aptem_contributors))
    counts = {
        "progressReviewRows": sum(1 for event in aptem_events if review_event_category(event) == "progress-review"),
        "mcrRows": sum(1 for event in aptem_events if event["source"] == "mcr"),
        "reviewRows": sum(1 for event in aptem_events if review_event_category(event) == "review"),
        "learnersWithDates": len(aptem_contributors),
        "reviewAnchorSkipped": 0,
        "reviewAnchorSkipReasons": {},
        "aptemReviewRows": len(aptem_events),
        "curriculumReviewRows": 0,
        "aptemLearners": len(aptem_by_profile),
        "curriculumLearners": len(native_learners),
        "curriculumMcmFallbackLearners": 0,
    }
    review_template_cache = review_application_learner_occurrences.ReviewTemplateCache()
    programme_cache = {}

    for learner in native_learners:
        programme_key = getattr(learner, "programme_id", None) or getattr(learner, "programme", None)
        if programme_key not in programme_cache:
            programme_cache[programme_key] = resolve_curriculum_programme_id(programme_key)
        programme_id = programme_cache[programme_key]
        template_identifiers = review_application_learner_occurrences.programme_review_template_identifiers(
            programme_id, template_cache=review_template_cache,
        )
        if not programme_id:
            issues.append({"learnerId": str(learner.id), "code": "missing_curriculum_programme"})
        elif not template_identifiers:
            issues.append({"learnerId": str(learner.id), "code": "no_enabled_review_templates"})

        review_anchor, anchor_reason = resolve_review_anchor_date(learner.id, commercial_rows, enrolment_rows)
        if review_anchor is None:
            log_review_anchor_skip(learner, anchor_reason, programme_id=programme_id, template_cache=review_template_cache)
            counts["reviewAnchorSkipped"] += 1
            counts["reviewAnchorSkipReasons"][anchor_reason] = counts["reviewAnchorSkipReasons"].get(anchor_reason, 0) + 1
            if template_identifiers:
                issue_code = {
                    REVIEW_ANCHOR_MISSING_ROW: "missing_learner_enrolment",
                    REVIEW_ANCHOR_MISSING_START: "missing_learner_start_date",
                    REVIEW_ANCHOR_INVALID_START: "invalid_learner_start_date",
                }.get(anchor_reason, "review_schedule_unavailable")
                issues.append({"learnerId": str(learner.id), "code": issue_code})
            continue

        learner_start_date, learner_end_date = resolve_schedule_window(
            learner.id, commercial_rows, enrolment_rows, learner, prefer_learner_dates=True,
        )
        if not learner_start_date or not learner_end_date or learner_end_date <= learner_start_date:
            issues.append({"learnerId": str(learner.id), "code": "review_schedule_unavailable"})
            continue

        source_row = sources_by_learner[str(learner.id)]
        employer_attendee = learner_employer_attendee(learner, source_row, employers_by_id=employers_by_id)
        counts["learnersWithDates"] += 1
        learner_status = clean_text(getattr(learner, "programme_status", None) or getattr(learner, "status", None))
        window_start = max(start_date or learner_start_date, learner_start_date)
        window_end = min(end_date or learner_end_date, learner_end_date)
        if window_end < window_start:
            continue
        for occurrence in resolve_curriculum_review_occurrences(
            programme_id=programme_id,
            learner_id=learner.id,
            learner_status=learner_status,
            learner_start_date=review_anchor,
            window_start=window_start,
            window_end=window_end,
            template_cache=review_template_cache,
            learner_scope={
                "cohort_id": getattr(learner, "cohort_id", None),
                "cohort": getattr(learner, "cohort", None),
                "group_id": getattr(learner, "group_id", None),
                "group": getattr(learner, "group_name", None),
            },
        ):
            event_type = review_event_type_for_type_code(occurrence.get("reviewTypeCode"))
            event = build_generated_calendar_event(
                learner=learner,
                owner_email=owner_email,
                owner_name=owner_name,
                event_type=event_type,
                sequence=occurrence["occurrenceNumber"] or 1,
                target_date=occurrence["targetDate"],
                source_row=source_row,
                employer_attendee=employer_attendee if event_type == "progress-review" else None,
                review_template_id=occurrence["reviewTemplateId"],
                review_title=occurrence["reviewName"],
                review_type=occurrence,
                occurrence_source=occurrence.get("occurrenceSource", review_domain_instance_rules.OCCURRENCE_SOURCE_GENERATED),
                manual_addition_id=occurrence.get("additionId"),
            )
            event["reviewSource"] = "curriculum"
            events.append(event)
            counts["curriculumReviewRows"] += 1
            if event_type == "mcr":
                counts["mcrRows"] += 1
            elif event_type == "progress-review":
                counts["progressReviewRows"] += 1
            else:
                counts["reviewRows"] += 1

    return {
        "events": events,
        "reviewGenerationIssues": issues,
        "sourceCounts": counts,
        "aptemProfileIds": set(aptem_by_profile),
    }
