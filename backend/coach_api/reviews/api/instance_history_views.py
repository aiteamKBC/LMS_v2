"""Review context HTTP endpoints for one instance: the immediately preceding stored
occurrence, the explicit AI meeting-summary acquisition, and the coach's saved automatic
Teams session draft and evidence status.
"""
from datetime import date, datetime

import curriculum_api.review_management.application.instance_definitions as review_application_instance_definitions
import curriculum_api.review_management.domain.instance_definitions as review_domain_instance_definitions
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
import curriculum_api.review_management.infrastructure.instance_rows as review_infrastructure_instance_rows
from coach_api.auth import authenticated_coach_email, coach_access_required
from coach_api.errors import request_id_for
from coach_api.meetings.application.summaries import (
    ensure_coach_meeting_summary,
    openai_meeting_summary,
)
from coach_api.meetings.application.summary_payload import (
    COACH_MEETING_SUMMARY_TRANSCRIPT_CHARS,
    meeting_summary_transcript_excerpt,
)
from coach_api.meetings.domain.summaries import meeting_summary_plain_text
from coach_api.meetings.domain.transcripts import uploaded_coach_meeting_transcript_text
from coach_api.meetings.infrastructure.graph_snapshot import fetch_coach_meeting_graph_snapshot
from coach_api.meetings.infrastructure.stored_snapshots import (
    coach_meeting_transcript_selection,
    native_review_summary_transcript_ids,
    persist_coach_meeting_snapshots,
    stored_coach_meeting_summary,
    stored_coach_meeting_transcript_for_summary,
)
from coach_api.reviews.api.access import _authorized_review_instance
from coach_api.reviews.application.instances import _review_instance_calendar_record
from coach_api.reviews.application.meeting_summary import (
    REVIEW_MEETING_SUMMARY_REVIEW_TYPES,
    _review_instance_meeting_summary_context,
    _review_instance_meeting_summary_source,
)
from coach_api.shared.domain.values import clean_email, clean_text
from coach_api.shared.infrastructure.log import logger
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET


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
