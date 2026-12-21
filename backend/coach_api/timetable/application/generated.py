"""Assemble a coach's whole timetable and find events in it."""

from coach_api.withdrawn_visibility import is_withdrawn_programme_status, visible_coach_events, visible_coach_profiles
from learner_api.models import LearnerProfile
from coach_api.caseload.infrastructure.profiles import build_learner_profile_map
from coach_api.caseload.infrastructure.profiles import fetch_caseload_timetable_profiles
from coach_api.caseload.infrastructure.profiles import fetch_owner_active_learner_profiles
from coach_api.caseload.infrastructure.profiles import fetch_owner_name
from coach_api.directory.infrastructure.staff import coach_staff_display_name
from coach_api.models import CoachCalendarEvent
from coach_api.review_categories import review_event_category
from coach_api.reviews.infrastructure.templates import review_titles_by_template
from coach_api.reviews.infrastructure.templates import review_type_fields_by_template
from coach_api.shared.domain.dates import parse_schedule_date
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.application.events import assign_timetable_slots
from coach_api.timetable.application.events import build_catchup_calendar_event
from coach_api.timetable.application.events import build_catchup_scheduler_events
from coach_api.timetable.application.events import build_catchup_template_event
from coach_api.timetable.application.events import build_timetable_event_key
from coach_api.timetable.application.events import build_timetable_summary
from coach_api.timetable.application.events import overlay_calendar_record
from coach_api.timetable.application.live_sessions import collect_live_session_events
from coach_api.timetable.application.review_events import resolve_coach_review_events
from coach_api.timetable.domain.events import CATCH_UP_EVENT_TYPE
from coach_api.timetable.domain.events import LMS_INTRODUCTION_EVENT_TYPE
from coach_api.timetable.domain.events import build_catchup_template_event_key
from coach_api.timetable.infrastructure.calendar_records import fetch_calendar_event_records
from coach_api.timetable.infrastructure.calendar_records import fetch_standalone_event_records
from curriculum_api.catalogue.infrastructure.cache_runtime import curriculum_read_scope
from config.performance import stage as performance_stage
from datetime import date
import curriculum_api.review_management.domain.occurrence_identity as review_domain_occurrence_identity


@curriculum_read_scope(targeted_child_reads=True)
def collect_generated_timetable(
    owner_email: str,
    start_date: date | None = None,
    end_date: date | None = None,
    *,
    include_live_sessions: bool = True,
    include_scheduler_queues: bool = True,
    include_unlinked_bookings: bool = False,
    learner_id: int | None = None,
    include_progress_review_signoff: bool = False,
) -> dict:
    from curriculum_api.delivery_calendar import CalendarUnavailable

    if learner_id is None:
        active_rows = fetch_owner_active_learner_profiles(owner_email)
        all_review_rows = fetch_caseload_timetable_profiles(owner_email)
    else:
        # A canonical occurrence lookup still uses the complete timetable
        # resolver (eligibility, legacy keys, persisted status), for its owner
        # and learner only. It does not need the coach's other learners/plans.
        all_review_rows = fetch_caseload_timetable_profiles(owner_email, learner_id=learner_id)
        active_rows = [row for row in all_review_rows if clean_text(row.lifecycle_status).casefold() == 'active']
    withdrawn_learner_ids = {
        str(row.id) for row in all_review_rows
        if is_withdrawn_programme_status(row.programme_status)
    }
    review_rows = visible_coach_profiles(all_review_rows)
    learner_profile_map = build_learner_profile_map(review_rows)
    staff_owner_name = coach_staff_display_name(owner_email)
    owner_name = staff_owner_name or next(
        (clean_text(row.coach_name) for row in active_rows if clean_text(row.coach_name)),
        "Med Maher",
    )
    live_session_events = []
    if include_live_sessions:
        try:
            live_session_events = collect_live_session_events(
                owner_email,
                owner_name,
                start_date=start_date,
                # When the caller asks for an explicit date window, that window
                # is the intended bound -- the extra "drop anything before
                # today" guard (collect_live_session_events' default) would
                # silently hide in-window sessions already delivered earlier in
                # the requested range (e.g. the all-coaches week grid on a
                # Wednesday losing Monday's live session). The windowless
                # timetable keeps its forward-looking default.
                end_date=end_date,
                include_past=bool(start_date or end_date),
            )
        except CalendarUnavailable:
            raise
        except Exception as exc:
            logger.warning("Could not collect live session events for %s: %s", owner_email, exc)

    source_schedule_rows = None
    if all(hasattr(row, "_caseload_source") for row in review_rows):
        commercial_rows, enrolment_rows = {}, {}
        for row in review_rows:
            source = row._caseload_source
            if source is not None:
                target = commercial_rows if clean_text(getattr(source, "learner_type", None)).casefold() == "commercial" else enrolment_rows
                target[row.id] = source
        source_schedule_rows = commercial_rows, enrolment_rows
    resolved_reviews = resolve_coach_review_events(
        owner_email,
        owner_name,
        review_rows,
        start_date=start_date,
        end_date=end_date,
        source_schedule_rows=source_schedule_rows,
    )
    generated_events: list[dict] = resolved_reviews["events"]
    resolved_counts = resolved_reviews["sourceCounts"]
    source_counts = {
        **resolved_counts,
        "catchUpRows": 0,
        "liveSessionRows": len(live_session_events),
        "caseloadLearners": len(review_rows),
    }
    review_generation_issues = resolved_reviews["reviewGenerationIssues"]

    # Saved appointments survive changes to programme templates and event keys.
    # Reconcile legacy keys with generated items so a booked event appears once.
    generated_keys = {event["eventKey"] for event in generated_events}
    aptem_profile_ids = resolved_reviews["aptemProfileIds"]
    from coach_api.review_sources import load_imported_links, standalone_review_records
    aptem_events = [event for event in generated_events if event.get("reviewSource") == "aptem"]
    aptem_record_map, aptem_overlay_map = load_imported_links(aptem_events)
    generated_keys.update(record.event_key for record in aptem_record_map.values() if record)
    all_saved_records = (fetch_standalone_event_records(owner_email) if learner_id is None
                         else fetch_standalone_event_records(owner_email, learner_id=learner_id))
    # An older booking can still belong to this coach after the learner was
    # reassigned. Check those profiles too before projecting any saved row.
    uncached_learner_ids = {record.learner_id for record in all_saved_records} - {
        row.id for row in all_review_rows
    }
    if uncached_learner_ids:
        withdrawn_learner_ids.update(
            str(profile_id) for profile_id, status in LearnerProfile.objects.filter(
                pk__in=uncached_learner_ids,
            ).values_list("id", "programme_status")
            if is_withdrawn_programme_status(status)
        )
    saved_records = [record for record in all_saved_records
                     if str(record.learner_id) not in withdrawn_learner_ids]
    persisted_standalone_records = standalone_review_records(
        saved_records, review_rows, aptem_profile_ids, linked_keys=generated_keys)
    curriculum_events = [event for event in generated_events if event.get("reviewSource") == "curriculum"]
    legacy_keys = [
        build_timetable_event_key(
            int(event["learnerId"]),
            event["source"],
            event["sequence"],
            parse_schedule_date(event["targetDate"]),
        )
        for event in curriculum_events
    ]
    legacy_records = fetch_calendar_event_records(owner_email, legacy_keys) if legacy_keys else {}
    stored_records = {record.event_key: record for record in persisted_standalone_records}
    stored_records.update(legacy_records)
    record_map = review_domain_occurrence_identity.reconcile_review_event_keys(
        curriculum_events,
        list(stored_records.values()),
    )
    persisted_standalone_records = [
        record
        for record in persisted_standalone_records
        if record.event_key not in record_map
        and not (
            getattr(record, "review_template_id", "")
            and record.status == CoachCalendarEvent.STATUS_NOT_SCHEDULED
        )
    ]
    # One resolution pass for the whole list -- a booked Review keeps its
    # template's Review Type, and this is the only place these rows are shaped.
    standalone_review_type_fields = review_type_fields_by_template(
        getattr(record, "review_template_id", "") for record in persisted_standalone_records
    )
    persisted_standalone_events = [
        build_catchup_calendar_event(
            record,
            owner_name=owner_name,
            learner=learner_profile_map.get(record.learner_profile_id),
            review_type_fields=standalone_review_type_fields,
        )
        for record in persisted_standalone_records
    ]
    scheduler_catchups: list[dict] = []
    if include_scheduler_queues:
        persisted_catchup_records = [
            record
            for record in persisted_standalone_records
            if clean_text(record.event_type).lower() == CATCH_UP_EVENT_TYPE
        ]
        scheduler_catchups = build_catchup_scheduler_events(
            owner_email,
            owner_name,
            active_rows,
            learner_profile_map,
            persisted_catchup_records,
        )
    source_counts["catchUpRows"] = sum(1 for event in persisted_standalone_events if event["source"] == CATCH_UP_EVENT_TYPE)

    curriculum_keys = [event["eventKey"] for event in curriculum_events]
    if curriculum_keys:
        record_map.update(fetch_calendar_event_records(owner_email, curriculum_keys))
    events = [overlay_calendar_record(event, record_map.get(event["eventKey"])) for event in curriculum_events]
    events.extend(overlay_calendar_record(event, aptem_record_map.get(event["eventKey"]),
                                         aptem_overlay_map.get(event["eventKey"])) for event in aptem_events)
    events.extend(persisted_standalone_events)
    events.extend(live_session_events)

    if include_unlinked_bookings:
        from coach_api.calendar_booking_only import unlinked_review_bookings, booking_only_projection
        unlinked_bookings = unlinked_review_bookings(
            saved_records, review_rows, aptem_profile_ids, events=events, linked_keys=generated_keys)
        template_ids = {record.review_template_id for record, _profile in unlinked_bookings}
        booking_review_types = review_type_fields_by_template(template_ids)
        booking_review_titles = review_titles_by_template(template_ids)
        for record, profile in unlinked_bookings:
            events.append(booking_only_projection(build_catchup_calendar_event(
                record, owner_name=owner_name, learner=profile,
                review_type_fields=booking_review_types, review_titles=booking_review_titles), record))

    events = visible_coach_events(events, withdrawn_learner_ids)
    scheduler_catchups = visible_coach_events(scheduler_catchups, withdrawn_learner_ids)
    source_counts["liveSessionRows"] = len(visible_coach_events(live_session_events, withdrawn_learner_ids))

    if start_date or end_date:
        filtered_events = []
        for event in events:
            event_date = parse_schedule_date(event["date"])
            if not event_date:
                continue
            if start_date and event_date < start_date:
                continue
            if end_date and event_date > end_date:
                continue
            filtered_events.append(event)
        events = filtered_events

    if include_progress_review_signoff:
        from coach_api.progress_review_completion import annotate_signoff
        annotate_signoff(events, aptem_overlay_map, owner_email)

    source_needs_scheduling = {
        "mcr": sum(1 for event in events if event["source"] == "mcr" and event["status"] == CoachCalendarEvent.STATUS_NOT_SCHEDULED),
        "progress-review": sum(1 for event in events if review_event_category(event) == "progress-review" and event["status"] == CoachCalendarEvent.STATUS_NOT_SCHEDULED),
        CATCH_UP_EVENT_TYPE: sum(
            1
            for event in events
            if event["source"] == CATCH_UP_EVENT_TYPE and event["status"] == CoachCalendarEvent.STATUS_NOT_SCHEDULED
        ),
        "student-support": sum(
            1
            for event in events
            if event["source"] == "student-support" and event["status"] == CoachCalendarEvent.STATUS_NOT_SCHEDULED
        ),
        LMS_INTRODUCTION_EVENT_TYPE: sum(
            1
            for event in events
            if event["source"] == LMS_INTRODUCTION_EVENT_TYPE and event["status"] == CoachCalendarEvent.STATUS_NOT_SCHEDULED
        ),
    }
    needs_scheduling = sum(source_needs_scheduling.values())
    events = assign_timetable_slots(events)
    events = sorted(events, key=lambda event: (event["date"], event["startHour"], event["learner"]))
    summary = build_timetable_summary(events, needs_scheduling, source_counts, source_needs_scheduling)
    summary["timeAvailability"] = "MCR and progress review dates use Aptem for Aptem-linked learners and the Curriculum review schedule for native learners; catch-up and support sessions can be created by the coach for any learner in their caseload."
    return {
        "owner_name": owner_name,
        "events": events,
        "summary": summary,
        "reviewGenerationIssues": review_generation_issues,
        "schedulerQueues": {
            "catchUp": scheduler_catchups,
        },
    }


@performance_stage('booking_resolve')
def find_generated_timetable_event(owner_email: str, event_key: str) -> tuple[dict | None, str]:
    parts = event_key.split(':')
    if len(parts) >= 4 and parts[0] == 'review' and parts[1].isdigit():
        payload = collect_generated_timetable(owner_email, learner_id=int(parts[1]),
            include_live_sessions=False, include_scheduler_queues=False)
    else:
        payload = collect_generated_timetable(owner_email)
    event = next((item for item in payload["events"] if event_key in {item.get("eventKey"), item.get("calendarEventKey")}), None)
    return event, payload["owner_name"]


def find_catchup_calendar_record(owner_email: str, event_key: str) -> tuple[CoachCalendarEvent | None, str]:
    record = CoachCalendarEvent.objects.filter(
        owner_email__iexact=owner_email,
        event_key=event_key,
        event_type__in=[CATCH_UP_EVENT_TYPE, "student-support", LMS_INTRODUCTION_EVENT_TYPE],
    ).first()
    owner_name = fetch_owner_name(owner_email, fallback=clean_text(record.owner_name) or "Med Maher") if record else fetch_owner_name(owner_email)
    return record, owner_name


def find_catchup_template_event(owner_email: str, event_key: str) -> tuple[dict | None, str]:
    active_rows = fetch_owner_active_learner_profiles(owner_email)
    owner_name = next(
        (clean_text(row.coach_name) for row in active_rows if clean_text(row.coach_name)),
        "Med Maher",
    )

    for learner in active_rows:
        learner_id = int(getattr(learner, "id", 0) or 0)
        if learner_id <= 0:
            continue
        if build_catchup_template_event_key(owner_email, learner_id) == event_key:
            return build_catchup_template_event(
                learner,
                owner_email=owner_email,
                owner_name=owner_name,
            ), owner_name

    return None, owner_name
