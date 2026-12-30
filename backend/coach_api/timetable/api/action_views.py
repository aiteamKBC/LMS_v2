"""Timetable event HTTP endpoint: start, complete, sign or cancel a booked event."""
from coach_api.auth import authenticated_coach_email, coach_access_required
from coach_api.calendar_booking.application.reservations import LearnerCalendarConflict
from coach_api.calendar_booking.application.reserved_events import cancel_reserved_calendar_event
from coach_api.caseload.infrastructure.profiles import (
    build_learner_profile_map,
    fetch_owner_active_learner_profiles,
)
from coach_api.errors import coach_error
from coach_api.meetings.domain.sync_status import public_graph_sync_warning
from coach_api.models import CoachCalendarEvent
from coach_api.reviews.application.status_sync import (
    _sync_calendar_record_to_review_instance_status,
)
from coach_api.reviews.domain.form_fields import (
    MONTHLY_COACHING_AGREEMENT_RESPONSE_IDS,
    MONTHLY_COACHING_REQUIRED_RESPONSE_IDS,
    MONTHLY_COACHING_RESPONSE_IDS,
    MONTHLY_COACHING_YES_NO_RESPONSE_IDS,
    PROGRESS_REVIEW_KEY_THEMES,
    PROGRESS_REVIEW_RATING_RESPONSE_IDS,
    PROGRESS_REVIEW_REQUIRED_RESPONSE_IDS,
    PROGRESS_REVIEW_RESPONSE_IDS,
    PROGRESS_REVIEW_YES_NO_RESPONSE_IDS,
)
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.application.events import (
    build_catchup_calendar_event,
    overlay_calendar_record,
)
from coach_api.timetable.application.generated import (
    find_catchup_calendar_record,
    find_generated_timetable_event,
)
from coach_api.timetable.infrastructure.calendar_records import (
    calendar_record_has_launch_url,
    calendar_record_needs_schedule_repair,
    save_calendar_sync_warning,
)
from coach_api.validation import ObjectValidator, ValidationError, validation_error_response
from datetime import date

import curriculum_api.review_management.application.instance_lifecycle as review_application_instance_lifecycle
import curriculum_api.review_management.application.instance_signatures as review_application_instance_signatures
import curriculum_api.review_management.infrastructure.instance_rows as review_infrastructure_instance_rows
from django.http import JsonResponse
from django.utils import timezone


@coach_access_required
def coach_timetable_event_action(request):
    if request.method not in ("POST", "PATCH"):
        return JsonResponse({"detail": "Method not allowed."}, status=405)

    try:
        payload = parse_json_body(request)
        validator = ObjectValidator(payload)
        event_key = validator.text("eventKey", required=True, max_length=255)
        action = validator.text(
            "action", required=True, lower=True, choices={"start", "complete", "sign", "cancel"}
        )
        validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)

    if event_key.startswith("imported-review:"):
        if action != "cancel":
            return coach_error(request, code="BOOKING_CONFLICT", message="Open the migrated review for its meeting actions.", status=409)
        from coach_api.imported_review_cancellation import cancel, ImportedMeetingCancelConflict
        try:
            cancel(authenticated_coach_email(request), event_key)
        except ImportedMeetingCancelConflict as exc:
            return coach_error(request, code="BOOKING_CONFLICT", message=str(exc), status=409)
        updated_event, _ = find_generated_timetable_event(authenticated_coach_email(request), event_key)
        if not updated_event:
            return coach_error(request, code="BOOKING_CONFLICT", message="Meeting cancelled. Reload the Review to see its current state.", status=409)
        return JsonResponse({"event": updated_event, "warning": ""})

    owner_email = authenticated_coach_email(request)

    catchup_record, owner_name = find_catchup_calendar_record(owner_email, event_key)
    if catchup_record:
        warning = ""
        if action == "sign":
            return JsonResponse({"detail": "Only progress reviews can be signed off."}, status=400)
        if action == "start" and not calendar_record_has_launch_url(catchup_record):
            return JsonResponse({"detail": "This event does not have a Teams link yet. Schedule it again first."}, status=409)
        if action == "start" and catchup_record.status != CoachCalendarEvent.STATUS_SCHEDULED:
            return JsonResponse({"detail": "Only a scheduled event can be started."}, status=409)
        if action == "start" and catchup_record.scheduled_date and catchup_record.scheduled_date > date.today():
            return JsonResponse({"detail": "Join Meeting becomes available on the scheduled day."}, status=409)
        if action == "complete" and catchup_record.status != CoachCalendarEvent.STATUS_IN_PROGRESS:
            return JsonResponse({"detail": "Start the event before completing it."}, status=409)
        if action == "start":
            catchup_record.status = CoachCalendarEvent.STATUS_IN_PROGRESS
        elif action == "complete":
            catchup_record.status = CoachCalendarEvent.STATUS_COMPLETED
        elif action == "cancel":
            try:
                catchup_record, warning = cancel_reserved_calendar_event(catchup_record)
            except LearnerCalendarConflict as exc:
                return JsonResponse({"detail": str(exc)}, status=409)

        catchup_record.last_graph_sync_error = public_graph_sync_warning(warning)
        catchup_record.save()
        if action == "complete":
            from learner_api.session_recovery import refresh_catchup_attendance
            try:
                refresh_catchup_attendance(event_key)
            except Exception:
                logger.exception("Catch-up saved but lecture register update needs retry")
                warning = "Catch-up completed. The lecture attendance register still needs synchronization."

        learner = fetch_owner_active_learner_profiles(owner_email)
        learner_map = build_learner_profile_map(learner)
        updated_event = build_catchup_calendar_event(
            catchup_record,
            owner_name=owner_name,
            learner=learner_map.get(catchup_record.learner_id),
        )
        return JsonResponse({"event": updated_event, "warning": warning})

    base_event, owner_name = find_generated_timetable_event(owner_email, event_key)
    if not base_event:
        return JsonResponse({"detail": "Calendar event not found for this coach."}, status=404)
    if (
        base_event.get("reviewSource") == "aptem"
        and base_event.get("status") == CoachCalendarEvent.STATUS_COMPLETED
    ):
        return JsonResponse({"detail": "This historical imported review is read-only."}, status=409)

    record = CoachCalendarEvent.objects.filter(owner_email__iexact=owner_email, event_key=event_key).first()
    if not record:
        return JsonResponse({"detail": "This event has not been scheduled yet."}, status=400)
    from coach_api.reconciliation_links import for_calendar
    reconciliation = for_calendar(record)
    if reconciliation:
        return JsonResponse({"detail": "Use the reconciled imported Review form for lifecycle actions.",
                             "code": "REVIEW_RECONCILED", "instanceId": reconciliation.overlay.event_key}, status=409)
    if calendar_record_needs_schedule_repair(record):
        save_calendar_sync_warning(
            record,
            reason=clean_text(record.last_graph_sync_error),
        )
        return JsonResponse({"detail": "This event does not have a Teams link. Retry calendar synchronization before continuing."}, status=409)

    warning = ""
    review_responses = None
    completion_source = base_event.get("source")
    response_ids = (
        PROGRESS_REVIEW_RESPONSE_IDS
        if completion_source == "progress-review"
        else MONTHLY_COACHING_RESPONSE_IDS
        if completion_source == "mcr"
        else None
    )
    required_response_ids = (
        PROGRESS_REVIEW_REQUIRED_RESPONSE_IDS
        if completion_source == "progress-review"
        else MONTHLY_COACHING_REQUIRED_RESPONSE_IDS
        if completion_source == "mcr"
        else response_ids
    )
    # A row linked to a Curriculum-driven review_instances row must not be
    # completed/signed through this legacy hard-coded payload -- that engine
    # is the canonical one for it (see the "complete"/"sign" branches below).
    # Skipping the legacy validation here, rather than running it and then
    # discarding the result, avoids maintaining two competing definitions of
    # "valid answers" for the same review.
    if action == "complete" and response_ids and not record.review_instance_id:
        submitted_responses = payload.get("reviewResponses")
        if not isinstance(submitted_responses, dict):
            return validation_error_response(ValidationError({
                "reviewResponses": ["Responses are required as a JSON object before completing the session."]
            }))
        invalid_response_text = {
            f"reviewResponses.{key}": ["Must be a string of at most 4000 characters."]
            for key, value in submitted_responses.items()
            if key in response_ids and (not isinstance(value, str) or len(value.strip()) > 4000)
        }
        if invalid_response_text:
            return validation_error_response(ValidationError(invalid_response_text))
        review_responses = {
            key: clean_text(submitted_responses.get(key))
            for key in response_ids
        }
        missing = sorted(
            key
            for key in (required_response_ids or set())
            if not review_responses.get(key)
        )
        if missing:
            return validation_error_response(ValidationError({
                f"reviewResponses.{key}": ["This response is required."] for key in missing
            }))
        if completion_source == "progress-review":
            invalid_ratings = sorted(
                key
                for key in PROGRESS_REVIEW_RATING_RESPONSE_IDS
                if not review_responses.get(key, "").isdigit()
                or not 1 <= int(review_responses[key]) <= 10
            )
            if invalid_ratings:
                return validation_error_response(ValidationError({
                    f"reviewResponses.{key}": ["Must be a whole number between 1 and 10."]
                    for key in invalid_ratings
                }))
            invalid_yes_no = sorted(
                key
                for key in PROGRESS_REVIEW_YES_NO_RESPONSE_IDS
                if review_responses.get(key) not in {"Yes", "No"}
            )
            if invalid_yes_no:
                return validation_error_response(ValidationError({
                    f"reviewResponses.{key}": ["Must be Yes or No."] for key in invalid_yes_no
                }))
            if review_responses.get("key_theme") not in PROGRESS_REVIEW_KEY_THEMES:
                return validation_error_response(ValidationError({
                    "reviewResponses.key_theme": ["Select a valid key theme."]
                }))
            conditional_requirements = {
                ("other_progress_issues", "Yes"): "other_progress_issues_detail",
                ("safeguarding_concerns", "Yes"): "safeguarding_concerns_detail",
                ("key_theme", "Other"): "key_theme_other",
                ("additional_learning_support", "Yes"): "additional_learning_support_detail",
                ("health_adjustments", "Yes"): "health_adjustments_detail",
                ("other_support_circumstances", "Yes"): "other_support_detail",
                ("previous_targets_achieved", "No"): "previous_targets_detail",
            }
            missing_conditional = sorted(
                detail_id
                for (answer_id, trigger_value), detail_id in conditional_requirements.items()
                if review_responses.get(answer_id) == trigger_value
                and not review_responses.get(detail_id)
            )
            if missing_conditional:
                return validation_error_response(ValidationError({
                    f"reviewResponses.{key}": ["This follow-up detail is required."]
                    for key in missing_conditional
                }))
        if completion_source == "mcr":
            invalid_yes_no = sorted(
                key
                for key in MONTHLY_COACHING_YES_NO_RESPONSE_IDS
                if review_responses.get(key) not in {"Yes", "No"}
            )
            if invalid_yes_no:
                return validation_error_response(ValidationError({
                    f"reviewResponses.{key}": ["Must be Yes or No."] for key in invalid_yes_no
                }))
            valid_agreement_values = {"Agree", "Neutral", "Disagree", "Not discussed"}
            invalid_agreements = sorted(
                key
                for key in MONTHLY_COACHING_AGREEMENT_RESPONSE_IDS
                if review_responses.get(key) not in valid_agreement_values
            )
            if invalid_agreements:
                return validation_error_response(ValidationError({
                    f"reviewResponses.{key}": ["Select a valid agreement response."]
                    for key in invalid_agreements
                }))
            if review_responses.get("mcm_previous_meeting") not in {
                "Previous Monthly Coaching Meeting",
                "No previous meeting",
            }:
                return validation_error_response(ValidationError({
                    "reviewResponses.mcm_previous_meeting": ["Select a valid previous meeting."]
                }))
            try:
                date.fromisoformat(review_responses.get("mcm_next_meeting_date", ""))
            except ValueError:
                return validation_error_response(ValidationError({
                    "reviewResponses.mcm_next_meeting_date": ["Enter a valid date in YYYY-MM-DD format."]
                }))
        outcome_key = "rag_status" if completion_source == "progress-review" else "mcm_outcome"
        if review_responses[outcome_key].lower() not in {"green", "amber", "red"}:
            return validation_error_response(ValidationError({
                f"reviewResponses.{outcome_key}": ["Must be Green, Amber or Red."]
            }))

    if action == "start" and not calendar_record_has_launch_url(record):
        return JsonResponse({"detail": "This event does not have a Teams link yet. Schedule it again first."}, status=409)
    if action == "start" and record.status != CoachCalendarEvent.STATUS_SCHEDULED:
        return JsonResponse({"detail": "Only a scheduled event can be started."}, status=409)
    if action == "start" and record.scheduled_date and record.scheduled_date > date.today():
        return JsonResponse({"detail": "Join Meeting becomes available on the scheduled day."}, status=409)
    if action == "complete" and record.status != CoachCalendarEvent.STATUS_IN_PROGRESS:
        return JsonResponse({"detail": "Start the review before completing it."}, status=409)
    if action == "sign":
        if completion_source != "progress-review":
            return JsonResponse({"detail": "Only progress reviews require a manager signature."}, status=400)
        if record.status != CoachCalendarEvent.STATUS_AWAITING_SIGNATURE:
            return JsonResponse({"detail": "This progress review is not awaiting a manager signature."}, status=409)
    if action == "start" and not record.review_instance_id:
        record.status = CoachCalendarEvent.STATUS_IN_PROGRESS
    elif action == "start":
        # Linked row: opening Teams is not evidence that anybody attended.
        # Confirmed attendance or the Review Instance manual override owns the
        # scheduled -> in-progress transition.
        pass
    elif action == "complete" and record.review_instance_id:
        # Linked row: the Curriculum-driven review_instances engine is the
        # only writable source for this review's answers/status now (see the
        # skipped legacy validation above). Delegate to the exact same domain
        # function the canonical /coach/reviews/<id>/complete endpoint calls,
        # rather than re-deriving "complete" from the legacy reviewResponses
        # shape -- there is no safe translation from the hard-coded MCM/PR
        # field ids to this review's own Curriculum-defined fields, and the
        # instance's answers are already the canonical saved state (entered
        # via "Open form" / ReviewInstanceModal, not this payload).
        instance_row = review_infrastructure_instance_rows.get_review_instance(record.review_instance_id)
        if not instance_row:
            return JsonResponse({"detail": "This review's canonical record could not be found."}, status=404)
        ok, errors = review_application_instance_lifecycle.complete_review_instance(instance_row, actor=owner_email)
        if not ok:
            detail = (errors or {}).get(
                "status",
                ["This review cannot be completed yet. Open its form to finish any unanswered required questions."],
            )[0]
            return JsonResponse({"detail": detail, "errors": errors}, status=400)
        instance_row = review_infrastructure_instance_rows.get_review_instance(instance_row["id"])
        _sync_calendar_record_to_review_instance_status(instance_row)
        record.refresh_from_db()
    elif action == "complete":
        record.status = (
            CoachCalendarEvent.STATUS_AWAITING_SIGNATURE
            if completion_source == "progress-review"
            else CoachCalendarEvent.STATUS_COMPLETED
        )
        if review_responses is not None:
            record.review_responses = review_responses
            record.review_completed_at = timezone.now()
    elif action == "sign" and record.review_instance_id:
        # Linked row: record the signature only against the canonical
        # review_instances engine, which flips the instance to Completed once
        # every signature its Curriculum template requires is present AND
        # projects that onto this calendar row inside the same transaction
        # (see _mirror_linked_calendar_after_signature). No second status write
        # here -- one canonical transition, one mirror. The legacy
        # manager_signed_at/by columns are left untouched so they never
        # disagree with review_instance_signatures for a linked row.
        instance_row = review_infrastructure_instance_rows.get_review_instance(record.review_instance_id)
        if not instance_row:
            return JsonResponse({"detail": "This review's canonical record could not be found."}, status=404)
        try:
            review_application_instance_signatures.record_review_instance_signature(
                instance_row, "advisor",
                signed_by=owner_email, signed_name=clean_text(payload.get("managerName")) or "Line Manager",
                signature="signed", actor=owner_email,
            )
        except ValueError as exc:
            return JsonResponse({"detail": str(exc)}, status=400)
        record.refresh_from_db()
    elif action == "sign":
        record.status = CoachCalendarEvent.STATUS_COMPLETED
        record.manager_signed_at = timezone.now()
        record.manager_signed_by = clean_text(payload.get("managerName")) or "Line Manager"
    elif action == "cancel":
        try:
            record, warning = cancel_reserved_calendar_event(record)
        except LearnerCalendarConflict as exc:
            return JsonResponse({"detail": str(exc)}, status=409)

    record.last_graph_sync_error = public_graph_sync_warning(warning)
    record.save()
    updated_event = overlay_calendar_record(base_event, record)
    return JsonResponse({"event": updated_event, "warning": warning})
