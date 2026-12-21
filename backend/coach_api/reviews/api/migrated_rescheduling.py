"""Explicit rescheduling of an existing imported booking; never creates a meeting."""
from datetime import date

from django.conf import settings
from django.db import transaction
from django.http import JsonResponse

from coach_api import imported_meeting_ownership as meeting_ownership
from coach_api.models import CoachCalendarEvent
from coach_api.reviews.infrastructure.migrated_templates import snapshot_assignment_valid
from coach_api.shared.api.auth import authenticated_coach_email
from coach_api.shared.api.errors import coach_error
from coach_api.shared.api.validation import ObjectValidator, ValidationError, validation_error_response
from coach_api.shared.infrastructure.log import logger
from coach_api.reviews.application.reschedule_eligibility import can_reschedule


def reschedule(request, instance_id):
    from coach_api.caseload.infrastructure import profiles as caseload_profiles
    from coach_api.timetable.application import generated as generated_timetable
    from coach_api.reviews.domain import migrated_reviews
    from coach_api.shared.api import requests as request_parsing
    from coach_api.calendar_booking.application import reservations
    from coach_api.calendar_booking.application import reserved_events
    from coach_api.reviews.application import definitions as review_definitions
    from coach_api.review_sources import booking_for_overlay, ReviewIdentityConflict
    from coach_api.review_reconciliation import read_source, ReconciliationConflict
    from coach_api.reconciliation_links import require_schedulable

    def conflict(message):
        return coach_error(request, code="BOOKING_CONFLICT", message=message, status=409)

    owner = authenticated_coach_email(request).strip().casefold()
    definition = review_definitions._imported_review_definition(owner, instance_id)
    if not definition:
        return coach_error(request, code="UNAUTHORIZED", message="Imported review not found for this coach.", status=404)
    from learner_api.aptem_review_visibility import ABSENT
    if (definition.get("historicalReview") or {}).get("modernVisibility") == ABSENT:
        return conflict("This review is no longer in Aptem's current reviews.")
    try:
        payload = request_parsing.parse_json_body(request)
        validator = ObjectValidator(payload)
        scheduled_date = validator.iso_date("scheduledDate", required=True)
        scheduled_time = validator.clock_time("scheduledTime", required=True)
        duration = validator.integer("durationMinutes", required=True, minimum=15, maximum=480)
        offset = validator.integer("timezoneOffsetMinutes", default=0, minimum=-840, maximum=840)
        if scheduled_date and scheduled_date < date.today():
            validator.error("scheduledDate", "Choose today or a future date.")
        if not isinstance(payload.get("expectedBooking"), dict):
            validator.error("expectedBooking", "Reload the existing booking before rescheduling.")
        from coach_api.booking_hours import validate_review_time_precision
        try:
            validate_review_time_precision(payload.get("scheduledTime"))
        except ValueError as exc:
            validator.error("scheduledTime", str(exc))
        validator.check()
        expected = ObjectValidator(payload["expectedBooking"])
        previous_slot = (
            expected.iso_date("scheduledDate", required=True),
            expected.clock_time("scheduledTime", required=True),
            expected.integer("durationMinutes", required=True, minimum=15, maximum=480),
        )
        expected.check()
    except ValidationError as exc:
        return validation_error_response(exc)

    try:
        # Personal calendars may involve network I/O. Check outside DB locks,
        # excluding this appointment, then revalidate identity/slot under locks.
        preview_overlay = reservations._owned_migrated_overlay(owner, definition)
        preview_record = booking_for_overlay(preview_overlay) if preview_overlay else None
        from coach_api.outlook_review_links import guest_booking, ORGANIZER_NOTICE
        if guest_booking(preview_record):
            return conflict(ORGANIZER_NOTICE)
        family = migrated_reviews.review_family((definition.get('historicalReview') or {}).get('type'))
        if not can_reschedule(preview_overlay, preview_record, family=family,
                              source_status=definition.get('sourceStatus')) or definition.get("readOnly"):
            return conflict("This booking cannot be rescheduled. Check its status and learner attendance.")
        learner = next((row for row in caseload_profiles.fetch_caseload_dashboard_profiles(owner)
                        if int(getattr(row, "id", 0) or 0) == preview_overlay.learner_id), None)
        if learner is None:
            return conflict("The learner is no longer assigned to this coach.")
        desired_slot = (scheduled_date, scheduled_time, duration)
        current_slot = (preview_record.scheduled_date, preview_record.scheduled_time,
                        preview_record.duration_minutes)
        same_persisted_slot = current_slot == desired_slot
        if not same_persisted_slot:
            from coach_api.booking_hours import validate_review_interval
            try:
                validate_review_interval(scheduled_date, scheduled_time, duration)
            except ValueError as exc:
                return conflict(str(exc))
            if reservations.coach_learner_personal_calendar_conflicts(
                    learner, scheduled_date, scheduled_time, duration, offset,
                    exclude_record=preview_record, business_time_zone="Europe/London"):
                return conflict("This learner is busy at that time.")
            from coach_api.booking_availability import ensure_coach_review_slot_available
            ensure_coach_review_slot_available(owner, scheduled_date, scheduled_time, duration,
                                               record=preview_record)
        with transaction.atomic():
            reservations.lock_learner_calendar(definition["instance"]["learnerId"])
            # Ownership, source lifecycle and local state may have changed since GET.
            definition = review_definitions._imported_review_definition(owner, instance_id)
            if not definition or not definition.get("migratedForm") or definition.get("readOnly"):
                return conflict("This imported review is no longer editable.")
            if (definition.get("historicalReview") or {}).get("modernVisibility") == ABSENT:
                return conflict("This review is no longer in Aptem's current reviews.")
            overlay = reservations._owned_migrated_overlay(owner, definition, lock=True, lock_calendar=True)
            if not overlay:
                return conflict("The imported review association changed. Reload it.")
            record = booking_for_overlay(overlay, lock=True)
            family = migrated_reviews.review_family((definition.get("historicalReview") or {}).get("type"))
            if (not can_reschedule(overlay, record, family=family,
                                   source_status=definition.get('sourceStatus'))
                    or record.owner_email.casefold() != owner
                    or record.learner_id != overlay.learner_id
                    or record.event_type != migrated_reviews.booking_event_type(family)
                    or definition.get("booking", {}).get("conflict")
                    or not snapshot_assignment_valid(overlay, family, definition.get("migratedProgrammeKey"))):
                return conflict("This booking cannot be rescheduled. Reload to check its status and learner attendance.")
            source = read_source(overlay.source_review_id)
            if (source.get("learner_id") != overlay.learner_id
                    or f"imported-review:{source.get('aptem_review_id')}" != overlay.event_key
                    or migrated_reviews.review_family(source.get("review_type")) != family
                    or source.get("completed_date") or not migrated_reviews.bookable_source_status(source.get("status"))):
                return conflict("The Aptem review is historical or its source association changed.")
            require_schedulable(record, allow_started=True)
            desired_slot = (scheduled_date, scheduled_time, duration)
            current_slot = (record.scheduled_date, record.scheduled_time, record.duration_minutes)
            if current_slot != desired_slot and current_slot != previous_slot:
                return conflict("This booking was changed by another request. Reload before rescheduling.")
            if current_slot == desired_slot and record.sync_state == CoachCalendarEvent.SYNC_SYNCED:
                if getattr(settings, 'APTEM_MEETING_OWNERSHIP_ENABLED', False):
                    meeting_ownership.require_activation_ready()
                    meeting_ownership.require_synced_owner(record, {'reviewId': source['id']})
                return JsonResponse(definition)
            base_event, _ = generated_timetable.find_generated_timetable_event(owner, overlay.event_key)
            if (not base_event or base_event.get("reviewSource") != "aptem"
                    or int(base_event.get("learnerId") or 0) != overlay.learner_id
                    or base_event.get("source") != record.event_type):
                return conflict("The imported calendar event could not be verified.")
            record.scheduled_date, record.scheduled_time, record.duration_minutes = desired_slot
            # Reuse normal availability/weekly rules and the existing reservation.
            # No overlay, source, answers, lifecycle or meeting identity is written.
            record = reservations.persist_calendar_sync_reservation(record, review_event=base_event,
                coach_reschedule=True, expected_booking=previous_slot, overlay=overlay)
    except (reservations.LearnerCalendarConflict, ReviewIdentityConflict, reservations.CalendarSyncInProgress,
            ReconciliationConflict, meeting_ownership.MeetingOwnershipError) as exc:
        return conflict(str(exc))
    except Exception as exc:
        from coach_api.booking_availability import CoachAvailabilityUnavailable
        if isinstance(exc, CoachAvailabilityUnavailable):
            return coach_error(request, code="AVAILABILITY_UNAVAILABLE", message=str(exc), status=503)
        raise

    try:
        record, warning, _ = reserved_events.synchronize_reserved_calendar_event(record.pk, base_event)
    except Exception:
        logger.exception("migrated_review_reschedule_sync_failed")
        return coach_error(request, code="GRAPH_UPDATE_FAILED", message="Teams could not confirm the new time. Retry with the same details.", status=502)
    if warning or record.sync_state != CoachCalendarEvent.SYNC_SYNCED:
        return coach_error(request, code="GRAPH_UPDATE_FAILED", message="Teams could not confirm the new time. Retry with the same details.", status=502)
    return JsonResponse(review_definitions._imported_review_definition(owner, instance_id))
