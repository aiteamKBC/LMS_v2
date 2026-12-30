"""Timetable event HTTP endpoint: schedule a timetable event or catch-up onto the coach's calendar."""
from coach_api.auth import authenticated_coach_email, coach_access_required
from coach_api.booking_hours import validate_coach_session_start
from coach_api.calendar_booking.application.reservations import (
    CalendarSyncInProgress,
    LearnerCalendarConflict,
    coach_learner_personal_calendar_conflicts,
    persist_calendar_sync_reservation,
)
from coach_api.calendar_booking.application.reserved_events import (
    synchronize_reserved_calendar_event,
)
from coach_api.caseload.infrastructure.profiles import (
    build_learner_profile_map,
    fetch_owner_active_learner_profiles,
)
from coach_api.errors import coach_error
from coach_api.meetings.domain.sync_status import (
    TEAMS_SYNC_LINK_MISSING_MESSAGE,
    public_graph_sync_warning,
)
from coach_api.models import CoachCalendarEvent
from coach_api.review_sources import ReviewCreationBlocked, native_review_creation_policy
from coach_api.reviews.application.instances import (
    ReviewTemplateUnavailableError,
    require_review_template_for_first_linkage,
)
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.values import clean_email, clean_text
from coach_api.timetable.application.events import (
    build_booked_calendar_event,
    build_catchup_calendar_event,
    overlay_calendar_record,
)
from coach_api.timetable.application.generated import (
    find_catchup_calendar_record,
    find_catchup_template_event,
    find_generated_timetable_event,
)
from coach_api.timetable.domain.events import (
    CATCH_UP_EVENT_TYPE,
    TIMETABLE_DEFAULT_DURATION_MINUTES,
)
from coach_api.timetable.infrastructure.calendar_records import (
    calendar_record_has_launch_url,
    save_calendar_sync_warning,
)
from coach_api.validation import ObjectValidator, ValidationError, validation_error_response
from datetime import date, datetime

import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
from coach_api.timetable.api.session_availability import coach_session_availability_error
from curriculum_api.catalogue.domain.values import parse_int
from django.db import DatabaseError
from django.http import JsonResponse


@coach_access_required
def coach_timetable_schedule_event(request):
    if request.method not in ("POST", "PATCH"):
        return JsonResponse({"detail": "Method not allowed."}, status=405)

    try:
        payload = parse_json_body(request)
        owner_email = authenticated_coach_email(request)
        validator = ObjectValidator(payload)
        event_key = validator.text("eventKey", required=True, max_length=255)
        scheduled_date = validator.iso_date("scheduledDate", required=True)
        scheduled_time = validator.clock_time("scheduledTime", required=True)
        duration_minutes = validator.integer(
            "durationMinutes", default=TIMETABLE_DEFAULT_DURATION_MINUTES, minimum=15, maximum=480
        )
        timezone_offset_minutes = validator.integer(
            "timezoneOffsetMinutes", default=0, minimum=-840, maximum=840
        )
        validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)

    if event_key.startswith("imported-review:"):
        from coach_api.reconciliation_links import records_for_key
        mapped_records = records_for_key(event_key)
        if len(mapped_records) != 1 or clean_email(mapped_records[0].owner_email) != clean_email(owner_email):
            return coach_error(request, code="BOOKING_CONFLICT", message="Open the migrated review and use Book Meeting to schedule it.", status=409)
        event_key = mapped_records[0].event_key

    catchup_record, owner_name = find_catchup_calendar_record(owner_email, event_key)
    if catchup_record:
        try:
            validate_coach_session_start(catchup_record.event_type, scheduled_date, scheduled_time, duration_minutes,
                                         existing=catchup_record)
        except ValueError as exc:
            return validation_error_response(ValidationError({"scheduledTime": [str(exc)]}))
        learner_rows = fetch_owner_active_learner_profiles(owner_email)
        learner_map = build_learner_profile_map(learner_rows)
        learner = learner_map.get(catchup_record.learner_id)
        if learner and coach_learner_personal_calendar_conflicts(
            learner, scheduled_date, scheduled_time, duration_minutes, timezone_offset_minutes,
            exclude_record=catchup_record,
        ):
            return JsonResponse({"detail": "This learner is busy at that time. Choose another time."}, status=409)
        error = coach_session_availability_error(catchup_record.event_type, owner_email, scheduled_date,
                                                scheduled_time, duration_minutes, catchup_record)
        if error is not None:
            return error
        catchup_record.owner_name = owner_name or catchup_record.owner_name
        catchup_record.scheduled_date = scheduled_date
        catchup_record.scheduled_time = scheduled_time
        catchup_record.duration_minutes = duration_minutes
        catchup_record.target_date = catchup_record.target_date or scheduled_date
        catchup_record.status = CoachCalendarEvent.STATUS_SCHEDULED

        try:
            catchup_record = persist_calendar_sync_reservation(catchup_record)
        except LearnerCalendarConflict as exc:
            return JsonResponse({"detail": str(exc)}, status=409)
        except CalendarSyncInProgress:
            return coach_error(
                request,
                code="calendar_sync_in_progress",
                message="Calendar event synchronization is already in progress.",
                status=409,
            )
        base_event = build_catchup_calendar_event(
            catchup_record,
            owner_name=owner_name,
            learner=learner_map.get(catchup_record.learner_id),
        )
        if catchup_record.event_type == "student-support":
            base_event["_bookingInitiator"] = "coach"
        catchup_record, warning, _attempted = synchronize_reserved_calendar_event(
            catchup_record.pk, base_event
        )
        if not calendar_record_has_launch_url(catchup_record):
            warning = warning or TEAMS_SYNC_LINK_MISSING_MESSAGE
            catchup_record = save_calendar_sync_warning(catchup_record, reason=warning)
        else:
            catchup_record.last_graph_sync_error = public_graph_sync_warning(warning)
            catchup_record.save()

        updated_event = build_catchup_calendar_event(
            catchup_record,
            owner_name=owner_name,
            learner=learner_map.get(catchup_record.learner_id),
        )
        return JsonResponse({"event": updated_event, "warning": warning})

    catchup_template_event, owner_name = find_catchup_template_event(owner_email, event_key)
    if catchup_template_event:
        try:
            validate_coach_session_start("catch-up", scheduled_date, scheduled_time, duration_minutes)
        except ValueError as exc:
            return validation_error_response(ValidationError({"scheduledTime": [str(exc)]}))
        learner_rows = fetch_owner_active_learner_profiles(owner_email)
        learner_map = build_learner_profile_map(learner_rows)
        learner_id = int(catchup_template_event["learnerId"])
        learner = learner_map.get(learner_id)
        if learner and coach_learner_personal_calendar_conflicts(
            learner, scheduled_date, scheduled_time, duration_minutes, timezone_offset_minutes
        ):
            return JsonResponse({"detail": "This learner is busy at that time. Choose another time."}, status=409)
        error = coach_session_availability_error("catch-up", owner_email, scheduled_date, scheduled_time, duration_minutes)
        if error is not None:
            return error
        target_date = scheduled_date

        record, _ = CoachCalendarEvent.objects.get_or_create(
            event_key=event_key,
            defaults={
                "owner_email": owner_email,
                "owner_name": owner_name,
                "learner_profile_id": learner_id,
                "learner_name": clean_text(catchup_template_event.get("learner")),
                "learner_email": clean_text(catchup_template_event.get("email")),
                "event_type": CATCH_UP_EVENT_TYPE,
                "sequence": int(catchup_template_event.get("sequence") or 1),
                "target_date": target_date,
            },
        )
        record.learner_id = learner_id
        record.event_type = CATCH_UP_EVENT_TYPE
        record.sequence = int(catchup_template_event.get("sequence") or 1)
        record.target_date = target_date
        record.scheduled_date = scheduled_date
        record.scheduled_time = scheduled_time
        record.duration_minutes = duration_minutes
        record.status = CoachCalendarEvent.STATUS_SCHEDULED

        try:
            record = persist_calendar_sync_reservation(record)
        except LearnerCalendarConflict as exc:
            return JsonResponse({"detail": str(exc)}, status=409)
        except CalendarSyncInProgress:
            return coach_error(
                request,
                code="calendar_sync_in_progress",
                message="Calendar event synchronization is already in progress.",
                status=409,
            )
        base_event = build_catchup_calendar_event(
            record,
            owner_name=owner_name,
            learner=learner_map.get(record.learner_id),
        )
        record, warning, _attempted = synchronize_reserved_calendar_event(record.pk, base_event)
        if not calendar_record_has_launch_url(record):
            warning = warning or TEAMS_SYNC_LINK_MISSING_MESSAGE
            record = save_calendar_sync_warning(record, reason=warning)
        else:
            record.last_graph_sync_error = public_graph_sync_warning(warning)
            record.save()

        updated_event = build_catchup_calendar_event(
            record,
            owner_name=owner_name,
            learner=learner_map.get(record.learner_id),
        )
        return JsonResponse({"event": updated_event, "warning": warning})

    # A saved Native appointment remains manageable by its owner after Aptem
    # data arrives, even though it is absent from the primary Review list.
    existing_native = CoachCalendarEvent.objects.filter(
        event_key=event_key, owner_email__iexact=owner_email,
        event_type__in={"mcr", "progress-review", "review"},
        scheduled_date__isnull=False, scheduled_time__isnull=False,
    ).exclude(review_instance_id="").exclude(review_instance_id__isnull=True).first()
    try:
        base_event, owner_name = find_generated_timetable_event(owner_email, event_key)
    except DatabaseError:
        if not existing_native:
            raise
        base_event = None
    if not base_event and existing_native:
        from coach_api.reconciliation_links import for_calendar
        if for_calendar(existing_native):
            return JsonResponse({"detail": "The reconciled imported Review is unavailable. Reload before rescheduling."}, status=409)
        base_event = build_booked_calendar_event(existing_native)
        owner_name = existing_native.owner_name
    if not base_event:
        return JsonResponse({"detail": "Calendar event not found for this coach."}, status=404)
    session_type = clean_text(base_event.get("source")).lower()
    if session_type in {"catch-up", "student-support"}:
        current_session = CoachCalendarEvent.objects.filter(
            event_key=event_key, owner_email__iexact=owner_email,
            learner_profile_id=int(base_event["learnerId"]), event_type=session_type,
        ).first()
        try:
            validate_coach_session_start(session_type, scheduled_date, scheduled_time, duration_minutes,
                                         existing=current_session)
        except ValueError as exc:
            return validation_error_response(ValidationError({"scheduledTime": [str(exc)]}))
        error = coach_session_availability_error(session_type, owner_email, scheduled_date, scheduled_time,
                                                duration_minutes, current_session)
        if error is not None:
            return error
    if (
        base_event.get("reviewSource") == "aptem"
        and base_event.get("status") == CoachCalendarEvent.STATUS_COMPLETED
    ):
        return JsonResponse({"detail": "This historical imported review is read-only."}, status=409)

    target_date = parse_date_value(base_event.get("targetDate"))
    if isinstance(target_date, datetime):
        target_date = target_date.date()
    if not isinstance(target_date, date):
        return JsonResponse({"detail": "Target date is missing for this event."}, status=400)

    review_booking = (base_event.get("reviewSource") == "aptem"
                      or clean_text(base_event.get("source")).lower() in {"mcr", "progress-review", "review"})
    if review_booking:
        if payload.get("durationMinutes") in (None, ""):
            return JsonResponse({"detail": "durationMinutes is required for Review bookings."}, status=400)
        try:
            from coach_api.booking_hours import validate_review_time_precision
            validate_review_time_precision(payload.get("scheduledTime"))
        except ValueError as exc:
            return coach_error(request, code="INVALID_REVIEW_TIME", message=str(exc), status=400)

    learner_rows = fetch_owner_active_learner_profiles(owner_email)
    learner_map = build_learner_profile_map(learner_rows)
    base_learner = learner_map.get(int(base_event["learnerId"]))
    current_review_booking = None
    review_slot_is_replay = False
    if review_booking:
        current_review_booking = CoachCalendarEvent.objects.filter(
            event_key=event_key, owner_email__iexact=owner_email,
            learner_profile_id=int(base_event["learnerId"]),
        ).first()
        review_slot_is_replay = bool(current_review_booking
                                     and current_review_booking.status in {CoachCalendarEvent.STATUS_SCHEDULED, CoachCalendarEvent.STATUS_IN_PROGRESS}
                                     and (current_review_booking.scheduled_date,
                                          current_review_booking.scheduled_time,
                                          current_review_booking.duration_minutes)
                                     == (scheduled_date, scheduled_time, duration_minutes))
        if not review_slot_is_replay:
            try:
                from coach_api.booking_hours import validate_review_interval
                validate_review_interval(scheduled_date, scheduled_time, duration_minutes)
            except ValueError as exc:
                return coach_error(request, code="INVALID_REVIEW_TIME", message=str(exc), status=400)
    if base_event.get("reviewSource") != "aptem" and base_event.get("source") in {"mcr", "progress-review", "review"}:
        existing = CoachCalendarEvent.objects.filter(
            event_key=event_key, owner_email__iexact=owner_email,
            learner_profile_id=int(base_event["learnerId"]),
        ).first()
        if not (existing and existing.review_instance_id and existing.scheduled_date and existing.scheduled_time):
            policy = native_review_creation_policy(base_learner)
            if not policy["canAddReview"]:
                return JsonResponse(policy, status=409)

    if base_learner and not review_slot_is_replay and coach_learner_personal_calendar_conflicts(
        base_learner, scheduled_date, scheduled_time, duration_minutes,
        timezone_offset_minutes, exclude_record=current_review_booking,
        **({"business_time_zone": "Europe/London"} if review_booking else {}),
    ):
        return JsonResponse({"detail": "This learner is busy at that time. Choose another time."}, status=409)
    if review_booking and not review_slot_is_replay:
        try:
            from coach_api.booking_availability import ensure_coach_review_slot_available
            ensure_coach_review_slot_available(owner_email, scheduled_date, scheduled_time,
                                               duration_minutes, record=current_review_booking)
        except LearnerCalendarConflict as exc:
            return JsonResponse({"detail": str(exc)}, status=409)
        except Exception as exc:
            from coach_api.booking_availability import CoachAvailabilityUnavailable
            if isinstance(exc, CoachAvailabilityUnavailable):
                return coach_error(request, code="AVAILABILITY_UNAVAILABLE", message=str(exc), status=503)
            raise

    record, _ = CoachCalendarEvent.objects.get_or_create(
        event_key=event_key,
        defaults={
            "owner_email": owner_email,
            "owner_name": owner_name,
            "learner_profile_id": int(base_event["learnerId"]),
            "learner_name": clean_text(base_event.get("learner")),
            "learner_email": clean_text(base_event.get("email")),
            "event_type": clean_text(base_event.get("source")),
            "sequence": int(base_event.get("sequence") or 1),
            "target_date": target_date,
        },
    )
    if record.status in {
        CoachCalendarEvent.STATUS_AWAITING_SIGNATURE,
        CoachCalendarEvent.STATUS_COMPLETED,
    }:
        return JsonResponse(
            {"detail": "A submitted or completed review cannot be scheduled again."},
            status=409,
        )
    review_template_id = clean_text(base_event.get("reviewTemplateId"))
    # A review-driven event must not become scheduled unless canonical
    # linkage is guaranteed. Rescheduling an already-linked row (record
    # already carries review_instance_id) never re-resolves the template --
    # that instance stays valid even if its template is later archived.
    first_time_linkage = bool(review_template_id) and not record.review_instance_id
    if first_time_linkage:
        try:
            require_review_template_for_first_linkage(review_template_id)
        except (ReviewTemplateUnavailableError, ReviewCreationBlocked) as exc:
            return JsonResponse(getattr(exc, "policy", {"detail": str(exc)}), status=409)

    expected_booking = None
    if record.status == CoachCalendarEvent.STATUS_IN_PROGRESS:
        expected = payload.get('expectedBooking')
        if not isinstance(expected, dict) or base_learner is None:
            return JsonResponse({'detail': 'Reload the existing booking before rescheduling.'}, status=409)
        try:
            expected_validator = ObjectValidator(expected)
            expected_booking = (
                expected_validator.iso_date('scheduledDate', required=True),
                expected_validator.clock_time('scheduledTime', required=True),
                expected_validator.integer('durationMinutes', required=True, minimum=15, maximum=480),
            )
            expected_validator.check()
        except ValidationError as exc:
            return validation_error_response(exc)
        if record.owner_email.casefold() != owner_email.casefold() or record.learner_id != int(base_event['learnerId']):
            return JsonResponse({'detail': 'The booking association changed. Reload the Review.'}, status=409)

    record.learner_id = int(base_event["learnerId"])
    record.event_type = clean_text(base_event.get("source"))
    record.sequence = int(base_event.get("sequence") or 1)
    record.target_date = target_date
    record.scheduled_date = scheduled_date
    record.scheduled_time = scheduled_time
    record.duration_minutes = duration_minutes
    record.status = CoachCalendarEvent.STATUS_SCHEDULED

    if review_template_id:
        record.review_template_id = review_template_id
        record.occurrence_number = (
            None if base_event.get("occurrenceSource") == review_domain_instance_rules.OCCURRENCE_SOURCE_MANUAL
            else parse_int(base_event.get("occurrenceNumber"), record.sequence)
        )

    try:
        record = persist_calendar_sync_reservation(record, review_event=base_event,
            **({"coach_reschedule": True, "expected_booking": expected_booking}
               if expected_booking is not None else {}))
    except (ReviewTemplateUnavailableError, ReviewCreationBlocked) as exc:
        return JsonResponse(getattr(exc, "policy", {"detail": str(exc)}), status=409)
    except LearnerCalendarConflict as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except CalendarSyncInProgress:
        return coach_error(
            request,
            code="calendar_sync_in_progress",
            message="Calendar event synchronization is already in progress.",
            status=409,
        )

    record, warning, _attempted = synchronize_reserved_calendar_event(record.pk, base_event)
    if not calendar_record_has_launch_url(record):
        warning = warning or TEAMS_SYNC_LINK_MISSING_MESSAGE
        record = save_calendar_sync_warning(record, reason=warning)
    else:
        record.last_graph_sync_error = public_graph_sync_warning(warning)
        record.save()

    updated_event = overlay_calendar_record(base_event, record)
    return JsonResponse({"event": updated_event, "warning": warning})
