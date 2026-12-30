"""Calendar-facing Review HTTP endpoints: the verified London-time slots for a coach and
caseload learner, and opening the Curriculum Review form from a calendar event (creating
the durable instance on first open, keyed the same way scheduling creates it).
"""
from datetime import datetime

import curriculum_api.review_management.application.instance_creation as review_application_instance_creation
import curriculum_api.review_management.application.instance_lifecycle as review_application_instance_lifecycle
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
import curriculum_api.review_management.infrastructure.template_rows as review_infrastructure_template_rows
from coach_api.auth import authenticated_coach_email, coach_access_required
from coach_api.caseload.infrastructure.profiles import fetch_caseload_dashboard_profiles
from coach_api.errors import coach_error
from coach_api.models import CoachCalendarEvent
from coach_api.review_sources import ReviewCreationBlocked, require_native_review_creation
from coach_api.reviews.application.instances import (
    LegacyReviewReconciliationRequiredError,
    ReviewTemplateUnavailableError,
    ensure_review_instance_for_calendar_record,
)
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.application.generated import find_generated_timetable_event
from coach_api.validation import ObjectValidator, ValidationError, validation_error_response
from curriculum_api.catalogue.domain.values import parse_int
from django.http import JsonResponse
from django.views.decorators.http import require_GET


@coach_access_required
@require_GET
def coach_review_availability(request):
    """Return verified London-time Review slots for a coach and caseload learner."""
    owner_email = authenticated_coach_email(request).strip().casefold()
    try:
        validator = ObjectValidator(request.GET)
        learner_id = validator.integer("learnerId", required=True, minimum=1)
        day = validator.iso_date("date", required=True)
        duration = validator.integer("durationMinutes", required=True, minimum=15, maximum=480)
        validator.check()
        from coach_api.booking_hours import validate_review_duration
        duration = validate_review_duration(duration)
    except ValidationError as exc:
        return validation_error_response(exc)
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    learner = next((row for row in fetch_caseload_dashboard_profiles(owner_email)
                    if int(getattr(row, "id", 0) or 0) == learner_id), None)
    if learner is None:
        return coach_error(request, code="MISSING_LEARNER",
                           message="The learner is no longer assigned to this coach.", status=404)

    exclude_key = clean_text(request.GET.get("excludeEventKey"))
    exclude_record_id = None
    exclude_record = None
    if exclude_key:
        record = CoachCalendarEvent.objects.filter(
            event_key=exclude_key, owner_email__iexact=owner_email, learner_profile_id=learner_id,
            event_type__in={"mcr", "progress-review", "review"},
        ).first()
        if not record:
            return coach_error(request, code="BOOKING_CONFLICT",
                               message="The current Review booking could not be verified. Refresh and retry.",
                               status=409)
        exclude_record_id = record.pk
        exclude_record = record

    try:
        from learner_api.coach_availability import free_slots, uk_offset_minutes
        times = free_slots(owner_email, day, uk_offset_minutes(day), duration=duration,
                           review_hours=True, exclude_event_key=exclude_key,
                           exclude_record_id=exclude_record_id,
                           review_self_record=exclude_record)
    except Exception as exc:
        from learner_api.coach_availability import AvailabilityUnavailable
        if isinstance(exc, AvailabilityUnavailable):
            return coach_error(request, code="AVAILABILITY_UNAVAILABLE", message=str(exc), status=503)
        logger.exception("coach_review_availability_failed")
        return coach_error(request, code="AVAILABILITY_UNAVAILABLE",
                           message="Could not check the coach calendar. Please retry before booking.",
                           status=503)
    response = JsonResponse({"date": day.isoformat(), "durationMinutes": duration,
                             "timeZone": "Europe/London", "times": times})
    response["Cache-Control"] = "private, no-store"
    return response


@coach_access_required
def coach_review_instance_for_event(request):
    """Open the Curriculum Review form for a calendar event.

    A Review occurrence exists on the calendar before anybody schedules it, so
    the coach can open its form from a generated slot too -- the durable
    instance row is created on first open, idempotently and keyed exactly the
    same way scheduling creates it, so the two paths converge on one instance.
    """
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    try:
        payload = parse_json_body(request)
        validator = ObjectValidator(payload)
        event_key = validator.text("eventKey", required=True, max_length=255)
        validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)

    owner_email = authenticated_coach_email(request)
    if event_key.startswith("imported-review:"):
        base_event, _owner_name = find_generated_timetable_event(owner_email, event_key)
        if not base_event:
            return JsonResponse({"detail": "Calendar event not found for this coach."}, status=404)
        return JsonResponse({"detail": "Imported reviews cannot be opened as native reviews."}, status=409)
    record = CoachCalendarEvent.objects.filter(event_key=event_key, owner_email__iexact=owner_email).first()
    if record and clean_text(record.review_instance_id):
        from coach_api.reconciliation_links import for_calendar
        link = for_calendar(record)
        if link:
            return JsonResponse({"instanceId": link.overlay.event_key})
        return JsonResponse({"instanceId": clean_text(record.review_instance_id)})

    base_event, _owner_name = find_generated_timetable_event(owner_email, event_key)
    if not base_event:
        return JsonResponse({"detail": "Calendar event not found for this coach."}, status=404)

    try:
        require_native_review_creation(int(base_event["learnerId"]))
    except ReviewCreationBlocked as exc:
        return JsonResponse(exc.policy, status=409)

    review_template_id = clean_text(base_event.get("reviewTemplateId")) or (record and clean_text(record.review_template_id))
    if not review_template_id:
        return JsonResponse({"detail": "This event is not a Curriculum review."}, status=400)

    template_row = review_infrastructure_template_rows.get_review_template_row(review_template_id)
    if not template_row:
        return JsonResponse({"detail": "This review is no longer configured in Curriculum."}, status=404)

    target_date = parse_date_value(base_event.get("targetDate"))
    if isinstance(target_date, datetime):
        target_date = target_date.date()

    is_manual = base_event.get("occurrenceSource") == review_domain_instance_rules.OCCURRENCE_SOURCE_MANUAL

    try:
        if record:
            # Advanced unlinked Review rows are historical data.  Refuse to create
            # a fabricated not-scheduled instance; legacy review_responses remain
            # readable through the calendar summary/read path.
            record.review_template_id = review_template_id
            record.occurrence_number = None if is_manual else parse_int(
                base_event.get("occurrenceNumber"), record.sequence,
            )
            if record.status in {
                CoachCalendarEvent.STATUS_IN_PROGRESS,
                CoachCalendarEvent.STATUS_AWAITING_SIGNATURE,
                CoachCalendarEvent.STATUS_COMPLETED,
            } and not clean_text(record.review_instance_id):
                try:
                    ensure_review_instance_for_calendar_record(record, base_event)
                except LegacyReviewReconciliationRequiredError as exc:
                    return JsonResponse({
                        "detail": str(exc),
                        "code": exc.code,
                    }, status=409)
            elif record.status == CoachCalendarEvent.STATUS_SCHEDULED:
                try:
                    ensure_review_instance_for_calendar_record(record, base_event)
                except (ReviewTemplateUnavailableError, ReviewCreationBlocked) as exc:
                    return JsonResponse(getattr(exc, "policy", {"detail": str(exc)}), status=409)
            else:
                instance = review_application_instance_creation.ensure_review_instance(
                    template_row,
                    learner_id=int(base_event["learnerId"]),
                    learner_kind='',
                    programme_id=template_row.get("programme_id"),
                    occurrence_number=None if is_manual else parse_int(
                        base_event.get("occurrenceNumber"),
                        int(base_event.get("sequence") or 1),
                    ),
                    target_date=target_date,
                    coach_email=owner_email,
                    actor=owner_email or "coach",
                    occurrence_source=base_event.get(
                        "occurrenceSource",
                        review_domain_instance_rules.OCCURRENCE_SOURCE_GENERATED,
                    ),
                    occurrence_ref=base_event.get("occurrenceRef") if is_manual else None,
                )
                if not instance:
                    return JsonResponse({"detail": "This review could not be opened."}, status=400)
                record.review_instance_id = instance.get("id")
                record.save(update_fields=[
                    "review_template_id", "occurrence_number", "review_instance_id", "updated_at",
                ])
                review_application_instance_lifecycle.link_calendar_event(
                    instance.get("id"), record.pk, actor=owner_email or "coach",
                )
            record.refresh_from_db()
            return JsonResponse({"instanceId": clean_text(record.review_instance_id)})

        instance = review_application_instance_creation.ensure_review_instance(
            template_row,
            learner_id=int(base_event["learnerId"]),
            learner_kind='',
            programme_id=template_row.get("programme_id"),
            occurrence_number=None if is_manual else parse_int(
                base_event.get("occurrenceNumber"), int(base_event.get("sequence") or 1),
            ),
            target_date=target_date,
            coach_email=owner_email,
            actor=owner_email or "coach",
            occurrence_source=base_event.get(
                "occurrenceSource",
                review_domain_instance_rules.OCCURRENCE_SOURCE_GENERATED,
            ),
            occurrence_ref=base_event.get("occurrenceRef") if is_manual else None,
        )
        if not instance:
            return JsonResponse({"detail": "This review could not be opened."}, status=400)
        return JsonResponse({"instanceId": instance.get("id")})
    except ReviewCreationBlocked as exc:
        return JsonResponse(exc.policy, status=409)
