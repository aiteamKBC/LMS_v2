"""Review instance HTTP endpoints."""

from coach_api.auth import authenticated_coach_email
from coach_api.auth import coach_access_required
from coach_api.caseload.infrastructure.aptem_ids import resolve_effective_aptem_ids
from coach_api.caseload.infrastructure.profiles import fetch_caseload_dashboard_profiles
from coach_api.caseload.infrastructure.profiles import fetch_caseload_learner_ids
from coach_api.caseload.infrastructure.profiles import fetch_owner_active_learner_profiles
from coach_api.errors import coach_error
from coach_api.errors import request_id_for
from coach_api.meetings.application.summaries import ensure_coach_meeting_summary
from coach_api.meetings.application.summaries import openai_meeting_summary
from coach_api.meetings.application.summary_payload import COACH_MEETING_SUMMARY_TRANSCRIPT_CHARS
from coach_api.meetings.application.summary_payload import meeting_summary_transcript_excerpt
from coach_api.meetings.domain.summaries import meeting_summary_plain_text
from coach_api.meetings.domain.transcripts import uploaded_coach_meeting_transcript_text
from coach_api.meetings.infrastructure.graph_snapshot import fetch_coach_meeting_graph_snapshot
from coach_api.meetings.infrastructure.stored_snapshots import coach_meeting_transcript_selection
from coach_api.meetings.infrastructure.stored_snapshots import native_review_summary_transcript_ids
from coach_api.meetings.infrastructure.stored_snapshots import persist_coach_meeting_snapshots
from coach_api.meetings.infrastructure.stored_snapshots import stored_coach_meeting_summary
from coach_api.meetings.infrastructure.stored_snapshots import stored_coach_meeting_transcript_for_summary
from coach_api.models import CoachCalendarEvent
from coach_api.review_sources import ReviewCreationBlocked
from coach_api.review_sources import native_review_creation_policy
from coach_api.review_sources import require_native_review_creation
from coach_api.reviews.api.access import _authorized_review_instance
from coach_api.reviews.application.instances import LegacyReviewReconciliationRequiredError
from coach_api.reviews.application.instances import ReviewTemplateUnavailableError
from coach_api.reviews.application.instances import _review_instance_calendar_record
from coach_api.reviews.application.instances import ensure_review_instance_for_calendar_record
from coach_api.reviews.application.meeting_summary import REVIEW_MEETING_SUMMARY_REVIEW_TYPES
from coach_api.reviews.application.meeting_summary import _review_instance_meeting_summary_context
from coach_api.reviews.application.meeting_summary import _review_instance_meeting_summary_source
from coach_api.reviews.infrastructure.templates import resolve_curriculum_programme_id
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.values import clean_email
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.application.generated import find_generated_timetable_event
from coach_api.validation import ObjectValidator
from coach_api.validation import ValidationError
from coach_api.validation import validation_error_response
from curriculum_api.catalogue.domain.values import parse_int
from datetime import date
from datetime import datetime
from django.db import DatabaseError
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET
from django.views.decorators.http import require_POST
import curriculum_api.review_management.application.instance_creation as review_application_instance_creation
import curriculum_api.review_management.application.instance_definitions as review_application_instance_definitions
import curriculum_api.review_management.application.instance_lifecycle as review_application_instance_lifecycle
import curriculum_api.review_management.application.learner_occurrences as review_application_learner_occurrences
import curriculum_api.review_management.domain.instance_definitions as review_domain_instance_definitions
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
import curriculum_api.review_management.domain.occurrence_identity as review_domain_occurrence_identity
import curriculum_api.review_management.infrastructure.instance_rows as review_infrastructure_instance_rows
import curriculum_api.review_management.infrastructure.template_rows as review_infrastructure_template_rows


@coach_access_required
def coach_aptem_review_reconciliation_preview(request, learner_id):
    """Inspect one owned Aptem learner without creating an instance or booking."""
    from coach_api.aptem_review_reconciliation import build_aptem_review_reconciliation_preview

    if request.method != "GET":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    owner_email = authenticated_coach_email(request)
    learner = next(
        (row for row in fetch_owner_active_learner_profiles(owner_email) if row.id == learner_id),
        None,
    )
    if learner is None:
        return JsonResponse({"detail": "Learner not found in your caseload."}, status=404)
    aptem_ids, conflicts = resolve_effective_aptem_ids([learner])
    if learner_id in conflicts:
        return JsonResponse({"detail": "Aptem learner identity is conflicting."}, status=409)
    if learner_id not in aptem_ids:
        return JsonResponse({"detail": "This learner has no Aptem review identity."}, status=404)
    learner.effective_aptem_id = aptem_ids[learner_id]
    try:
        preview = build_aptem_review_reconciliation_preview(learner, owner_email)
    except (DatabaseError, RuntimeError):
        logger.exception("Aptem review reconciliation preview unavailable for learner %s", learner_id)
        return JsonResponse({"detail": "Review reconciliation preview is unavailable."}, status=503)
    return JsonResponse(preview)


@coach_access_required
def coach_review_learner_addition_templates(request):
    """Enabled Review templates a coach may add a learner-specific Review
    from, scoped to ONE learner's own programme.

    GET /coach/reviews/learner-additions/templates?learnerId=<id>

    Read-only, so the super-admin view-as default (safe for GET) already
    covers it -- no coach_view_as_safe marker needed. Never returns a
    disabled template or one from a different programme: the coach's
    eventual POST is independently re-validated against this exact same
    resolution, never trusting whatever the frontend last rendered.
    """
    import curriculum_api.review_management.infrastructure.type_rows as review_infrastructure_type_rows

    if request.method != "GET":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    owner_email = authenticated_coach_email(request)
    learner_id = parse_int(request.GET.get("learnerId"), 0)
    if not learner_id:
        return JsonResponse({"detail": "learnerId is required."}, status=400)

    # Same caseload resolution every other coach endpoint uses (see
    # collect_generated_timetable) -- a learner not in this coach's active
    # caseload is refused exactly like any other coach route would refuse it.
    learner = next(
        (row for row in fetch_owner_active_learner_profiles(owner_email) if row.id == learner_id), None,
    )
    if learner is None:
        return JsonResponse({"detail": "Learner not found in your caseload."}, status=404)

    policy = native_review_creation_policy(learner)
    if not policy["canAddReview"]:
        return JsonResponse({"learnerId": learner_id, "programmeId": None, "templates": [], **policy})

    programme_id = resolve_curriculum_programme_id(learner.programme)
    if not programme_id:
        return JsonResponse({"learnerId": learner_id, "programmeId": None, "templates": [], **policy})

    type_index = review_infrastructure_type_rows.review_type_index()
    templates = []
    for template_row in review_application_learner_occurrences.list_enabled_review_templates(programme_id):
        type_row = type_index.get(clean_text(template_row.get("review_type_id")))
        templates.append({
            "id": template_row.get("id"),
            "name": clean_text(template_row.get("name")),
            "reviewTypeId": clean_text(template_row.get("review_type_id")) or None,
            "reviewTypeCode": clean_text((type_row or {}).get("code")) or None,
            "reviewTypeName": clean_text((type_row or {}).get("name")) or None,
        })
    return JsonResponse({"learnerId": learner_id, "programmeId": programme_id, "templates": templates, **policy})


@coach_access_required
def coach_review_learner_additions_create(request):
    """Create a learner-specific additional Review -- the ONLY way a
    coach-initiated single-learner Review occurrence is created (see
    curriculum_api.review_instances.create_learner_review_addition). Never
    creates a standalone CoachCalendarEvent, never leaves
    review_template_id/review_instance_id blank, never creates a Teams
    meeting -- this endpoint only produces a not-scheduled canonical
    occurrence. Scheduling it (and the Teams meeting) is a separate,
    existing action: POST the returned eventKey to
    coach/timetable/events/schedule, exactly as any other generated Review
    occurrence is scheduled.

    POST /coach/reviews/learner-additions
    {
      "learnerId": 669, "reviewTemplateId": "REV-123",
      "targetDate": "2026-10-30",
      "reasonCode": "additional-coaching", "reason": "..."
    }

    A repeated identical request (same learner + template + targetDate)
    returns the SAME addition/occurrence -- see
    create_learner_review_addition's own idempotent get-or-create.
    """
    import curriculum_api.review_management.infrastructure.type_rows as review_infrastructure_type_rows

    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    # Super-admin view-as is read-only by default (see coach_access_required)
    # -- deliberately NOT overridden here. Creating a Review on a coach's
    # behalf is a write with the same audit-trail concern every other
    # coach_view_as-gated write already has.
    try:
        payload = parse_json_body(request)
        owner_email = authenticated_coach_email(request)
        validator = ObjectValidator(payload)
        learner_id = validator.integer("learnerId", required=True, minimum=1)
        review_template_id = validator.text("reviewTemplateId", required=True, max_length=128)
        target_date = validator.iso_date("targetDate", required=True)
        reason_code = validator.text("reasonCode", required=False, max_length=64, default="")
        reason = validator.text("reason", required=False, max_length=1000, default="")
        validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)

    if reason_code and reason_code not in review_domain_instance_rules.LEARNER_REVIEW_ADDITION_REASON_CODES:
        return JsonResponse({"detail": "Unrecognised reasonCode."}, status=400)

    learner = next(
        (row for row in fetch_owner_active_learner_profiles(owner_email) if row.id == learner_id), None,
    )
    if learner is None:
        return JsonResponse({"detail": "Learner not found in your caseload."}, status=404)

    policy = native_review_creation_policy(learner)
    if not policy["canAddReview"]:
        return JsonResponse(policy, status=409)

    programme_id = resolve_curriculum_programme_id(learner.programme)
    if not programme_id:
        return JsonResponse({"detail": "This learner has no Curriculum programme mapping."}, status=422)

    # The backend independently re-resolves the template from the learner's
    # OWN programme -- a coach can never submit a review_template_id that
    # belongs to a different programme, regardless of what the frontend sent.
    template_row = None
    for candidate in review_application_learner_occurrences.list_enabled_review_templates(programme_id):
        if candidate.get("id") == review_template_id:
            template_row = candidate
            break
    if template_row is None:
        return JsonResponse(
            {"detail": "That Review template is not enabled for this learner's programme."}, status=404,
        )

    try:
        addition = review_application_instance_creation.create_learner_review_addition(
            review_template_id=review_template_id,
            programme_id=programme_id,
            learner_id=learner_id,
            target_date=target_date,
            reason_code=reason_code,
            reason=reason,
            actor=owner_email or "coach",
        )
        occurrence_ref = f"{review_domain_instance_rules.OCCURRENCE_SOURCE_MANUAL}:{addition['id']}"
        instance = review_application_instance_creation.ensure_review_instance(
            template_row,
            learner_id=learner_id,
            learner_kind="",
            programme_id=programme_id,
            occurrence_number=None,
            target_date=target_date,
            coach_email=owner_email,
            actor=owner_email or "coach",
            occurrence_source=review_domain_instance_rules.OCCURRENCE_SOURCE_MANUAL,
            occurrence_ref=occurrence_ref,
        )
    except ReviewCreationBlocked as exc:
        return JsonResponse(exc.policy, status=409)
    event_key = review_domain_occurrence_identity.review_calendar_event_key_manual(
        learner_id, review_template_id, addition["id"],
    )
    type_row = review_infrastructure_type_rows.review_type_index().get(clean_text(template_row.get("review_type_id")))
    return JsonResponse({
        "additionId": addition["id"],
        "eventKey": event_key,
        "reviewInstanceId": instance.get("id"),
        "reviewTemplateId": review_template_id,
        "reviewName": clean_text(template_row.get("name")),
        "reviewTypeCode": clean_text((type_row or {}).get("code")) or None,
        "occurrenceRef": occurrence_ref,
        "targetDate": target_date.isoformat(),
        "status": instance.get("status"),
    }, status=201)


@coach_access_required
@require_POST
def coach_review_outlook_reconcile(request):
    """Check this coach's future Review reservations before showing a date's slots."""
    owner_email = authenticated_coach_email(request).strip().casefold()
    try:
        payload = parse_json_body(request)
        validator = ObjectValidator(payload)
        day = validator.iso_date("date", required=True)
        validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)
    from coach_api.outlook_review_reconciliation import (
        OutlookReconciliationUnavailable, reconcile_owner_day,
    )

    def unverified(message: str) -> JsonResponse:
        """Report an unfinished check in the body instead of as a 5xx.

        The caller still refuses to show slots while this flag is set, so the
        check stays fail-closed. A 503 was counted as a server error by the
        load balancer, which failed the post-deploy error watch even when the
        release itself was healthy.
        """
        body = {"released": 0, "releasedEventKeys": [], "needsReview": 0,
                "unverified": True, "error": "AVAILABILITY_UNAVAILABLE",
                "message": message, "request_id": request_id_for(request)}
        response = JsonResponse(body)
        response["Cache-Control"] = "private, no-store"
        return response

    try:
        allowed = fetch_caseload_learner_ids(owner_email)
        result = reconcile_owner_day(owner_email, day, allowed_learner_ids=allowed)
    except OutlookReconciliationUnavailable as exc:
        logger.warning("coach_review_outlook_reconciliation_unavailable: %s", exc)
        return unverified(str(exc))
    except Exception:
        logger.exception("coach_review_outlook_reconciliation_failed")
        return unverified("Could not verify the Review bookings with Outlook. Retry.")
    response = JsonResponse(result)
    response["Cache-Control"] = "private, no-store"
    return response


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


@coach_access_required
def coach_review_instance_previous(request, instance_id):
    """Return the immediately preceding occurrence for this coach's Review.

    This is deliberately a stored-only, read-only context endpoint.  It uses
    the Curriculum identity (template + learner + occurrence number), so an
    MCM #3 can only resolve to that learner's MCM #2 and a Progress Review #2
    can only resolve to that learner's Progress Review #1.  It never contacts
    Microsoft Graph or an AI provider while loading the form.
    """
    if request.method != "GET":
        return JsonResponse({"detail": "Method not allowed."}, status=405)

    if instance_id.startswith("imported-review:"):
        from coach_api.migrated_previous import previous_review
        return previous_review(authenticated_coach_email(request), instance_id)

    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error

    current_occurrence = instance_row.get("occurrence_number")
    try:
        current_occurrence = int(current_occurrence)
    except (TypeError, ValueError):
        current_occurrence = None

    unavailable = {
        "available": False,
        "reason": "There is no previous occurrence for this Review.",
        "instance": None,
        "review": None,
        "summaryText": "",
        "transcriptText": "",
        "transcriptAvailable": False,
        "transcriptTruncated": False,
    }
    if current_occurrence is None or current_occurrence <= 1:
        return JsonResponse(unavailable)

    previous = review_infrastructure_instance_rows.find_review_instance(
        instance_row.get("review_template_id"),
        instance_row.get("learner_id"),
        current_occurrence - 1,
    )
    if not previous:
        unavailable["reason"] = "The previous occurrence has not been created yet."
        return JsonResponse(unavailable)

    # A coach may read the prior occurrence only when it belongs to the same
    # assigned coach.  The identity lookup above prevents cross-template or
    # cross-learner leakage; this ownership check also protects coach changes
    # and historical rows with a different owner.
    if clean_email(previous.get("coach_email")) != clean_email(instance_row.get("coach_email")):
        unavailable["reason"] = "The previous occurrence is not assigned to this coach."
        return JsonResponse(unavailable)
    if previous.get("status") in {
        review_domain_instance_rules.STATUS_NOT_SCHEDULED,
        review_domain_instance_rules.STATUS_SCHEDULED,
    }:
        unavailable["reason"] = "The previous occurrence has not started yet."
        return JsonResponse(unavailable)

    previous_definition = review_application_instance_definitions.review_instance_form_definition(previous)
    record = _review_instance_calendar_record(previous)

    summary_text = ""
    # The formal mapped Meeting Summary answer is the source of truth.  This
    # lets an MCM show a coach-edited summary rather than only the generated
    # artifact.
    summary_field = review_domain_instance_definitions.meeting_summary_field(previous_definition)
    if not summary_text and summary_field:
        value = summary_field.get("answer")
        if isinstance(value, str):
            summary_text = value.strip()

    # Older instances may have a stored AI artifact but no formal answer yet;
    # use it as a read-only fallback in that case.
    if not summary_text and record:
        stored_summary = stored_coach_meeting_summary(record)
        if stored_summary and clean_text(stored_summary.get("status")) in {"ready", "edited"}:
            summary_text = meeting_summary_plain_text(stored_summary.get("summary") or {})

    transcript_text = ""
    if record:
        stored_transcript = stored_coach_meeting_transcript_for_summary(record)
        if stored_transcript:
            transcript_text = clean_text(stored_transcript.get("text"))
    transcript_truncated = len(transcript_text) > COACH_MEETING_SUMMARY_TRANSCRIPT_CHARS
    if transcript_truncated:
        transcript_text = transcript_text[:COACH_MEETING_SUMMARY_TRANSCRIPT_CHARS]

    def iso_value(value):
        if isinstance(value, (datetime, date)):
            return value.isoformat()
        return clean_text(value) or None

    return JsonResponse({
        "available": True,
        "reason": "",
        "instance": {
            "id": previous.get("id"),
            "occurrenceNumber": previous.get("occurrence_number"),
            "targetDate": iso_value(previous.get("target_date")) or "",
            "completedAt": iso_value(previous.get("completed_at")),
            "status": previous.get("status"),
        },
        "review": {
            "name": previous_definition.get("template", {}).get("name") or "Review",
            "reviewTypeCode": previous_definition.get("template", {}).get("reviewTypeCode"),
            "reviewTemplateId": previous.get("review_template_id"),
        },
        "summaryText": summary_text,
        "transcriptText": transcript_text,
        "transcriptAvailable": bool(transcript_text),
        "transcriptTruncated": transcript_truncated,
    })


@coach_access_required
def coach_review_instance_meeting_summary(request, instance_id):
    """Explicitly acquire/generate the AI suggestion for one mapped MCM/PR.

    Passive Review reads use ``_review_instance_meeting_summary_source`` and
    never reach Graph/OpenAI. This POST reuses the same snapshot persistence,
    transcript extraction and repaired generation pipeline as Check Teams, or
    accepts one explicit .vtt fallback upload without creating a Teams
    artifact. It never writes the formal Review answer.

    The two routes differ in what they require. Generating from Teams needs a
    linked meeting, because the transcript is fetched from it. An uploaded
    .vtt does not: the coach already has the transcript, and a meeting that
    ran outside Teams is the reason the upload exists. Only the Teams route
    stores its result; an uploaded recap is returned for the coach to review
    and save as the Review answer, and is never recorded as a Teams artifact.
    """
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)

    def summary_error(*, code: str, detail: str, status: int):
        """Return actionable public diagnostics without exposing provider errors."""
        return JsonResponse({
            "detail": detail,
            "code": code,
            "request_id": request_id_for(request),
        }, status=status)

    from coach_api.meeting_summary_context import build_review_context, context_fingerprint, request_answers

    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error
    definition = review_application_instance_definitions.review_instance_form_definition(instance_row)
    if definition.get("template", {}).get("reviewTypeCode") not in REVIEW_MEETING_SUMMARY_REVIEW_TYPES:
        return JsonResponse({"detail": "Meeting Summary generation is only available on a Monthly Coaching Meeting or Progress Review."}, status=404)
    field = review_domain_instance_definitions.meeting_summary_field(definition)
    if not field:
        return JsonResponse({
            "detail": "This Review Instance has no explicitly mapped Meeting Summary field. Enter the summary manually.",
        }, status=409)
    if instance_row.get("status") in {
        review_domain_instance_rules.STATUS_AWAITING_SIGNATURE,
        review_domain_instance_rules.STATUS_COMPLETED,
    }:
        return JsonResponse({"detail": "This Review has already been submitted and its answers are read-only."}, status=409)

    record = _review_instance_calendar_record(instance_row)
    try:
        review_context = build_review_context(definition, request_answers(request))
    except ValueError as exc:
        return summary_error(code='invalid_summary_context', detail=str(exc), status=400)

    uploaded_transcript = request.FILES.get("transcript")
    if uploaded_transcript is not None:
        # The upload is the documented route for a meeting that did NOT happen
        # in Teams, so it deliberately runs before the linked-meeting check
        # below. Requiring that link made the fallback unreachable in exactly
        # the case it exists for. Nothing here contacts Graph or writes a Teams
        # artifact; a calendar row, when one exists, only labels the prompt.
        context = record or _review_instance_meeting_summary_context(instance_row)
        try:
            transcript_text = uploaded_coach_meeting_transcript_text(uploaded_transcript)
        except ValueError as exc:
            return summary_error(code="invalid_transcript_upload", detail=str(exc), status=400)
        try:
            summary, _model = openai_meeting_summary(context, transcript_text, review_context=review_context)
        except Exception:  # noqa: BLE001 - never expose provider details
            logger.exception(
                "Unable to generate coach meeting summary from uploaded transcript for review instance %s",
                instance_row.get("id"),
            )
            return summary_error(
                code="meeting_summary_ai_failed",
                detail=(
                    "The transcript was accepted, but the AI Meeting Summary could not be generated. "
                    "Check the OpenAI API key, model access, quota, or server connection, then try again. "
                    "Your current Review answer has not been changed."
                ),
                status=502,
            )
        # Empty unless something qualifies THIS result, matching what
        # _review_instance_meeting_summary_source sends for a clean read. The
        # client supplies its own wording for the ordinary case and shows a
        # message here as a caveat, so a silent partial recap is the one thing
        # that must not happen.
        message = ""
        if meeting_summary_transcript_excerpt(transcript_text)[1]:
            message = (
                "The uploaded transcript was longer than this summary can cover, so only its "
                "earlier part was used. Check the rest of the meeting yourself and add anything "
                "the summary is missing."
            )
        return JsonResponse({
            "meetingSummarySource": {
                "fieldId": field.get("id"),
                "status": "ready",
                "summaryText": meeting_summary_plain_text(summary),
                "generatedAt": timezone.now().isoformat(),
                "editedAt": None,
                "message": message,
            }
        })

    if not record:
        return summary_error(
            code="meeting_summary_meeting_not_linked",
            detail="This Review is not linked to a scheduled Teams meeting. Upload the meeting transcript as a .vtt file, or enter the summary manually.",
            status=409,
        )

    # A valid stored artifact is idempotent. In particular, a coach-edited AI
    # artifact must never be replaced simply because this button was pressed.
    existing = stored_coach_meeting_summary(record)
    if existing and (clean_text(existing.get('status')) == 'edited' or (
            clean_text(existing.get('status')) == 'ready'
            and existing.get('contextFingerprint') == context_fingerprint(review_context))):
        return JsonResponse({"meetingSummarySource": _review_instance_meeting_summary_source(instance_row, definition)})

    # A verified saved transcript can be re-analysed with changed form answers
    # without fetching Teams again. This reader already scopes it to the booking.
    summary_transcript = stored_coach_meeting_transcript_for_summary(record)
    if not summary_transcript:
        snapshot, error_payload, status_code = fetch_coach_meeting_graph_snapshot(record)
        if error_payload:
            return JsonResponse({
                **error_payload,
                "code": error_payload.get("code") or "teams_source_unavailable",
                "request_id": request_id_for(request),
            }, status=status_code)
        persist_coach_meeting_snapshots(
            record,
            artifacts=snapshot["artifacts"],
            attendance_reports=snapshot["attendanceReports"],
            attendance_tracker=snapshot["attendanceTracker"],
        )
        summary_transcript = stored_coach_meeting_transcript_for_summary(record)
    if not summary_transcript:
        selection = coach_meeting_transcript_selection(record)
        if selection['code'] == 'TRANSCRIPT_SESSION_AMBIGUOUS':
            return summary_error(code=selection['code'],
                detail='The transcript cannot be matched to one booked session. Your current Review answer has not been changed.', status=409)
        # This is the moment the .vtt upload exists for, so it says so: Teams
        # holds no transcript for a meeting that was moved, not recorded, or
        # still processing, and the coach usually has the file already.
        return summary_error(
            code="teams_transcript_unavailable",
            detail=(
                "The Teams meeting was reached, but no transcript is available yet. "
                "Wait for Teams transcription to finish, upload the .vtt transcript, or enter the summary manually. "
                "Your current Review answer has not been changed."
            ),
            status=409,
        )

    if (len(summary_transcript['text']) > COACH_MEETING_SUMMARY_TRANSCRIPT_CHARS
            and native_review_summary_transcript_ids(record) is not None):
        return summary_error(
            code="teams_transcript_too_long",
            detail="The combined Teams transcripts are too long to analyse together. Your Review answer has not been changed.",
            status=409,
        )

    generated = ensure_coach_meeting_summary(record, retry_failed=True, review_context=review_context)
    if not generated:
        return summary_error(
            code="meeting_summary_storage_unavailable",
            detail=(
                "The Teams transcript was found, but the generated summary could not be saved. "
                "Check the server logs and try again. Your current Review answer has not been changed."
            ),
            status=502,
        )
    if clean_text(generated.get("status")) == "failed":
        return summary_error(
            code="meeting_summary_ai_failed",
            detail=(
                "The Teams transcript was found, but the AI Meeting Summary could not be generated. "
                "Check the OpenAI API key, model access, quota, or server connection, then try again. "
                "Your current Review answer has not been changed."
            ),
            status=502,
        )
    return JsonResponse({"meetingSummarySource": _review_instance_meeting_summary_source(instance_row, definition)})


@coach_access_required
@require_GET
def coach_automatic_review_session(request, instance_id):
    """Return the coach's saved Teams draft and evidence status for this review."""
    from coach_api.calendar_booking.application.reservations import _owned_migrated_overlay
    from coach_api.migrated_completion_views import _coach_review
    from coach_api.automatic_review_sessions import eligible_bookings, session_for_coach
    from coach_api.bound_actual_session import BoundSessionConflict
    from coach_api.review_sources import booking_for_overlay, ReviewIdentityConflict

    try:
        if instance_id.startswith('imported-review:'):
            owner, definition = _coach_review(request, instance_id, pdf_only=True)
            overlay = _owned_migrated_overlay(owner, definition) if definition else None
            if not overlay:
                return JsonResponse({'detail': 'Review not found.'}, status=404)
            record = booking_for_overlay(overlay)
        else:
            instance, error = _authorized_review_instance(request, instance_id)
            if error is not None:
                return error
            record = _review_instance_calendar_record(instance)
        if record:
            record = eligible_bookings().filter(
                pk=record.pk, owner_email__iexact=authenticated_coach_email(request)).first()
        session = session_for_coach(record, instance_id) if record else None
    except (ReviewIdentityConflict, BoundSessionConflict):
        return JsonResponse({'detail': 'This review booking could not be verified.'}, status=409)
    response = JsonResponse({'session': session})
    response['Cache-Control'] = 'private, no-store'
    return response
