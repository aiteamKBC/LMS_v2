"""Review instance lifecycle HTTP endpoints."""

from learner_api.aptem_review_visibility import ABSENT
from coach_api import imported_booking_state
from coach_api.auth import attributed_write_view
from coach_api.auth import authenticated_coach_email
from coach_api.auth import coach_access_required
from coach_api.auth import is_coach_view_as
from coach_api.calendar_booking.application.reservations import LearnerCalendarConflict
from coach_api.calendar_booking.application.reservations import _owned_migrated_overlay
from coach_api.calendar_booking.application.reservations import coach_learner_personal_calendar_conflicts
from coach_api.calendar_booking.application.reservations import ensure_coach_booking_available
from coach_api.calendar_booking.application.reservations import ensure_learner_calendar_available
from coach_api.calendar_booking.application.reservations import lock_learner_calendar
from coach_api.calendar_booking.application.reserved_events import synchronize_reserved_calendar_event
from coach_api.caseload.infrastructure.profiles import fetch_caseload_dashboard_profiles
from coach_api.caseload.infrastructure.profiles import fetch_source_schedule_rows
from coach_api.errors import coach_error
from coach_api.migrated_reviews import EDITABLE_STATUSES as MIGRATED_EDITABLE_STATUSES
from coach_api.migrated_reviews import booking_event_type as migrated_booking_event_type
from coach_api.migrated_reviews import bookable_source_status
from coach_api.migrated_reviews import review_family as migrated_review_family
from coach_api.migrated_reviews import source_is_completed as migrated_source_is_completed
from coach_api.migrated_reviews import validate_answers as validate_migrated_answers
from coach_api.migrated_templates import snapshot_assignment_valid
from coach_api.models import CoachCalendarEvent
from coach_api.models import ImportedReviewInstance
from coach_api.reviews.api.access import _authorized_review_instance
from coach_api.reviews.application.definitions import _coach_review_instance_definition
from coach_api.reviews.application.definitions import _imported_review_definition
from coach_api.reviews.application.imported import _validated_imported_review_planning
from coach_api.reviews.application.status_sync import _sync_calendar_record_to_review_instance_status
from coach_api.reviews.domain.imported_forms import _migrated_booking_adoption_version
from coach_api.reviews.domain.types import REVIEW_ANCHOR_MISSING_START
from coach_api.reviews.domain.types import REVIEW_TYPE_CODE_MCM
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.domain.dates import parse_schedule_date
from coach_api.shared.domain.dates import parse_time_value
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.application.generated import find_generated_timetable_event
from coach_api.timetable.application.review_events import resolve_review_anchor_date
from coach_api.timetable.infrastructure.calendar_records import calendar_record_has_launch_url
from coach_api.validation import ObjectValidator
from coach_api.validation import ValidationError
from coach_api.validation import validation_error_response
from coach_api.calendar_booking.infrastructure.curriculum_calendar import england_non_delivery_reason
from curriculum_api.meetings.domain.instants import parse_graph_datetime
from datetime import date
from django.conf import settings
from django.db import DatabaseError
from django.db import IntegrityError
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_POST
from uuid import uuid4
from learner_api.models import LearnerProfile
from learner_api.review_progress_snapshot import UnresolvedTrainingPlanTarget
from learner_api.review_progress_snapshot import build_progress_snapshot
import curriculum_api.review_management.application.instance_answers as review_application_instance_answers
import curriculum_api.review_management.application.instance_definitions as review_application_instance_definitions
import curriculum_api.review_management.application.instance_lifecycle as review_application_instance_lifecycle
import curriculum_api.review_management.application.instance_progress as review_application_instance_progress
import curriculum_api.review_management.application.instance_reopening as review_application_instance_reopening
import curriculum_api.review_management.application.instance_signatures as review_application_instance_signatures
import curriculum_api.review_management.domain.classification as review_domain_classification
import curriculum_api.review_management.infrastructure.instance_rows as review_infrastructure_instance_rows


@coach_access_required
def coach_review_instance_initialize(request, instance_id):
    """Explicitly initialize a working copy; only the assigned coach can sync it."""
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    if not instance_id.startswith("imported-review:"):
        return JsonResponse({"detail": "This action is for imported reviews only."}, status=409)
    owner_email = authenticated_coach_email(request).strip().casefold()
    definition = _imported_review_definition(owner_email, instance_id)
    if not definition:
        return JsonResponse({"detail": "Imported review not found for this coach."}, status=404)
    if not definition.get("canInitialize") or definition.get("readOnly") is False:
        return JsonResponse({"detail": "This imported review cannot be initialized."}, status=409)
    from coach_api.migrated_initialization import initialize_imported_review
    try:
        initialize_imported_review(owner_email, definition)
    except (ValueError, IntegrityError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else "This source review is already associated with another overlay."
        return JsonResponse({"detail": message}, status=409)
    return JsonResponse(_imported_review_definition(owner_email, instance_id))


@coach_access_required
def coach_review_instance_local_status(request, instance_id):
    """Start an imported review only after its LMS meeting is verified."""
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    owner_email = authenticated_coach_email(request).strip().casefold()
    try:
        payload = parse_json_body(request)
    except ValidationError as exc:
        return validation_error_response(exc)
    calendar_key = payload.get('calendarEventKey')
    if calendar_key is not None and (not isinstance(calendar_key, str) or not calendar_key):
        return JsonResponse({'detail': 'A valid calendar event key is required.'}, status=400)
    if any(payload.get(key) is not None and (not isinstance(payload[key], str) or not payload[key])
           for key in ('meetingLink', 'scheduledDate', 'scheduledTime')):
        return JsonResponse({'detail': 'Meeting link and schedule must be valid text values.'}, status=400)
    if not instance_id.startswith("imported-review:"):
        # Calendar keys (including legacy/reconciled bookings) are candidates,
        # never imported source IDs. Resolve through the existing authority.
        from coach_api.background_meeting_sync import imported_context
        from coach_api.review_sources import ReviewIdentityConflict
        if not calendar_key or calendar_key != instance_id:
            return JsonResponse({"detail": "This action is for imported reviews only."}, status=409)
        record = CoachCalendarEvent.objects.filter(event_key=calendar_key, owner_email__iexact=owner_email).first()
        try:
            context = imported_context(record) if record else None
        except ReviewIdentityConflict:
            context = None
        if not context or not context.get('overlayId'):
            return JsonResponse({'detail': 'No initialized imported review is associated with this booking.'}, status=409)
        instance_id = context['reviewKey']
    definition = _imported_review_definition(owner_email, instance_id)
    if not definition:
        return JsonResponse({"detail": "Imported review not found for this coach."}, status=404)
    if not definition.get("migratedForm") or definition.get("readOnly"):
        return JsonResponse({"detail": "This imported review is read-only."}, status=409)
    if payload.get("status") != ImportedReviewInstance.STATUS_IN_PROGRESS:
        return JsonResponse({"detail": "Only the in-progress transition is available in Phase B."}, status=400)
    with transaction.atomic():
        overlay = _owned_migrated_overlay(owner_email, definition, lock=True, lock_calendar=True)
        if not overlay:
            return JsonResponse({"detail": "Imported review association mismatch."}, status=409)
        from coach_api.review_sources import booking_for_overlay, ReviewIdentityConflict
        try:
            calendar = booking_for_overlay(overlay, lock=True)
        except ReviewIdentityConflict as exc:
            return coach_error(request, code="BOOKING_CONFLICT", message=str(exc), status=409)
        family = migrated_review_family((definition.get("historicalReview") or {}).get("type"))
        if not calendar or (calendar_key is not None and calendar.event_key != calendar_key):
            return coach_error(request, code="BOOKING_CONFLICT", message="Book and confirm the Teams meeting before starting this review.", status=409)
        if (('meetingLink' in payload and payload['meetingLink'] not in {calendar.meeting_link, calendar.graph_web_link})
                or (payload.get('scheduledDate') and payload['scheduledDate'] != str(calendar.scheduled_date))
                or (payload.get('scheduledTime') and parse_time_value(payload['scheduledTime']) != calendar.scheduled_time)):
            return coach_error(request, code='BOOKING_CONFLICT', message='The meeting booking changed. Refresh the review before starting it.', status=409)
        from coach_api.imported_review_start import start_locked
        from coach_api.migrated_reviews import source_is_completed
        if not start_locked(overlay, calendar, family,
                            source_completed=source_is_completed(definition.get('historicalReview') or {})):
            return JsonResponse({'detail': 'Only an initialized, scheduled review with a confirmed booking can be started.'}, status=409)
    return JsonResponse(_imported_review_definition(owner_email, instance_id))


@coach_access_required
@require_POST
def coach_review_instance_adopt_booking(request, instance_id):
    """Advance an imported form using its verified booking, without Graph I/O.

    Called automatically by the coach workspace. Reads remain read-only, and
    adopting a past/existing appointment never goes through new-booking rules.
    """
    from coach_api.review_sources import booking_for_overlay, ReviewIdentityConflict
    from coach_api import imported_meeting_ownership as meeting_ownership

    owner_email = authenticated_coach_email(request).strip().casefold()
    if not instance_id.startswith("imported-review:"):
        return JsonResponse({"detail": "This action is for imported reviews only."}, status=409)
    definition = _imported_review_definition(owner_email, instance_id)
    if not definition:
        return JsonResponse({"detail": "Imported review not found for this coach."}, status=404)
    try:
        payload = parse_json_body(request) if request.body else {}
    except ValidationError as exc:
        return validation_error_response(exc)
    expected_version = payload.get("bookingAdoptionVersion")
    if "bookingAdoptionVersion" in payload and (not isinstance(expected_version, str) or not expected_version):
        return JsonResponse({"detail": "A valid bookingAdoptionVersion is required."}, status=400)
    family = migrated_review_family((definition.get("historicalReview") or {}).get("type"))

    def source_allows_adoption(review):
        source_status = str(review.get("sourceStatus") or "").strip().casefold().replace(" ", "-")
        # Keep a verified existing meeting when an active imported review has
        # progressed in Aptem; adoption never creates another appointment.
        return bool(bookable_source_status(source_status)
                    and not migrated_source_is_completed(review.get("historicalReview") or {}))

    if (family not in {"MCM", "PR", "PR_SKILLS_RADAR"}
            or not definition.get("migratedForm") or definition.get("readOnly")
            or definition.get("previewOnly")
            or (definition.get("templateSync") or {}).get("status") == "conflict"
            or not source_allows_adoption(definition)):
        return JsonResponse({"detail": "This review cannot adopt an existing meeting."}, status=409)
    try:
        with transaction.atomic():
            # Same learner -> calendar -> overlay lock order as start/submit.
            overlay = _owned_migrated_overlay(owner_email, definition, lock=True, lock_calendar=True)
            # Recheck the full source/booking resolver under the learner lock;
            # a second legacy appointment must not be hidden by a canonical key.
            current = _imported_review_definition(owner_email, instance_id)
            if (not current or current.get("readOnly") or not current.get("migratedForm")
                    or current.get("previewOnly") or (current.get("booking") or {}).get("conflict")
                    or (current.get("templateSync") or {}).get("status") == "conflict"
                    or migrated_review_family((current.get("historicalReview") or {}).get("type")) != family
                    or not source_allows_adoption(current)):
                return JsonResponse({"detail": "The review or meeting association changed. Reload the review.",
                                     "code": "BOOKING_CONFLICT"}, status=409)
            if (not overlay or overlay.completed_at
                    or overlay.learner_profile_id != current["instance"]["learnerId"]
                    or overlay.source_review_id != int(current["historicalReview"]["id"])
                    or not snapshot_assignment_valid(overlay, family, current.get("migratedProgrammeKey"))
                    or overlay.status not in {ImportedReviewInstance.STATUS_NOT_SCHEDULED,
                                              ImportedReviewInstance.STATUS_SCHEDULED,
                                              ImportedReviewInstance.STATUS_IN_PROGRESS}):
                return JsonResponse({"detail": "The review changed. Reload it before linking the meeting."}, status=409)
            if expected_version is not None and expected_version != _migrated_booking_adoption_version(overlay):
                return JsonResponse({
                    "detail": "This review changed in another session. Reopen it and review the latest answers before saving. Your unsaved text has been kept on screen.",
                    "code": "ANSWER_CONFLICT",
                }, status=409)
            calendar = booking_for_overlay(overlay, lock=True)
            if (not calendar
                    or calendar.event_key != (current.get("booking") or {}).get("eventKey")
                    or not imported_booking_state.verified_meeting(
                        calendar, owner_email=owner_email,
                        event_type=migrated_booking_event_type(family))):
                return JsonResponse({"detail": "A verified, synced meeting with a date and time is required.",
                                     "code": "BOOKING_CONFLICT"}, status=409)
            if getattr(settings, 'APTEM_MEETING_OWNERSHIP_ENABLED', False):
                try:
                    meeting_ownership.require_activation_ready()
                    meeting_ownership.bind_owned_overlay(calendar, overlay)
                except meeting_ownership.MeetingOwnershipError:
                    return JsonResponse({"detail": "The Teams meeting ownership needs reconciliation.",
                                         "code": "BOOKING_CONFLICT"}, status=409)
            # Retries never regress an already scheduled/started review or
            # alter answers, signatures, the source record or calendar identity.
            if overlay.status == ImportedReviewInstance.STATUS_NOT_SCHEDULED:
                overlay.status = ImportedReviewInstance.STATUS_SCHEDULED
                overlay.save(update_fields=["status", "updated_at"])
            # Return the checked content and its new answerVersion while the
            # overlay is still locked, so a retry cannot accept a later edit.
            return JsonResponse(_imported_review_definition(owner_email, instance_id))
    except ReviewIdentityConflict as exc:
        return JsonResponse({"detail": str(exc), "code": "BOOKING_CONFLICT"}, status=409)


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


@coach_access_required
def coach_review_instance_detail(request, instance_id):
    if request.method != "GET":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    if instance_id.startswith("imported-review:"):
        definition = _imported_review_definition(
            authenticated_coach_email(request), instance_id,
            preview_only=is_coach_view_as(request),
        )
        if not definition:
            return JsonResponse({"detail": "Imported review not found for this coach."}, status=404)
        if not is_coach_view_as(request):
            from coach_api.migrated_template_sync import synchronize_on_open
            definition = synchronize_on_open(authenticated_coach_email(request), instance_id, definition)
            if not definition:
                return JsonResponse({"detail": "Imported review not found for this coach."}, status=404)
        response = JsonResponse(definition)
        response["Cache-Control"] = "private, no-store"
        return response
    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error
    from coach_api.reconciliation_links import for_native
    link = for_native(instance_id)
    if link:
        definition = _imported_review_definition(authenticated_coach_email(request), link.overlay.event_key,
                                                 preview_only=is_coach_view_as(request))
        if not definition:
            return JsonResponse({"detail": "Imported review not available for this coach."}, status=404)
        return JsonResponse(definition)
    # Opening this form is not evidence the Teams meeting started -- it used
    # to flip status to in-progress here. The real trigger is a confirmed
    # Microsoft Teams attendance signal; see
    # apply_teams_attendance_status_transition.
    return JsonResponse(_coach_review_instance_definition(instance_row))


@coach_access_required
def coach_review_instance_answers(request, instance_id):
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    owner_email = authenticated_coach_email(request)
    if instance_id.startswith("imported-review:"):
        owner_email = owner_email.strip().casefold()
        definition = _imported_review_definition(owner_email, instance_id)
        if not definition:
            return JsonResponse({"detail": "Imported review not found for this coach."}, status=404)
        if definition.get("readOnly"):
            return JsonResponse({"detail": "This imported review is read-only."}, status=409)
        try:
            payload = parse_json_body(request)
        except ValidationError as exc:
            return validation_error_response(exc)
        answers = payload.get("answers")
        if not isinstance(answers, dict):
            return JsonResponse({"detail": "answers must be an object keyed by field id."}, status=400)
        if definition.get("migratedForm"):
            from coach_api.migrated_summary_binding import AnswerConflict, check_answer_version, record_answer_edit
            from coach_api.migrated_template_sync import TemplateSyncConflict, preserve_inactive_answers, synchronize_definition_locked
            with transaction.atomic():
                imported = _owned_migrated_overlay(owner_email, definition, lock=True,
                    lock_calendar=definition.get("template", {}).get("reviewTypeCode") == "aptem_psp")
                if not imported or imported.status not in MIGRATED_EDITABLE_STATUSES:
                    return JsonResponse({"detail": "Imported review association or status mismatch."}, status=409)
                try:
                    check_answer_version(imported, payload)
                    if synchronize_definition_locked(imported, definition):
                        return JsonResponse({"detail": "The review template changed. Reopen the review to check its latest questions before saving. Your unsaved answers have been kept on screen.", "code": "template_sync_changed"}, status=409)
                    validate_migrated_answers(imported.template_snapshot, answers)
                    planning = _validated_imported_review_planning(imported, payload, owner_email, completing=False)
                    from coach_api.migrated_skills_radar import check_role_edits
                    check_role_edits(imported.template_snapshot, imported.answers or {}, answers, 'advisor')
                except TemplateSyncConflict as exc:
                    return JsonResponse({"detail": str(exc), "templateSync": exc.response()}, status=409)
                except AnswerConflict as exc:
                    return JsonResponse({"detail": str(exc), "code": "ANSWER_CONFLICT"}, status=409)
                except ValueError as exc:
                    return JsonResponse({"detail": str(exc)}, status=400)
                record_answer_edit(imported, answers, actor=owner_email,
                                   edited_fields=payload.get("editedFields") if isinstance(payload.get("editedFields"), list) else ())
                if planning is not None:
                    from coach_api.migrated_review_planning import store_planning
                    store_planning(imported, planning)
                imported.answers = preserve_inactive_answers(imported.template_snapshot, imported.answers or {}, answers)
                imported.save(update_fields=["answers", "meeting_intelligence", "updated_at"])
                from coach_api.migrated_completion import complete_personal_support_if_ready
                complete_personal_support_if_ready(imported)
                # Return answers and their version from the same locked state.
                return JsonResponse(_imported_review_definition(owner_email, imported.event_key))
        field_ids = {
            field["id"]
            for section in definition.get("sections", [])
            for field in section.get("fields", [])
        }
        if any(field_id not in field_ids for field_id in answers):
            return JsonResponse({"detail": "answers contains a field that is not part of this review."}, status=400)
        imported, _created = ImportedReviewInstance.objects.get_or_create(
            owner_email=owner_email,
            event_key=definition["instance"]["id"],
            defaults={"learner_profile_id": definition["instance"]["learnerId"]},
        )
        if imported.status == ImportedReviewInstance.STATUS_COMPLETED:
            return JsonResponse({"detail": "This review has already been completed and is read-only."}, status=409)
        imported.answers = answers
        imported.save(update_fields=["answers", "updated_at"])
        return JsonResponse(_imported_review_definition(owner_email, imported.event_key))

    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error
    try:
        payload = parse_json_body(request)
    except ValidationError as exc:
        return validation_error_response(exc)
    answers = payload.get("answers")
    if not isinstance(answers, dict):
        return JsonResponse({"detail": "answers must be an object keyed by field id."}, status=400)
    try:
        review_application_instance_answers.save_review_instance_answers(instance_row, answers, actor=owner_email)
    except ValueError as exc:
        return JsonResponse({'detail': str(exc)}, status=409)
    return JsonResponse(_coach_review_instance_definition(
        review_infrastructure_instance_rows.get_review_instance(instance_row["id"])
    ))


@coach_access_required
@attributed_write_view
def coach_review_instance_progress(request, instance_id):
    """Calculate (or recalculate) and FREEZE this Progress Review's learner
    progress figures.

    Explicit action only. Nothing recalculates on open, reload, completion or
    PDF download -- a stored snapshot is returned as it was stored, and only
    this endpoint ever replaces it.

    The target cutoff is this server's one timezone-aware clock reading now.
    The learner start remains snapshot metadata; target inclusion itself comes
    from the resolved plan's authoritative curriculum week dates. A timestamp,
    target date, or scheduled date sent by the browser is never used.

    Authorization retains the selected coach's ownership gate. A super-admin
    using view-as is attributed as the actor of this one explicit write.
    """
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error

    definition = review_application_instance_definitions.review_instance_form_definition(instance_row)
    if definition["template"].get("reviewTypeCode") != review_domain_classification.REVIEW_TYPE_CODE_PROGRESS_REVIEW:
        # Identified by the Review Type's stable code, never by the template's
        # name -- another Review Type simply has no progress snapshot.
        return JsonResponse({"detail": "Calculating progress is only available on a Progress Review."}, status=404)

    learner_profile = LearnerProfile.objects.filter(pk=instance_row.get("learner_id")).first()
    if learner_profile is None:
        return JsonResponse({"detail": "This review's learner record could not be found."}, status=404)

    commercial_rows, enrolment_rows = fetch_source_schedule_rows([learner_profile])
    learner_start_date, anchor_reason = resolve_review_anchor_date(
        int(learner_profile.id), commercial_rows, enrolment_rows,
    )
    if learner_start_date is None:
        # Never fall back to a cohort/group/programme date: an absent
        # learner-specific start date means this cannot be calculated at all.
        return JsonResponse({
            "detail": "This learner has no individual programme start date, so progress cannot be calculated.",
            "errors": {"learnerStartDate": [anchor_reason or REVIEW_ANCHOR_MISSING_START]},
        }, status=409)

    source = commercial_rows.get(int(learner_profile.id)) or enrolment_rows.get(int(learner_profile.id))
    owner_email = authenticated_coach_email(request)
    actor = owner_email
    if is_coach_view_as(request):
        admin = request.coach_view_as_admin
        admin_identity = clean_text(getattr(admin, "username", "") or getattr(admin, "email", "")) or "Administrator"
        actor = f"{admin_identity} (for {owner_email})"
    try:
        snapshot = build_progress_snapshot(
            source or learner_profile, learner_profile,
            learner_start_date=learner_start_date,
            # The authoritative calculated_at: this server's clock, taken here.
            calculated_at=timezone.now(),
            calculated_by=actor,
        )
        review_application_instance_progress.save_review_instance_progress_snapshot(
            instance_row, snapshot, actor=actor,
        )
    except UnresolvedTrainingPlanTarget as exc:
        return JsonResponse({
            "detail": str(exc),
            "errors": {"targetSchedule": exc.calculation.get("unresolvedReasons") or []},
        }, status=409)
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except DatabaseError:
        logger.warning("Progress Review snapshot failed for instance %s", instance_id, exc_info=True)
        return JsonResponse({"detail": "Progress could not be calculated. Please try again."}, status=503)

    return JsonResponse(
        _coach_review_instance_definition(
            review_infrastructure_instance_rows.get_review_instance(instance_row["id"]),
        )
    )


@coach_access_required
def coach_review_instance_complete(request, instance_id):
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    owner_email = authenticated_coach_email(request)
    if instance_id.startswith("imported-review:"):
        owner_email = owner_email.strip().casefold()
        definition = _imported_review_definition(owner_email, instance_id)
        if not definition:
            return JsonResponse({"detail": "Imported review not found for this coach."}, status=404)
        if definition.get("readOnly"):
            return JsonResponse({"detail": "This imported review is read-only."}, status=409)
        payload = {}
        if request.body:
            try:
                payload = parse_json_body(request)
            except ValidationError as exc:
                return validation_error_response(exc)
        if not isinstance(payload, dict):
            return JsonResponse({"detail": "Request body must be a JSON object."}, status=400)
        answers = payload.get("answers", {})
        if not isinstance(answers, dict):
            return JsonResponse({"detail": "answers must be an object keyed by field id."}, status=400)
        if definition.get("migratedForm"):
            with transaction.atomic():
                imported = _owned_migrated_overlay(owner_email, definition, lock=True, lock_calendar=True)
                if not imported or imported.status != ImportedReviewInstance.STATUS_IN_PROGRESS:
                    return JsonResponse({"detail": "Only an in-progress migrated review can be submitted."}, status=409)
                final_answers = payload.get("answers", imported.answers)
                from coach_api.migrated_summary_binding import AnswerConflict, check_answer_version, record_answer_edit
                try:
                    from coach_api.migrated_completion import submit
                    check_answer_version(imported, payload)
                    planning = _validated_imported_review_planning(imported, payload, owner_email, completing=True)
                    record_answer_edit(imported, final_answers, actor=owner_email,
                                       edited_fields=payload.get("editedFields") if isinstance(payload.get("editedFields"), list) else ())
                    submit(imported, final_answers)
                    if planning is not None:
                        from coach_api.migrated_review_planning import store_planning
                        store_planning(imported, planning)
                except AnswerConflict as exc:
                    return JsonResponse({"detail": str(exc), "code": "ANSWER_CONFLICT"}, status=409)
                except ValueError as exc:
                    return JsonResponse({"detail": str(exc)}, status=400)
                imported.save(update_fields=["meeting_intelligence"])
                from coach_api.migrated_completion_views import _mirror_status
                _mirror_status(imported)
            return JsonResponse(_imported_review_definition(owner_email, imported.event_key))
        field_ids = {
            field["id"]
            for section in definition.get("sections", [])
            for field in section.get("fields", [])
        }
        if any(field_id not in field_ids for field_id in answers):
            return JsonResponse({"detail": "answers contains a field that is not part of this review."}, status=400)
        imported, _created = ImportedReviewInstance.objects.get_or_create(
            owner_email=owner_email,
            event_key=definition["instance"]["id"],
            defaults={"learner_profile_id": definition["instance"]["learnerId"]},
        )
        if imported.status == ImportedReviewInstance.STATUS_COMPLETED:
            return JsonResponse({"detail": "This review has already been completed."}, status=409)
        imported.answers = answers
        imported.status = ImportedReviewInstance.STATUS_COMPLETED
        imported.completed_at = timezone.now()
        imported.save(update_fields=["answers", "status", "completed_at", "updated_at"])
        return JsonResponse(_imported_review_definition(owner_email, imported.event_key))

    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error
    payload = {}
    if request.body:
        try:
            payload = parse_json_body(request)
        except ValidationError as exc:
            return validation_error_response(exc)
    if not isinstance(payload, dict):
        return JsonResponse({"detail": "Request body must be a JSON object."}, status=400)
    answers = payload.get("answers")
    if answers is not None and not isinstance(answers, dict):
        return JsonResponse({"detail": "answers must be an object keyed by field id."}, status=400)
    ok, errors = review_application_instance_lifecycle.complete_review_instance(
        instance_row, actor=owner_email, answers=answers,
    )
    if not ok:
        # errors is {'status': [...]} for an invalid lifecycle transition (not
        # editable, or already submitted/completed) or {'fields': [...]}
        # for unanswered required questions -- surface whichever one applies
        # as the headline message so the coach sees why, not a generic string.
        detail = (errors or {}).get("status", ["This review cannot be completed yet."])[0]
        return JsonResponse({"detail": detail, "errors": errors}, status=400)
    instance_row = review_infrastructure_instance_rows.get_review_instance(instance_row["id"])
    # Completion already mirrors the verified calendar link in its transaction.
    return JsonResponse(_coach_review_instance_definition(instance_row))


@coach_access_required
@attributed_write_view
def coach_review_instance_mark_in_progress_manually(request, instance_id):
    """Authorised fallback: scheduled -> in-progress when Teams attendance
    cannot be detected (Graph outage, delayed report, meeting held outside
    Teams, scheduler failure, etc). See
    curriculum_api.review_instances.mark_review_instance_in_progress_manually
    for the lifecycle/data rules this enforces; this view is only
    authorization + request parsing + actor attribution.

    Reachable by the assigned coach, or by a super-admin who has opened that
    coach's workspace via viewAsCoach -- coach_access_required already
    refuses an unrelated coach or a super-admin with no coach selected, and
    _authorized_review_instance below refuses a coach whose own email does
    not own this instance. @attributed_write_view is what lets the super-
    admin write here at all (view-as is otherwise read-only); the actor
    string below is what keeps that write correctly attributed rather than
    silently recorded as the coach whose workspace happens to be open.
    """
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error
    try:
        payload = parse_json_body(request)
    except ValidationError as exc:
        return validation_error_response(exc)

    owner_email = authenticated_coach_email(request)
    actor = owner_email
    if is_coach_view_as(request):
        admin = getattr(request, "coach_view_as_admin", None)
        admin_identity = clean_text(getattr(admin, "username", "") or getattr(admin, "email", "")) or "Administrator"
        actor = f"{admin_identity} (for {owner_email})"

    reason_code = clean_text(payload.get("reasonCode"))
    note = clean_text(payload.get("note"))
    started_at_raw = clean_text(payload.get("startedAt"))
    started_at = None
    if started_at_raw:
        started_at = parse_graph_datetime(started_at_raw)
        if started_at is None:
            return JsonResponse({"detail": "startedAt must be a valid date/time.", "errors": {"startedAt": ["Invalid date/time."]}}, status=400)
        if started_at.tzinfo is not None:
            started_at = started_at.astimezone(timezone.UTC).replace(tzinfo=None)

    ok, result = review_application_instance_lifecycle.mark_review_instance_in_progress_manually(
        instance_row, reason_code=reason_code, note=note, started_at=started_at, actor=actor,
    )
    if not ok:
        detail = next(iter(result.values()))[0] if result else "This review cannot be marked in progress."
        return JsonResponse({"detail": detail, "errors": result}, status=400)

    updated_instance = review_infrastructure_instance_rows.get_review_instance(instance_row["id"])
    _sync_calendar_record_to_review_instance_status(updated_instance)
    return JsonResponse(_coach_review_instance_definition(updated_instance))


@coach_access_required
@attributed_write_view
def coach_review_instance_reopen(request, instance_id):
    """Reopen a completed/awaiting-signature review so the coach can correct it.

    See curriculum_api.review_instances.reopen_review_instance_for_editing for
    the lifecycle/data rules this enforces -- including that every signature
    already collected is cleared, with the pre-reopen answers and signatures
    frozen into curriculum.review_instance_reopens first. This view is only
    authorization + request parsing + actor attribution.

    Same authorization model as coach_review_instance_mark_in_progress_manually
    above: coach_access_required refuses an unrelated coach or a super-admin
    with no coach selected, _authorized_review_instance refuses a coach whose
    own email does not own this instance, and @attributed_write_view is what
    lets a super-admin in view-as mode write here at all while keeping the
    write attributed to them rather than to the coach whose workspace is open.

    Unlike that view this does NOT call
    _sync_calendar_record_to_review_instance_status afterwards: the reopen
    already moved the linked Calendar row inside its own transaction (see
    _mirror_linked_calendar_after_reopen), and that helper only knows how to
    project completed/awaiting-signature forwards, so calling it here would be
    a second, competing writer.
    """
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error
    try:
        payload = parse_json_body(request)
    except ValidationError as exc:
        return validation_error_response(exc)

    owner_email = authenticated_coach_email(request)
    actor = owner_email
    if is_coach_view_as(request):
        admin = getattr(request, "coach_view_as_admin", None)
        admin_identity = clean_text(getattr(admin, "username", "") or getattr(admin, "email", "")) or "Administrator"
        actor = f"{admin_identity} (for {owner_email})"

    reason_code = clean_text(payload.get("reasonCode"))
    note = clean_text(payload.get("note"))

    try:
        ok, result = review_application_instance_reopening.reopen_review_instance_for_editing(
            instance_row, reason_code=reason_code, note=note, actor=actor,
        )
    except ValueError as exc:
        # A Calendar row that no longer matches its instance -- reconciliation,
        # not user input. Same handling as the signature endpoint.
        return JsonResponse({"detail": str(exc)}, status=400)
    if not ok:
        detail = next(iter(result.values()))[0] if result else "This review cannot be reopened."
        return JsonResponse({"detail": detail, "errors": result}, status=400)

    updated_instance = review_infrastructure_instance_rows.get_review_instance(instance_row["id"])
    return JsonResponse(_coach_review_instance_definition(updated_instance))


@coach_access_required
def coach_review_instance_signature(request, instance_id):
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    if instance_id.startswith("imported-review:"):
        definition = _imported_review_definition(authenticated_coach_email(request), instance_id)
        if not definition:
            return JsonResponse({"detail": "Imported review not found for this coach."}, status=404)
        return JsonResponse({"detail": "Imported review signatures cannot be changed here."}, status=409)
    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error
    try:
        payload = parse_json_body(request)
    except ValidationError as exc:
        return validation_error_response(exc)
    role = clean_text(payload.get("role")).lower()
    if role != "advisor":
        return JsonResponse({"detail": "A coach may only sign as the coach."}, status=403)
    retry_log = payload.get('retryMonthlyLogSignature', False)
    if type(retry_log) is not bool:
        return JsonResponse({"detail": "retryMonthlyLogSignature must be a boolean."}, status=400)
    if retry_log:
        if 'signature' in payload:
            return JsonResponse({"detail": "Retry uses the saved MCM signature."}, status=400)
        definition = _coach_review_instance_definition(instance_row)
        saved = definition.get('signatures', {}).get('advisor', {})
        if definition.get('template', {}).get('reviewTypeCode') != REVIEW_TYPE_CODE_MCM or not saved.get('signed'):
            return JsonResponse({"detail": "There is no signed MCM Monthly Log to retry."}, status=409)
        from coach_api import mcm_monthly_log
        definition['coachMonthlyLog'] = mcm_monthly_log.sync(
            instance_row.get('learner_id'), instance_row.get('target_date'),
            saved.get('signature'), saved.get('signedName'))
        return JsonResponse(definition)
    owner_email = authenticated_coach_email(request)
    try:
        result = review_application_instance_signatures.record_review_instance_signature(
            instance_row, role,
            signed_by=owner_email, signed_name=clean_text(payload.get("signedName")),
            signature=clean_text(payload.get("signature")), actor=owner_email,
        )
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    # The canonical review/calendar transaction has committed. Monthly Logs is
    # a separate reporting write; a failure must leave the MCM signed and be
    # visible to the coach for a retry using the saved mark.
    definition = _coach_review_instance_definition(
        review_infrastructure_instance_rows.get_review_instance(instance_row["id"]))
    if definition.get('template', {}).get('reviewTypeCode') == REVIEW_TYPE_CODE_MCM:
        from coach_api import mcm_monthly_log
        saved = result.get('signatures', {}).get('advisor', {})
        definition['coachMonthlyLog'] = mcm_monthly_log.sync(
            instance_row.get('learner_id'), instance_row.get('target_date'),
            saved.get('signature'), saved.get('signedName'))
    return JsonResponse(definition)
