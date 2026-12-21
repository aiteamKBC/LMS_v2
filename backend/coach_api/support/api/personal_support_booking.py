"""Aptem Personal Support Plan bookings, independent of form templates.

The calendar owns the appointment; source reviews and form answers are never
written here. Keep the existing imported event key and Graph update/retry path.
"""
from datetime import date
from uuid import uuid4

from django.db import IntegrityError, transaction
from django.http import JsonResponse

from coach_api.models import CoachCalendarEvent, ImportedReviewInstance
from coach_api.review_sources import booking_for_imported_review, ReviewIdentityConflict
from learner_api.aptem_review_visibility import ABSENT
from coach_api.shared.api.auth import authenticated_coach_email
from coach_api.shared.api.errors import coach_error
from coach_api.shared.api.validation import ObjectValidator, ValidationError, validation_error_response
from coach_api.shared.infrastructure.log import logger
from coach_api.support.domain.personal_support_plan import is_personal_support_plan  # noqa: F401  (also re-exported)
from coach_api.support.application import support_booking
from coach_api.support.application.support_booking import _released_placeholder


def booking_state(owner, learner, review, overlay=None, *, preview_only=False, lock=False):
    # This module's booking_for_imported_review: the calendar row this booking owns.
    return support_booking.booking_state(owner, learner, review, overlay, preview_only=preview_only,
                                         lock=lock, find=booking_for_imported_review)


def can_refresh_meeting(owner, record):
    """Authorize the existing PSP meeting panel through its imported source.

    PSP appointments do not require an initialized form and have no MCM/PR
    Check Session adapter. A calendar key alone cannot grant this exception.
    """
    from coach_api.reviews.domain import migrated_reviews
    from coach_api.reviews.application import definitions as review_definitions

    if (record.owner_email.casefold() != owner.casefold()
            or record.event_type != "progress-review"
            or record.review_instance_id or record.review_template_id
            or not record.graph_event_id or record.sync_state != CoachCalendarEvent.SYNC_SYNCED):
        return False
    definition = review_definitions._imported_review_definition(owner, record.event_key)
    if not definition or definition.get("previewOnly"):
        return False
    instance = definition.get("instance") or {}
    source = definition.get("historicalReview") or {}
    booking = definition.get("booking") or {}
    return bool(
        (definition.get("template") or {}).get("reviewTypeCode") == "aptem_psp"
        and is_personal_support_plan(source.get("type"))
        and source.get("status") in migrated_reviews.EDITABLE_STATUSES
        and not migrated_reviews.source_is_completed(source)
        and (definition.get("localStatus") or instance.get("status")) in migrated_reviews.EDITABLE_STATUSES
        and not instance.get("completedAt")
        and instance.get("id") == record.event_key
        and instance.get("learnerId") == record.learner_id
        and booking.get("eventKey") == record.event_key
        and not booking.get("conflict")
        and booking.get("syncState") == CoachCalendarEvent.SYNC_SYNCED
        and booking.get("meetingLink")
        and booking["meetingLink"] == (record.meeting_link or record.graph_web_link)
    )


def book(request, instance_id, definition):
    from coach_api.timetable.infrastructure import calendar_records
    from coach_api.caseload.infrastructure import profiles as caseload_profiles
    from coach_api.timetable.application import generated as generated_timetable
    from coach_api.shared.api import requests as request_parsing
    from coach_api.calendar_booking.application import reservations
    from coach_api.calendar_booking.application import reserved_events
    from coach_api.reviews.application import definitions as review_definitions
    from coach_api.shared.domain import dates as shared_dates
    from coach_api.shared.domain import values as shared_values

    def fail(message, code="BOOKING_CONFLICT", status=409):
        return coach_error(request, code=code, message=message, status=status)

    owner = authenticated_coach_email(request).strip().casefold()
    learner_id = definition["instance"]["learnerId"]
    learner = next((item for item in caseload_profiles.fetch_caseload_dashboard_profiles(owner)
                    if item.id == learner_id), None)
    if learner is None:
        return fail("The learner is no longer assigned to this coach.", status=404)
    rescheduling = request.method == "PATCH"
    permission = "canReschedule" if rescheduling else "canBook"
    booking = definition.get("booking") or {}
    if not booking.get(permission) and not (not rescheduling and booking.get("canReschedule") and booking.get("booked")):
        return fail("Reload this Personal Support Plan to check its current booking.")
    try:
        payload = request_parsing.parse_json_body(request)
        validator = ObjectValidator(payload)
        scheduled_date = validator.iso_date("scheduledDate", required=True)
        scheduled_time = validator.clock_time("scheduledTime", required=True)
        duration = validator.integer("durationMinutes", required=True, minimum=15, maximum=480)
        offset = validator.integer("timezoneOffsetMinutes", default=0, minimum=-840, maximum=840)
        if scheduled_date and scheduled_date < date.today():
            validator.error("scheduledDate", "Choose today or a future date.")
        if rescheduling and not isinstance(payload.get("expectedBooking"), dict):
            validator.error("expectedBooking", "Reload the existing booking before rescheduling.")
        from coach_api.booking_hours import validate_review_time_precision
        try:
            validate_review_time_precision(payload.get("scheduledTime"))
        except ValueError as exc:
            validator.error("scheduledTime", str(exc))
        validator.check()
        previous = None
        if rescheduling:
            expected = ObjectValidator(payload["expectedBooking"])
            previous = (expected.iso_date("scheduledDate", required=True),
                        expected.clock_time("scheduledTime", required=True),
                        expected.integer("durationMinutes", required=True, minimum=15, maximum=480))
            expected.check()
    except ValidationError as exc:
        return validation_error_response(exc)

    desired = (scheduled_date, scheduled_time, duration)
    review = definition["historicalReview"]
    try:
        record = booking_for_imported_review(learner, review)
        same_persisted_slot = bool(record and record.status == CoachCalendarEvent.STATUS_SCHEDULED
                                   and (record.scheduled_date, record.scheduled_time, record.duration_minutes) == desired)
        if not same_persisted_slot:
            from coach_api.booking_hours import validate_review_interval
            try:
                validate_review_interval(scheduled_date, scheduled_time, duration)
            except ValueError as exc:
                return fail(str(exc), code="INVALID_REVIEW_TIME", status=400)
        if not same_persisted_slot and reservations.coach_learner_personal_calendar_conflicts(
            learner, scheduled_date, scheduled_time, duration, offset,
            exclude_record=record, business_time_zone="Europe/London",
        ):
            return fail("This learner is busy at that time.")
        if not same_persisted_slot:
            from coach_api.booking_availability import ensure_coach_review_slot_available
            ensure_coach_review_slot_available(owner, scheduled_date, scheduled_time, duration, record=record)
        with transaction.atomic():
            reservations.lock_learner_calendar(learner_id)
            # Calendar then overlay: the same lock order as other Review writers.
            record = booking_for_imported_review(learner, review, lock=True)
            overlay = ImportedReviewInstance.objects.select_for_update().filter(
                learner_profile_id=learner_id, event_key=instance_id,
            ).first()
            current = review_definitions._imported_review_definition(owner, instance_id)
            if (not current or current["instance"]["learnerId"] != learner_id
                    or current["historicalReview"]["id"] != review["id"]
                    or current["historicalReview"].get("modernVisibility") == ABSENT
                    or not is_personal_support_plan(current["historicalReview"].get("type"))):
                return fail("The imported review association changed. Reload it.")
            record, state = booking_state(owner, learner, current["historicalReview"], overlay, lock=True)
            slot = (record.scheduled_date, record.scheduled_time, record.duration_minutes) if record else None
            # A successful same-slot retry is safe even when POST is no longer
            # offered: it must return the existing meeting, never create another.
            if not state[permission]:
                if not rescheduling and state["canReschedule"] and state["booked"] and slot == desired:
                    return JsonResponse(current)
                return fail("This Personal Support Plan meeting cannot be booked or rescheduled in its current state.")
            pending_previous = getattr(record, "pending_previous_date", None) if record else None
            if rescheduling and pending_previous and slot != desired:
                return fail("The previous meeting change is still awaiting Microsoft confirmation. Retry that time first.")
            if record and ((rescheduling and slot != previous and slot != desired)
                           or (not rescheduling and slot != desired and not _released_placeholder(record))):
                return fail("This booking was changed by another request. Reload before scheduling.")
            if record and slot == desired and state["booked"]:
                if pending_previous:
                    record.pending_previous_date = None
                    record.pending_previous_time = None
                    record.pending_previous_duration_minutes = None
                    record.save(update_fields=["pending_previous_date", "pending_previous_time",
                                               "pending_previous_duration_minutes", "updated_at"])
                return JsonResponse(current)
            base_event, owner_name = generated_timetable.find_generated_timetable_event(owner, instance_id)
            if (not base_event or base_event.get("reviewSource") != "aptem"
                    or int(base_event.get("learnerId") or 0) != learner_id
                    or base_event.get("source") != "progress-review"
                    or not is_personal_support_plan(base_event.get("importedReviewType"))):
                return fail("The imported calendar event could not be verified.")
            if not record:
                target_date = shared_dates.parse_schedule_date(current["instance"]["targetDate"])
                if not target_date:
                    return fail("This review has no valid target date.")
                record = CoachCalendarEvent.objects.create(
                    event_key=instance_id, idempotency_key=instance_id,
                    owner_email=owner, owner_name=owner_name,
                    learner_profile_id=learner_id, learner_name=shared_values.clean_text(base_event.get("learner")),
                    learner_email=shared_values.clean_text(base_event.get("email")), event_type="progress-review",
                    sequence=int(base_event.get("sequence") or 1), target_date=target_date,
                    scheduled_date=scheduled_date, scheduled_time=scheduled_time,
                    duration_minutes=duration, status=CoachCalendarEvent.STATUS_SCHEDULED,
                )
            elif not rescheduling and _released_placeholder(record):
                # A verified external cancellation retires the prior Graph
                # transaction. The replacement must have a fresh POST identity.
                record.operation_id = uuid4()
                record.status = CoachCalendarEvent.STATUS_SCHEDULED
                record.graph_event_id = ""
                record.graph_immutable_event_id = ""
                record.graph_organizer_email = ""
                record.graph_web_link = ""
                record.meeting_link = ""
                record.meeting_provider = ""
                record.save(update_fields=["operation_id", "status", "graph_event_id",
                    "graph_immutable_event_id", "graph_organizer_email", "graph_web_link",
                    "meeting_link", "meeting_provider", "updated_at"])
            if rescheduling and record and slot != desired:
                record.pending_previous_date = record.scheduled_date
                record.pending_previous_time = record.scheduled_time
                record.pending_previous_duration_minutes = record.duration_minutes
            record.scheduled_date, record.scheduled_time, record.duration_minutes = desired
            record = reservations.persist_calendar_sync_reservation(record, review_event=base_event)
    except IntegrityError:
        return fail("A concurrent booking won. Reload this review.")
    except (reservations.LearnerCalendarConflict, ReviewIdentityConflict, reservations.CalendarSyncInProgress) as exc:
        return fail(str(exc))
    except Exception as exc:
        from coach_api.booking_availability import CoachAvailabilityUnavailable
        if isinstance(exc, CoachAvailabilityUnavailable):
            return fail(str(exc), code="AVAILABILITY_UNAVAILABLE", status=503)
        raise

    try:
        record, warning, _attempted = reserved_events.synchronize_reserved_calendar_event(record.pk, base_event)
    except Exception:
        logger.exception("personal_support_plan_graph_sync_failed")
        return fail("Teams could not confirm the booking. Reload and retry with the same details.",
                    code="GRAPH_UPDATE_FAILED" if rescheduling else "GRAPH_CREATE_FAILED", status=502)
    if warning or record.sync_state != CoachCalendarEvent.SYNC_SYNCED or not record.graph_event_id or not calendar_records.calendar_record_has_launch_url(record):
        return fail("Teams could not confirm the booking. Reload and retry with the same details.",
                    code="GRAPH_UPDATE_FAILED" if rescheduling else "GRAPH_CREATE_FAILED", status=502)
    if rescheduling:
        # The former LMS slot stays occupied on every failed or uncertain Graph
        # outcome. Release it only after the durable sync is confirmed.
        released = CoachCalendarEvent.objects.filter(
            pk=record.pk, owner_email__iexact=owner, learner_profile_id=learner_id,
            scheduled_date=scheduled_date, scheduled_time=scheduled_time,
            duration_minutes=duration, sync_state=CoachCalendarEvent.SYNC_SYNCED,
            graph_event_id=record.graph_event_id,
        ).update(pending_previous_date=None, pending_previous_time=None,
                 pending_previous_duration_minutes=None)
        if not released:
            return fail("The meeting moved in Microsoft, but LMS could not confirm the released time. Reload before booking again.")
    return JsonResponse(review_definitions._imported_review_definition(owner, instance_id))
