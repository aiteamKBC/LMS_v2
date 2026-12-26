"""The coach-owned Aptem review overlay and its synced Teams booking, and the checks that
it may still be written: ownership, booking status, review stage, summary binding and an
unchanged basis under lock.
"""

from coach_api.migrated_completion_views import _coach_review
from coach_api.migrated_reviews import SCHEDULED_WORK_STATUSES
from coach_api.migrated_summary_binding import binding_state
from coach_api.migrated_template_sync import snapshot_fingerprint
from coach_api.models import CoachCalendarEvent

from django.http import JsonResponse


def _association(request, review_id, *, lock=False):
    from coach_api.calendar_booking.application.reservations import _owned_migrated_overlay
    from coach_api.review_sources import booking_for_overlay, ReviewIdentityConflict

    owner, definition = _coach_review(request, review_id)
    if not definition:
        return None, None, None
    overlay = None
    try:
        overlay = _owned_migrated_overlay(owner, definition, **({'lock': True, 'lock_calendar': True} if lock else {}))
        if not overlay:
            return None, None, None
        record = booking_for_overlay(overlay, lock=lock)
    except ReviewIdentityConflict:
        return overlay, None, definition
    family = definition["template"]["reviewTypeCode"]
    if family not in {"aptem_mcm", "aptem_progress_review"} or not record or (
        record.owner_email.casefold() != owner
        or record.event_type != ("mcr" if family == "aptem_mcm" else "progress-review")
        or not record.graph_event_id
        or record.sync_state != CoachCalendarEvent.SYNC_SYNCED
    ):
        return overlay, None, definition
    return overlay, record, definition


def _check_basis(overlay, record):
    return (
        tuple(getattr(overlay, name, None) for name in ('pk', 'owner_email', 'learner_id', 'source_review_id', 'event_key')),
        tuple(getattr(record, name, None) for name in ('pk', 'event_key', 'owner_email', 'learner_id', 'graph_event_id',
                                                      'event_type', 'status', 'scheduled_date', 'scheduled_time', 'duration_minutes',
                                                      'meeting_link', 'graph_organizer_email')),
        snapshot_fingerprint(overlay.template_snapshot),
    )


def _check_writable(overlay, record, definition, *, allow_submitted_evidence=False):
    if not overlay or not record:
        return JsonResponse({'detail': 'Review ownership or meeting association changed. Reload the review.', 'code': 'MEETING_NOT_FOUND'}, status=409)
    from coach_api.progress_review_completion import can_add_summary
    preparing_addendum = can_add_summary(overlay)
    submitted = preparing_addendum or (allow_submitted_evidence and overlay.status in {'awaiting-signature', 'completed'})
    if submitted and (record.status not in SCHEDULED_WORK_STATUSES | {'awaiting-signature', 'completed'}
                      or not definition.get('migratedForm')
                      or definition.get('instance', {}).get('status') != overlay.status):
        return JsonResponse({'detail': 'The submitted review and its booking do not match. Reload the review.',
                             'code': 'BOOKING_CONFLICT'}, status=409)
    if record.status not in SCHEDULED_WORK_STATUSES and not submitted:
        return JsonResponse({'detail': 'This booking is not eligible for a session check. Reload the review.',
                             'code': 'MEETING_NOT_FOUND'}, status=409)
    if ((overlay.status not in SCHEDULED_WORK_STATUSES and not submitted)
            or (definition.get('readOnly') and not submitted) or definition.get('previewOnly')
            or (definition.get('templateSync') or {}).get('status') == 'conflict'):
        return JsonResponse({'detail': 'Meeting intelligence is read-only at this review stage.'}, status=409)
    binding = binding_state(overlay)
    if binding.get('status') == 'invalid-binding' and (not submitted or preparing_addendum):
        return JsonResponse({'detail': binding['message'], 'code': 'INVALID_SUMMARY_BINDING'}, status=409)
    return None


def _checked_lock(request, review_id, basis, *, allow_submitted_evidence=False):
    overlay, record, definition = _association(request, review_id, lock=True)
    error = _check_writable(overlay, record, definition or {},
                            allow_submitted_evidence=allow_submitted_evidence)
    if error is None:
        current = _check_basis(overlay, record)
        if current[2] != basis[2]:
            error = JsonResponse({'detail': 'The review template changed during generation. Reopen the review. Your saved answers are unchanged.',
                                  'code': 'template_sync_changed'}, status=409)
        elif current[:2] != basis[:2]:
            error = JsonResponse({'detail': 'Review ownership or meeting association changed during Check Session.', 'code': 'BOOKING_CONFLICT'}, status=409)
    return overlay, record, error
