"""Timetable event HTTP endpoint: book a coach session with a learner."""
from coach_api.auth import authenticated_coach_email, authenticated_coach_id, coach_access_required
from coach_api.booking_hours import validate_coach_session_start
from coach_api.calendar_booking.application.reservations import (
    LearnerCalendarConflict,
    booking_request_matches_record,
    coach_learner_personal_calendar_conflicts,
    reserve_coach_calendar_booking,
)
from coach_api.calendar_booking.application.reserved_events import (
    cancel_reserved_calendar_event,
    synchronize_reserved_calendar_event,
)
from coach_api.calendar_booking.domain.policy import calendar_idempotency_key
from coach_api.caseload.infrastructure.profiles import (
    fetch_caseload_learner_profiles,
    fetch_owner_name,
)
from coach_api.errors import coach_error
from coach_api.models import CoachAbsenceReport, CoachCalendarEvent
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.domain.values import clean_text, normalize_email
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.application.events import (
    build_booked_calendar_event,
    build_catchup_calendar_event,
)
from coach_api.timetable.domain.events import (
    COACH_BOOKABLE_EVENT_TYPES,
    TIMETABLE_DEFAULT_DURATION_MINUTES,
)
from coach_api.validation import ObjectValidator, ValidationError, validation_error_response
from datetime import date

from coach_api.timetable.api.session_availability import coach_session_availability_error
from django.db import transaction
from django.http import JsonResponse


@coach_access_required
def coach_timetable_book_event(request):
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)

    try:
        payload = parse_json_body(request)
        owner_email = authenticated_coach_email(request)
        owner_id = authenticated_coach_id(request)
        validator = ObjectValidator(payload)
        learner_id = validator.integer("learnerId", required=True, minimum=1)
        # Deliberately narrower than BOOKED_EVENT_TITLES: onboarding reviews
        # are booked by the learner against their case owner, not here.
        session_type = validator.text(
            "sessionType", required=True, lower=True, choices=set(COACH_BOOKABLE_EVENT_TYPES)
        )
        scheduled_date = validator.iso_date("scheduledDate", required=True)
        scheduled_time = validator.clock_time("scheduledTime", required=True)
        duration_minutes = validator.integer(
            "durationMinutes", default=TIMETABLE_DEFAULT_DURATION_MINUTES, minimum=15, maximum=480
        )
        timezone_offset_minutes = validator.integer(
            "timezoneOffsetMinutes", default=0, minimum=-840, maximum=840
        )
        notes = validator.text("notes", max_length=500)
        absence_report_id = validator.integer("absenceReportId", minimum=1) if payload.get("absenceReportId") not in (None, "") else None
        if absence_report_id and session_type != "catch-up":
            validator.error("absenceReportId", "Only catch-up sessions can be linked to a missed lecture.")
        if scheduled_date and scheduled_date < date.today():
            validator.error("scheduledDate", "Choose today or a future date for this session.")
        validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)
    caseload_rows = fetch_caseload_learner_profiles(owner_email)
    learner = next((row for row in caseload_rows if int(getattr(row, "id", 0) or 0) == learner_id), None)
    if not learner:
        return JsonResponse({"detail": "Learner not found in this coach caseload."}, status=404)

    def linked_report(expected_event_key=""):
        if not absence_report_id:
            return None
        report = CoachAbsenceReport.objects.filter(
            pk=absence_report_id,
            owner_coach_id=owner_id,
            learner_profile_id=learner.id,
        ).first()
        if not report:
            raise LearnerCalendarConflict("Missed lecture not found in this coach caseload.")
        if report.status == CoachAbsenceReport.STATUS_DECLINED:
            raise LearnerCalendarConflict("A declined absence report cannot have a catch-up meeting.")
        if report.recovery_method and report.recovery_method != "catch-up":
            raise LearnerCalendarConflict("This missed lecture already has a different recovery plan.")
        if report.catchup_event_key and report.catchup_event_key != expected_event_key:
            raise LearnerCalendarConflict("This missed lecture already has a catch-up meeting.")
        if scheduled_date < report.session_date:
            raise LearnerCalendarConflict("Choose a catch-up on or after the missed lecture date.")
        return report

    try:
        linked_report()
    except LearnerCalendarConflict as exc:
        return JsonResponse({"detail": str(exc)}, status=409)

    owner_name = fetch_owner_name(owner_email, fallback=clean_text(getattr(learner, "coach_name", None)) or "Med Maher")
    learner_name = clean_text(getattr(learner, "username", None)) or "Unknown learner"
    learner_email = clean_text(getattr(learner, "email", None))
    try:
        idempotency_key = calendar_idempotency_key(request)
    except ValueError as exc:
        return validation_error_response(ValidationError({"Idempotency-Key": [str(exc)]}))

    replay = CoachCalendarEvent.objects.filter(
        owner_email=normalize_email(owner_email),
        idempotency_key=idempotency_key,
    ).first()
    if replay:
        if not booking_request_matches_record(
            replay,
            learner_id=learner_id,
            session_type=session_type,
            scheduled_date=scheduled_date,
            scheduled_time=scheduled_time,
            duration_minutes=duration_minutes,
            notes=notes,
        ):
            return JsonResponse(
                {"detail": "Idempotency-Key was already used for a different booking."},
                status=409,
            )
        try:
            replay, warning, _attempted = synchronize_reserved_calendar_event(
                replay.pk, {**build_booked_calendar_event(replay), "_bookingInitiator": "coach"}
            )
        except Exception:
            logger.exception(
                "coach_calendar_booking_replay_failed",
                extra={"event": "coach_calendar_booking_replay_failed", "operation_id": str(replay.operation_id)},
            )
            return coach_error(
                request,
                code="calendar_sync_failed",
                message="The calendar operation could not be completed.",
                status=500,
            )
        if absence_report_id:
            try:
                report = linked_report(replay.event_key)
                if report:
                    from learner_api.session_recovery import record_linked_catchup_for_profile
                    with transaction.atomic():
                        report = CoachAbsenceReport.objects.select_for_update().get(pk=report.pk)
                        if report.catchup_event_key and report.catchup_event_key != replay.event_key:
                            raise LearnerCalendarConflict("This missed lecture already has a catch-up meeting.")
                        if not report.catchup_event_key:
                            report.catchup_event_key = replay.event_key
                            report.recovery_method = "catch-up"
                            report.status = CoachAbsenceReport.STATUS_APPROVED
                            report.save(update_fields=["catchup_event_key", "recovery_method", "status", "updated_at"])
                            record_linked_catchup_for_profile(learner_id, report.attendance_id, replay.event_key)
            except LearnerCalendarConflict as exc:
                return JsonResponse({"detail": str(exc)}, status=409)
        event = build_catchup_calendar_event(replay, owner_name=owner_name, learner=learner)
        return JsonResponse(
            {
                "event": event,
                "warning": warning,
                "operation": {
                    "id": str(replay.operation_id),
                    "syncState": replay.sync_state,
                    "attemptCount": replay.sync_attempt_count,
                    "replayed": True,
                },
            },
            status=200,
        )

    try:
        validate_coach_session_start(session_type, scheduled_date, scheduled_time, duration_minutes)
    except ValueError as exc:
        return validation_error_response(ValidationError({"scheduledTime": [str(exc)]}))

    if coach_learner_personal_calendar_conflicts(
        learner, scheduled_date, scheduled_time, duration_minutes, timezone_offset_minutes
    ):
        return JsonResponse({"detail": "This learner is busy at that time. Choose another time."}, status=409)

    error = coach_session_availability_error(session_type, owner_email, scheduled_date, scheduled_time, duration_minutes)
    if error is not None:
        return error

    try:
        record, created = reserve_coach_calendar_booking(
            owner_email=owner_email,
            owner_name=owner_name,
            learner_id=learner_id,
            learner_name=learner_name,
            learner_email=learner_email,
            session_type=session_type,
            scheduled_date=scheduled_date,
            scheduled_time=scheduled_time,
            duration_minutes=duration_minutes,
            notes=notes,
            idempotency_key=idempotency_key,
        )
        record, warning, attempted = synchronize_reserved_calendar_event(
            record.pk,
            {**build_booked_calendar_event(record), "_bookingInitiator": "coach"},
        )
    except LearnerCalendarConflict as exc:
        return coach_error(
            request,
            code="learner_schedule_conflict",
            message=str(exc),
            status=409,
        )
    except ValueError as exc:
        if "already used" in str(exc):
            return coach_error(
                request,
                code="idempotency_conflict",
                message="Idempotency-Key was already used for a different booking.",
                status=409,
            )
        return validation_error_response(ValidationError({"body": ["The booking could not be validated."]}))
    except Exception:  # noqa: BLE001
        logger.exception(
            "coach_calendar_booking_failed coach_account_id=%s learner_id=%s event_type=%s",
            owner_email,
            learner_id,
            session_type,
        )
        return coach_error(
            request,
            code="calendar_sync_failed",
            message="The calendar operation could not be completed.",
            status=500,
        )

    if absence_report_id:
        try:
            from learner_api.session_recovery import record_linked_catchup_for_profile
            with transaction.atomic():
                # learner_id is the canonical Learner.learners profile pk.
                report = CoachAbsenceReport.objects.select_for_update().filter(
                    pk=absence_report_id,
                    owner_coach_id=owner_id,
                    learner_profile_id=learner.id,
                ).first()
                if not report:
                    raise LearnerCalendarConflict("Missed lecture not found in this coach caseload.")
                if report.status == CoachAbsenceReport.STATUS_DECLINED or report.catchup_event_key:
                    raise LearnerCalendarConflict("This missed lecture is no longer available for a catch-up meeting.")
                if report.recovery_method and report.recovery_method != "catch-up":
                    raise LearnerCalendarConflict("This missed lecture already has a different recovery plan.")
                if scheduled_date < report.session_date:
                    raise LearnerCalendarConflict("Choose a catch-up on or after the missed lecture date.")
                report.catchup_event_key = record.event_key
                report.recovery_method = "catch-up"
                report.status = CoachAbsenceReport.STATUS_APPROVED
                report.save(update_fields=["catchup_event_key", "recovery_method", "status", "updated_at"])
                record_linked_catchup_for_profile(learner_id, report.attendance_id, record.event_key)
        except LearnerCalendarConflict as exc:
            try:
                cancel_reserved_calendar_event(record)
            except Exception:
                logger.exception("coach_catchup_link_rollback_failed event_key=%s", record.event_key)
                return JsonResponse({"detail": f"{exc} The booking was kept; please link or cancel it from the calendar."}, status=409)
            return JsonResponse({"detail": f"{exc} The booking was cancelled."}, status=409)
        except Exception:
            logger.exception("coach_catchup_link_failed event_key=%s report_id=%s", record.event_key, absence_report_id)
            try:
                cancel_reserved_calendar_event(record)
            except Exception:
                logger.exception("coach_catchup_link_rollback_failed event_key=%s", record.event_key)
            return JsonResponse({"detail": "The catch-up could not be linked to the missed lecture. The booking was cancelled."}, status=409)

    event = build_catchup_calendar_event(record, owner_name=owner_name, learner=learner)
    return JsonResponse(
        {
            "event": event,
            "warning": warning,
            "operation": {
                "id": str(record.operation_id),
                "syncState": record.sync_state,
                "attemptCount": record.sync_attempt_count,
                "replayed": not created,
            },
        },
        status=201 if created else 200,
    )
