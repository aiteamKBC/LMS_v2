"""Review instance HTTP endpoints that start a review: initialize the working copy, start an imported review on its verified meeting, and adopt that booking."""
from coach_api import imported_booking_state
from coach_api.auth import authenticated_coach_email, coach_access_required
from coach_api.calendar_booking.application.reservations import _owned_migrated_overlay
from coach_api.errors import coach_error
from coach_api.migrated_reviews import bookable_source_status
from coach_api.migrated_reviews import booking_event_type as migrated_booking_event_type
from coach_api.migrated_reviews import review_family as migrated_review_family
from coach_api.migrated_reviews import source_is_completed as migrated_source_is_completed
from coach_api.migrated_templates import snapshot_assignment_valid
from coach_api.models import CoachCalendarEvent, ImportedReviewInstance
from coach_api.reviews.application.definitions import _imported_review_definition
from coach_api.reviews.domain.imported_forms import _migrated_booking_adoption_version
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.domain.dates import parse_time_value
from coach_api.validation import ValidationError, validation_error_response

from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.views.decorators.http import require_POST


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
