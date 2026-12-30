"""Review instance HTTP endpoint: book a review's meeting."""
from coach_api import imported_booking_state
from coach_api.auth import authenticated_coach_email, coach_access_required
from coach_api.calendar_booking.application.reservations import (
    LearnerCalendarConflict,
    _owned_migrated_overlay,
    coach_learner_personal_calendar_conflicts,
    ensure_coach_booking_available,
    ensure_learner_calendar_available,
    lock_learner_calendar,
)
from coach_api.calendar_booking.application.reserved_events import (
    synchronize_reserved_calendar_event,
)
from coach_api.calendar_booking.infrastructure.curriculum_calendar import (
    england_non_delivery_reason,
)
from coach_api.caseload.infrastructure.profiles import fetch_caseload_dashboard_profiles
from coach_api.errors import coach_error
from coach_api.migrated_reviews import bookable_source_status
from coach_api.migrated_reviews import EDITABLE_STATUSES as MIGRATED_EDITABLE_STATUSES
from coach_api.migrated_reviews import booking_event_type as migrated_booking_event_type
from coach_api.migrated_reviews import review_family as migrated_review_family
from coach_api.migrated_reviews import source_is_completed as migrated_source_is_completed
from coach_api.migrated_templates import snapshot_assignment_valid
from coach_api.models import CoachCalendarEvent, ImportedReviewInstance
from coach_api.reviews.application.definitions import _imported_review_definition
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.domain.dates import parse_schedule_date
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.application.generated import find_generated_timetable_event
from coach_api.timetable.infrastructure.calendar_records import calendar_record_has_launch_url
from coach_api.validation import ObjectValidator, ValidationError, validation_error_response
from datetime import date
from uuid import uuid4

from django.db import IntegrityError, transaction
from django.http import JsonResponse
from learner_api.aptem_review_visibility import ABSENT


@coach_access_required
def coach_review_instance_book(request, instance_id):
    """Book one imported review by its Aptem identity, never by a native occurrence."""
    if request.method not in {"POST", "PATCH"}:
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    if not instance_id.startswith("imported-review:"):
        return coach_error(request, code="BOOKING_CONFLICT", message="Only imported reviews can use this booking action.", status=409)
    owner_email = authenticated_coach_email(request).strip().casefold()
    definition = _imported_review_definition(owner_email, instance_id)
    if not definition:
        return coach_error(request, code="UNAUTHORIZED", message="Imported review not found for this coach.", status=404)
    if (definition.get("historicalReview") or {}).get("modernVisibility") == ABSENT:
        return coach_error(request, code="BOOKING_CONFLICT", message="This review is no longer in Aptem's current reviews.", status=409)
    from coach_api.personal_support_booking import is_personal_support_plan, book
    if is_personal_support_plan((definition.get("historicalReview") or {}).get("type")):
        return book(request, instance_id, definition)
    if request.method == "PATCH":
        from coach_api.migrated_rescheduling import reschedule
        return reschedule(request, instance_id)
    if (not bookable_source_status(definition.get("sourceStatus"))
            or migrated_source_is_completed(definition.get("historicalReview") or {})):
        return coach_error(request, code="BOOKING_CONFLICT", message="Historical or unsupported Aptem reviews cannot be booked.", status=409)
    if not definition.get("migratedForm") or definition.get("readOnly"):
        return coach_error(request, code="NO_APPROVED_TEMPLATE", message="An approved migrated form is required before booking.", status=409)
    overlay = _owned_migrated_overlay(owner_email, definition)
    family = migrated_review_family((definition.get("historicalReview") or {}).get("type"))
    # A Global snapshot has no programme assignment. Programme snapshots still
    # require their exact key through snapshot_assignment_valid below.
    if (not overlay or not family or not bookable_source_status(definition.get("sourceStatus"))
        or not snapshot_assignment_valid(overlay, family, definition.get("migratedProgrammeKey"))):
        return coach_error(request, code="NO_APPROVED_TEMPLATE", message="An approved migrated form is required before booking.", status=409)
    if overlay.status not in MIGRATED_EDITABLE_STATUSES:
        return coach_error(request, code="BOOKING_CONFLICT", message="Only an active migrated review can be booked.", status=409)
    if definition.get("booking", {}).get("conflict"):
        return coach_error(request, code="BOOKING_CONFLICT", message="This imported review has an inconsistent calendar link.", status=409)
    try:
        payload = parse_json_body(request)
        validator = ObjectValidator(payload)
        scheduled_date = validator.iso_date("scheduledDate", required=True)
        scheduled_time = validator.clock_time("scheduledTime", required=True)
        duration_minutes = validator.integer("durationMinutes", required=True, minimum=15, maximum=480)
        timezone_offset_minutes = validator.integer("timezoneOffsetMinutes", default=0, minimum=-840, maximum=840)
        if scheduled_date and scheduled_date < date.today():
            validator.error("scheduledDate", "Choose today or a future date.")
        validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)
    source_review = definition.get("historicalReview") or {}
    occurrence_key = f"imported-review:{source_review['aptemReviewId']}" if source_review.get("aptemReviewId") else instance_id
    base_event, owner_name = find_generated_timetable_event(owner_email, occurrence_key)
    learner_id = definition["instance"]["learnerId"]
    event_type = migrated_booking_event_type(family)
    if not event_type or not base_event or base_event.get("reviewSource") != "aptem" or int(base_event.get("learnerId") or 0) != learner_id or base_event.get("source") != event_type:
        return coach_error(request, code="BOOKING_CONFLICT", message="The imported calendar event could not be verified.", status=409)
    learner = next((row for row in fetch_caseload_dashboard_profiles(owner_email) if int(getattr(row, "id", 0) or 0) == learner_id), None)
    if learner is None:
        return coach_error(request, code="MISSING_LEARNER", message="The learner could not be resolved.", status=409)
    from coach_api.booking_hours import validate_review_interval
    current_booking = definition.get("booking") or {}
    same_persisted_slot = bool(
        current_booking.get("booked")
        and (current_booking.get("scheduledDate"), current_booking.get("scheduledTime"),
             current_booking.get("durationMinutes")) == (scheduled_date.isoformat(), scheduled_time.strftime("%H:%M"), duration_minutes)
    )
    if not same_persisted_slot:
        try:
            validate_review_interval(scheduled_date, scheduled_time, duration_minutes)
        except ValueError as exc:
            return coach_error(request, code="INVALID_REVIEW_TIME", message=str(exc), status=400)
    if not same_persisted_slot and coach_learner_personal_calendar_conflicts(
        learner, scheduled_date, scheduled_time, duration_minutes, timezone_offset_minutes,
        exclude_record=(definition.get("booking", {}).get("eventKey") and CoachCalendarEvent.objects.filter(
            event_key=definition["booking"]["eventKey"], owner_email__iexact=owner_email,
            learner_profile_id=learner_id, event_type=event_type,
        ).first()),
        business_time_zone="Europe/London",
    ):
        return coach_error(request, code="BOOKING_CONFLICT", message="This learner is busy at that time.", status=409)
    target_date = parse_schedule_date(definition["instance"]["targetDate"])
    if not target_date:
        return coach_error(request, code="BOOKING_CONFLICT", message="This review has no valid target date.", status=409)
    from coach_api.review_sources import booking_for_imported_review, ReviewIdentityConflict
    try:
        record_preview = booking_for_imported_review(learner, source_review)
        placeholder_preview = (imported_booking_state.unreserved_placeholder(record_preview)
                               or bool(record_preview and record_preview.status == CoachCalendarEvent.STATUS_NOT_SCHEDULED
                                       and record_preview.sync_state == CoachCalendarEvent.SYNC_CANCELLED
                                       and not record_preview.scheduled_date))
        if not same_persisted_slot:
            from coach_api.booking_availability import ensure_coach_review_slot_available
            ensure_coach_review_slot_available(owner_email, scheduled_date, scheduled_time,
                                               duration_minutes, record=record_preview if placeholder_preview else None)
        with transaction.atomic():
            lock_learner_calendar(learner_id)
            # Re-resolve the durable source link after taking the learner lock;
            # the definition's earlier booking preview may now be stale.
            record = booking_for_imported_review(learner, source_review, lock=True)
            if record and (record.owner_email.casefold() != owner_email
                           or record.event_type != event_type):
                return coach_error(request, code="BOOKING_CONFLICT", message="This imported review has an inconsistent calendar link.", status=409)
            # An abandoned attempt can leave a row that never reserved a slot.
            # Reserving it is this booking, not a second appointment, so it
            # takes the reservation path instead of the "already booked" one.
            placeholder = (imported_booking_state.unreserved_placeholder(record)
                           or bool(record and record.status == CoachCalendarEvent.STATUS_NOT_SCHEDULED
                                   and record.sync_state == CoachCalendarEvent.SYNC_CANCELLED
                                   and not record.scheduled_date))
            if record and not placeholder:
                if record.status != CoachCalendarEvent.STATUS_SCHEDULED:
                    return coach_error(request, code="BOOKING_CONFLICT", message="This booking is no longer in a schedulable state.", status=409)
                if (record.scheduled_date, record.scheduled_time, record.duration_minutes) != (scheduled_date, scheduled_time, duration_minutes):
                    return coach_error(request, code="ALREADY_BOOKED", message="This review already has a different booking request.", status=409)
                if record.sync_state in {CoachCalendarEvent.SYNC_SYNCING, CoachCalendarEvent.SYNC_RECONCILIATION}:
                    return coach_error(request, code="BOOKING_CONFLICT", message="Calendar synchronization is in progress or needs reconciliation.", status=409)
            else:
                if england_non_delivery_reason(scheduled_date):
                    return coach_error(request, code="BOOKING_CONFLICT", message=england_non_delivery_reason(scheduled_date), status=409)
                ensure_coach_booking_available(owner_email, scheduled_date, scheduled_time, duration_minutes,
                                               **({"exclude_record_id": record.pk} if placeholder else {}))
                ensure_learner_calendar_available(
                    learner_id=learner_id, learner_email=clean_text(base_event.get("email")),
                    scheduled_date=scheduled_date, scheduled_time=scheduled_time,
                    duration_minutes=duration_minutes,
                    **({"exclude_record_id": record.pk} if placeholder else {}),
                )
                reserved = dict(
                    owner_name=owner_name,
                    learner_name=clean_text(base_event.get("learner")),
                    learner_email=clean_text(base_event.get("email")),
                    sequence=int(base_event.get("sequence") or 1), target_date=target_date,
                    scheduled_date=scheduled_date, scheduled_time=scheduled_time,
                    duration_minutes=duration_minutes, status=CoachCalendarEvent.STATUS_SCHEDULED,
                    sync_state=CoachCalendarEvent.SYNC_PENDING,
                )
                if placeholder:
                    was_cancelled = record.sync_state == CoachCalendarEvent.SYNC_CANCELLED
                    for field, value in reserved.items():
                        setattr(record, field, value)
                    if was_cancelled:
                        # A cancelled appointment needs a fresh Graph create identity.
                        record.operation_id = uuid4()
                        record.graph_event_id = ""
                        record.graph_immutable_event_id = ""
                        record.graph_organizer_email = ""
                        record.graph_web_link = ""
                        record.meeting_link = ""
                        record.meeting_provider = ""
                    if not clean_text(record.idempotency_key):
                        record.idempotency_key = record.event_key
                    record.save(update_fields=[*reserved, "operation_id", "idempotency_key",
                        "graph_event_id", "graph_immutable_event_id", "graph_organizer_email",
                        "graph_web_link", "meeting_link", "meeting_provider", "updated_at"])
                else:
                    record = CoachCalendarEvent.objects.create(
                        event_key=instance_id, idempotency_key=instance_id,
                        owner_email=owner_email, learner_profile_id=learner_id,
                        event_type=event_type, **reserved,
                    )
    except IntegrityError:
        return coach_error(request, code="BOOKING_CONFLICT", message="A concurrent booking won. Reload this review.", status=409)
    except (LearnerCalendarConflict, ReviewIdentityConflict) as exc:
        return coach_error(request, code="BOOKING_CONFLICT", message=str(exc), status=409)
    except Exception as exc:
        from coach_api.booking_availability import CoachAvailabilityUnavailable
        if isinstance(exc, CoachAvailabilityUnavailable):
            return coach_error(request, code="AVAILABILITY_UNAVAILABLE", message=str(exc), status=503)
        logger.exception("migrated_review_calendar_reservation_failed")
        return coach_error(request, code="CALENDAR_CREATE_FAILED", message="The calendar operation could not be completed. Reload before retrying.", status=500)
    try:
        record, warning, _attempted = synchronize_reserved_calendar_event(record.pk, base_event)
    except Exception:
        logger.exception("migrated_review_graph_sync_failed")
        return coach_error(request, code="GRAPH_CREATE_FAILED", message="The Teams meeting could not be confirmed. Reload before retrying with the same details.", status=502)
    if warning or record.sync_state != CoachCalendarEvent.SYNC_SYNCED or not record.graph_event_id or not calendar_record_has_launch_url(record):
        return coach_error(request, code="GRAPH_CREATE_FAILED", message="The Teams meeting could not be confirmed. The booking is safe to retry with the same details.", status=502)
    with transaction.atomic():
        saved = _owned_migrated_overlay(owner_email, definition, lock=True)
        if not saved or saved.status not in MIGRATED_EDITABLE_STATUSES:
            return coach_error(request, code="BOOKING_CONFLICT", message="The review changed during booking. Reload it.", status=409)
        if saved.status == ImportedReviewInstance.STATUS_NOT_SCHEDULED:
            saved.status = ImportedReviewInstance.STATUS_SCHEDULED
            saved.save(update_fields=["status", "updated_at"])
    return JsonResponse(_imported_review_definition(owner_email, instance_id))
