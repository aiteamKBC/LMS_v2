"""Read one Review's saved Quality occurrence by durable identity, never dates alone."""
from hashlib import sha256

from learner_api.models import LearnerProfile
from coach_api.models import CoachingRecordingJob
from coach_api.recordings_calendar_media import calendar_context, calendar_record, event_context
from coach_api.recordings_bunny import saved_transcript
from coach_api.recordings_transcripts import local_transcript, cached_microsoft_transcript
from coach_api.review_sources import booking_for_overlay
from coach_api.migrated_session_scope import booking_window


def learner_email(overlay):
    profile = LearnerProfile.objects.filter(pk=overlay.learner_id).only('email', 'coach_email').first()
    if not profile or (profile.coach_email or '').strip().casefold() != overlay.owner_email.casefold():
        raise ValueError('The review learner is no longer assigned to this coach.')
    email = (profile.email or '').strip().casefold()
    if not email:
        raise ValueError('The learner email is required to verify the meeting.')
    return email


def verified_job(job, owner, email):
    if not job or job.kind != 'evidence' or job.owner_email.casefold() != owner.casefold() or not job.last_success_at:
        return False
    event = (job.result or {}).get('event') or {}
    try:
        if event.get('isCancelled') or event_context(owner, event) != job.context:
            return False
    except (ValueError, TypeError, KeyError):
        return False
    return any(((item.get('emailAddress') or {}).get('address') or '').strip().casefold() == email
               for item in event.get('attendees') or [] if isinstance(item, dict))


def meeting_binding(overlay, job):
    return {'version': 1, 'jobKey': job.pk, 'context': job.context,
            'learnerId': overlay.learner_id, 'sourceReviewId': overlay.source_review_id,
            'eventKey': overlay.event_key, 'owner': overlay.owner_email.casefold()}


def linked_job(overlay):
    """Use a saved explicit association or the Review's exact booked occurrence.

    No participant/date discovery, meeting creation, or implicit reassignment.
    A missing Quality job on a verified booking allows the existing Teams path.
    """
    state = overlay.meeting_intelligence or {}
    binding = state.get('qualityMeeting')
    record = booking_for_overlay(overlay)
    context = None
    if record:
        if (record.owner_email.casefold() != overlay.owner_email.casefold()
                or record.event_type != 'progress-review' or record.sync_state != 'synced'
                or record.status == 'cancelled' or not record.graph_event_id):
            raise ValueError('The review meeting association is unavailable. Refresh the review or contact support.')
        start, end = booking_window(record)
        context = calendar_context(overlay.owner_email, record.graph_event_id, start, end)
    if state.get('actualSession'):
        if binding:
            raise ValueError('The review has a historical session association that must be verified before using Quality.')
        return None  # Preserve the existing historical-session checks in Teams.
    if binding:
        if not isinstance(binding, dict) or not isinstance(binding.get('jobKey'), str):
            raise ValueError('The saved review meeting association is invalid. Contact support.')
        job = CoachingRecordingJob.objects.filter(pk=binding['jobKey'], kind='evidence',
            owner_email__iexact=overlay.owner_email).first()
        if not job or binding != meeting_binding(overlay, job) or (context and context != job.context):
            raise ValueError('The review meeting association changed. Refresh the review or contact support.')
    elif context:
        jobs = list(CoachingRecordingJob.objects.filter(kind='evidence', owner_email__iexact=overlay.owner_email,
            context=context).only('key', 'kind', 'owner_email', 'context', 'result', 'last_success_at')[:2])
        if len(jobs) > 1:
            raise ValueError('More than one saved source identifies this meeting. Contact support.')
        job = jobs[0] if jobs else None
        if job is None:
            return None
    else:
        raise ValueError('No verified Teams meeting is linked to this review. Contact support to restore its association.')
    if not verified_job(job, overlay.owner_email, learner_email(overlay)):
        raise ValueError('The linked meeting cannot be verified for this coach and learner.')
    return job


def linked_transcript(overlay):
    job = linked_job(overlay)
    if job is None:
        return None
    record = calendar_record(job.context)
    # Local saved sources only: never discover recordings or start workers.
    transcript = saved_transcript(record, job) or local_transcript(record) or cached_microsoft_transcript(record, job)
    content = (transcript or {}).get('content')
    if not isinstance(content, str) or not content.strip():
        raise ValueError('No saved transcript is available for this meeting yet. Generate its transcript in Quality, then retry Generate from Teams.')
    from coach_api.meetings.domain.transcripts import coach_meeting_transcript_text
    text = coach_meeting_transcript_text(content) if content.lstrip().startswith('WEBVTT') else content.strip()
    if not text:
        raise ValueError('The saved meeting transcript contains no readable text.')
    return text, {'source': 'quality_transcript', 'qualityJobKey': job.pk,
                  'qualityMeeting': meeting_binding(overlay, job),
                  'transcriptHash': sha256(text.encode('utf-8')).hexdigest()}


def verify_suggestion(overlay, provenance):
    result = linked_transcript(overlay)
    return bool(result and all(value == provenance.get(key) for key, value in result[1].items()))
