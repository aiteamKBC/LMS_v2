"""Generate from this PR's linked Teams transcript, reusing saved Quality text."""
import json

from django.db import DatabaseError, transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from coach_api.auth import coach_access_required
from coach_api.migrated_completion_views import _coach_review
from coach_api.migrated_summary_binding import check_answer_version
from coach_api.migrated_reopening import check_revision
from coach_api.migrated_summary_attempts import claim, release
from coach_api.migrated_summary_upload import _generate_upload, _identity, _can_generate, _binding_error
from coach_api.migrated_template_sync import snapshot_fingerprint
from coach_api.meeting_summary_context import build_review_context, request_answers
from coach_api.progress_review_completion import can_add_summary, assert_signed_content
from coach_api.review_quality_transcripts import linked_transcript, verify_suggestion


@coach_access_required
@csrf_protect
@require_POST
def migrated_review_teams_summary(request, review_id):
    from coach_api.calendar_booking.application.reservations import _owned_migrated_overlay
    from coach_api.meetings.domain.summaries import MeetingSummaryContext
    from coach_api.meetings.application.summary_payload import meeting_summary_transcript_excerpt

    owner, definition = _coach_review(request, review_id)
    account = request.login_account
    if account.role != 'staff' or (account.email or '').strip().casefold() != owner:
        return JsonResponse({'detail': 'Only the assigned coach can generate this summary.'}, status=403)
    overlay = _owned_migrated_overlay(owner, definition) if definition else None
    if not overlay:
        return JsonResponse({'detail': 'Progress Review not found.'}, status=404)
    if (not _can_generate(overlay) or (definition.get('readOnly') and not can_add_summary(overlay))
            or definition.get('previewOnly') or (definition.get('templateSync') or {}).get('status') == 'conflict'
            or definition.get('template', {}).get('reviewTypeCode') != 'aptem_progress_review'):
        return JsonResponse({'detail': 'Meeting Summary is read-only at this review stage.'}, status=409)
    error = _binding_error(overlay)
    if error:
        return JsonResponse({'detail': error, 'code': 'INVALID_SUMMARY_BINDING'}, status=409)
    try:
        payload = json.loads(request.body or b'{}')
        if (not isinstance(payload, dict)
                or set(payload) - {'generateSummary', 'answerVersion', 'reviewRevision', 'reviewAnswers'}
                or payload.get('generateSummary') is not True):
            raise ValueError('Invalid summary generation options.')
        check_answer_version(overlay, payload)
        check_revision(overlay, payload)
        if can_add_summary(overlay):
            assert_signed_content(overlay)
        context = MeetingSummaryContext(event_type='progress-review', learner_name=definition.get('learnerName', ''),
            owner_name=getattr(account, 'display_name', ''),
            review_context=build_review_context(definition, request_answers(request, payload)))
        result = linked_transcript(overlay)
        if result is None:
            # Same explicit Generate action; keep the established verified Graph
            # path when this booked occurrence has no saved Quality source.
            from coach_api.migrated_intelligence_views import migrated_review_check_session
            return migrated_review_check_session(request, review_id)
        text, provenance = result
        provenance.update(generatedBy=owner, transcriptTruncated=meeting_summary_transcript_excerpt(text)[1])
        fingerprint = snapshot_fingerprint(overlay.template_snapshot)

        def revalidate(locked):
            check_answer_version(locked, payload)
            check_revision(locked, payload)
            if can_add_summary(locked):
                assert_signed_content(locked)
            if not verify_suggestion(locked, provenance):
                raise ValueError('The meeting association or transcript changed during generation. Retry; your saved answer is unchanged.')

        with transaction.atomic():
            locked = _owned_migrated_overlay(owner, definition, lock=True)
            if not locked or _identity(locked) != _identity(overlay) or not _can_generate(locked):
                raise ValueError('Review ownership or status changed. Refresh the review.')
            if snapshot_fingerprint(locked.template_snapshot) != fingerprint:
                raise ValueError('The review template changed. Refresh the review.')
            revalidate(locked)
            # Keep the exact source for future Generate actions, without
            # creating a calendar appointment or modifying any invitations.
            locked.meeting_intelligence = {**(locked.meeting_intelligence or {}),
                                           'qualityMeeting': provenance['qualityMeeting']}
            token = claim(locked)
        try:
            return _generate_upload(request, review_id, overlay, owner, context, text, provenance,
                                    fingerprint, token, revalidate=revalidate)
        finally:
            release(overlay.pk, owner, token)
    except (ValueError, UnicodeDecodeError) as exc:
        return JsonResponse({'detail': str(exc)}, status=409)
    except DatabaseError:
        return JsonResponse({'detail': 'The linked meeting transcript could not be read. Your saved answer is unchanged.'}, status=503)
