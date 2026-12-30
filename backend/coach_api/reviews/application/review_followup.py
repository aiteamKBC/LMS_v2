"""Explicit continuation of one past MCM; the original meeting is immutable.

This is not an automatic caseload handover or permission to operate the former
coach's Teams meeting. Only the review's local answers/lifecycle/signatures move.
"""
import hashlib
import json

from django.db import connections, transaction
from django.utils import timezone

from learner_api.models import LearnerProfile
from coach_api.models import CoachCalendarEvent, ImportedReviewInstance


def booking_fingerprint(record):
    fields = ('pk', 'owner_coach_id', 'learner_profile_id', 'event_key', 'event_type',
              'review_instance_id', 'review_template_id', 'graph_event_id',
              'graph_organizer_email', 'meeting_link', 'graph_web_link',
              'scheduled_date', 'scheduled_time', 'duration_minutes')
    value = {key: getattr(record, key, None) for key in fields}
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def follows_booking(overlay, record):
    """Pure, exact association check; never infer authority from an email match."""
    saved = getattr(overlay, 'followup', None)
    if not isinstance(saved, dict) or not saved or not record:
        return False
    return bool(
        saved.get('version') == 1
        and saved.get('calendarId') == record.pk
        and saved.get('sourceReviewId') == overlay.source_review_id
        and saved.get('learnerId') == overlay.learner_profile_id == record.learner_profile_id
        and saved.get('assignedCoachId') == overlay.owner_coach_id
        and saved.get('originalCoachId') == record.owner_coach_id
        and overlay.owner_coach_id != record.owner_coach_id
        and overlay.event_key == record.event_key
        and record.event_type == 'mcr'
        and not record.review_instance_id and not record.review_template_id
        and saved.get('bookingFingerprint') == booking_fingerprint(record)
    )


def _same_database():
    configs = [connections[alias].settings_dict for alias in ('default', 'enrolment')]
    keys = ('ENGINE', 'HOST', 'NAME', 'USER', 'OPTIONS')
    return bool(configs[0].get('ENGINE') == 'django.db.backends.postgresql'
                and configs[0].get('HOST') and configs[0].get('NAME')
                and all(configs[0].get(key) == configs[1].get(key) for key in keys)
                and str(configs[0].get('PORT') or '5432') == str(configs[1].get('PORT') or '5432'))


def _source_review(source_review_id, learner_id):
    with connections['default'].cursor() as cursor:
        cursor.execute('''SELECT aptem_review_id, status, completed_date FROM "Learner".reviews
                          WHERE id = %s AND learner_id = %s FOR SHARE''', [source_review_id, learner_id])
        return cursor.fetchone()


def refresh_followup(overlay):
    """Refresh only the affected coach after a real review write."""
    from coach_api.dashboard_signals import _enqueue_after_commit
    _enqueue_after_commit(overlay.owner_email, using='default', reason='review-followup')


def transfer_followup(*, learner_id, source_review_id, calendar_id, coach_id, actor, reason, apply=False):
    """One explicit ID set, one transaction, no provider calls or discovery.

Preview validates without initializing a form. Applying requires a verified
shared database because the source and canonical assignment use another alias.
Existing foreign working copies/signatures need their own reviewed handover.
"""
    from coach_api.calendar_booking.application.reservations import lock_learner_calendar
    from coach_api.reviews.application.definitions import _imported_review_definition
    from coach_api.review_sources import booking_for_imported_review
    from coach_api.migrated_initialization import initialize_imported_review
    from coach_api.migrated_session_scope import booking_window
    from coach_api.identities import coach_for_email
    from coach_api.imported_booking_state import verified_meeting

    if not str(actor or '').strip() or not str(reason or '').strip():
        raise ValueError('An operator and reason are required.')
    if not _same_database():
        raise ValueError('Verify that both database aliases identify the same PostgreSQL database.')
    with transaction.atomic(using='default'):
        lock_learner_calendar(learner_id)
        profile = LearnerProfile.objects.using('default').select_for_update().get(pk=learner_id)
        if str(profile.coach_id) != str(coach_id):
            raise ValueError('The destination must be the learner\'s current assigned coach.')
        coach = coach_for_email(profile.coach_email, using='default')
        if not coach or str(coach.coach_id) != str(coach_id):
            raise ValueError('The assigned coach identity is not available.')
        record = CoachCalendarEvent.objects.select_for_update().get(pk=calendar_id)
        if (record.learner_profile_id != learner_id or record.event_type != 'mcr'
                or not record.event_key.startswith('imported-review:')
                or record.review_instance_id or record.review_template_id
                or str(record.owner_coach_id) == str(coach_id)):
            raise ValueError('This is not a past imported MCM belonging to the former coach.')
        # Hold the exact source row too; no source import can complete it during
        # the local transition. No Aptem source data is ever changed here.
        source = _source_review(source_review_id, learner_id)
        if (not source or record.event_key != f'imported-review:{source[0]}'
                or str(source[1] or '').strip().casefold() == 'completed' or source[2]):
            raise ValueError('The exact unfinished source review could not be verified.')
        end = booking_window(record)[1]
        if (not end or end > timezone.now()
                or not verified_meeting(record, owner_email=record.owner_email, event_type='mcr')):
            raise ValueError('Only a past, confirmed MCM can retain its meeting during follow-up transfer.')
        overlay = ImportedReviewInstance.objects.select_for_update().filter(source_review_id=source_review_id).first()
        if overlay and follows_booking(overlay, record):
            if str(overlay.owner_coach_id) != str(coach_id):
                raise ValueError('The review is assigned to another coach.')
            return 'unchanged'
        if overlay:
            raise ValueError('An existing working copy requires a separate handover; it has been preserved.')
        definition = _imported_review_definition(profile.coach_email, record.event_key, learners=[profile])
        booking = booking_for_imported_review(profile, definition['historicalReview'], lock=True) if definition else None
        if (not definition or not definition.get('canInitialize')
                or int(definition['historicalReview']['id']) != source_review_id
                or definition['template']['reviewTypeCode'] != 'aptem_mcm'
                or not booking or booking.pk != record.pk):
            raise ValueError('The source, approved form and unique booking must match before transfer.')
        if not apply:
            return 'eligible'
        overlay, created = initialize_imported_review(profile.coach_email, definition)
        if not created:
            raise ValueError('The working copy changed. Reload before transferring follow-up.')
        overlay.followup = {
            'version': 1, 'calendarId': record.pk, 'sourceReviewId': source_review_id,
            'learnerId': learner_id, 'assignedCoachId': overlay.owner_coach_id,
            'originalCoachId': record.owner_coach_id, 'bookingFingerprint': booking_fingerprint(record),
            'actor': str(actor).strip(), 'reason': str(reason).strip(), 'transferredAt': timezone.now().isoformat(),
        }
        # A past appointment is not evidence that a review was started or signed.
        overlay.status = ImportedReviewInstance.STATUS_SCHEDULED
        overlay.save(update_fields=['followup', 'status', 'updated_at'])
        if not follows_booking(overlay, record):
            raise ValueError('Follow-up association verification failed.')
        refresh_followup(overlay)
        return 'transferred'
