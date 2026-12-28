"""Background Check Session for booked Progress Reviews and Monthly Coaching Meetings."""
import logging
from datetime import timedelta
from hashlib import sha256

from django.db import close_old_connections, router, transaction
from django.utils import timezone

from coach_api import graph_delivery as delivery
from coach_api.meetings.application import summaries as meeting_ai, summary_payload
from coach_api.meetings.domain import summaries as summary_text
from coach_api.meetings.infrastructure import stored_snapshots
from coach_api.reviews.domain import types as review_types
from coach_api.reviews.infrastructure import templates as review_templates
from coach_api.background_meeting_sync import imported_context
from coach_api.reviews.application.review_resources import (
    _resource_state, _saved_generation_context, stamp_review_resources,
)
from coach_api.reviews.infrastructure.review_graph_resources import fetch_verified_review_resources
from coach_api.migrated_session_scope import (
    booking_fingerprint, booking_window, meeting_artifacts, meeting_reports, persist_imported_snapshot,
    scope_snapshot, snapshot_version,
)
from coach_api.models import CoachCalendarEvent, CoachingRecordingJob, ImportedReviewInstance
from coach_api.recordings_jobs import complete, ensure_jobs, job_key

log = logging.getLogger("coach_api.automatic_review_sessions")

KIND = 'review-session'
LOOKBACK = timedelta(hours=24)
SCAN_SECONDS = 300


class ReviewSessionReadError(RuntimeError):
    def __init__(self, retry_after=None):
        super().__init__('The review meeting could not be verified.')
        self.retry_after = retry_after


def eligible_bookings():
    return CoachCalendarEvent.objects.filter(
        event_type__in=('mcr', 'progress-review'), sync_state='synced',
        status__in=('scheduled', 'in-progress', 'awaiting-signature', 'completed'),
        scheduled_time__isnull=False,
    ).exclude(graph_event_id='').exclude(meeting_link='', graph_web_link='')


def job_context(record):
    return {'owner': record.owner_email.strip().casefold(), 'calendarId': record.pk,
            'booking': booking_fingerprint(record)}


def register_due_reviews():
    close_old_connections()
    now = timezone.now()
    # Include meetings crossing midnight in the business time zone.
    scheduled = delivery.enabled()
    cutoff = now + timedelta(seconds=delivery.GRAPH_RECOVERY) if scheduled else now
    records = eligible_bookings().filter(scheduled_date__range=(
        timezone.localdate(now - LOOKBACK - timedelta(days=1)), timezone.localdate(cutoff),
    )).order_by('pk')
    items, deadlines = [], {}

    def register():
        options = {'due': lambda ctx: deadlines[ctx['calendarId']]} if scheduled else {}
        ensure_jobs(items, background=True, include_result=False, **options)

    for record in records.iterator(chunk_size=200):
        start, end = booking_window(record)
        if start and start <= cutoff and now <= end + LOOKBACK:
            items.append((KIND, job_context(record)))
            deadlines[record.pk] = max(now, end + timedelta(minutes=1))
        if len(items) == 100:
            register()
            items = []
            deadlines.clear()
    if items:
        register()


def review_source(record):
    """Resolve the same source, coach, learner and booking as the review form."""
    source = imported_context(record)
    if source is not None:
        if source['family'] not in {'PR', 'PR_SKILLS_RADAR', 'MCM'}:
            return None
        if source.get('overlayId'):
            from coach_api.bound_actual_session import bound_session
            from coach_api.review_rescheduling import archived_claim
            overlay = ImportedReviewInstance.objects.get(pk=source['overlayId'])
            claim = (overlay.meeting_intelligence or {}).get('actualSession')
            if claim and (bound_session(record, overlay=overlay) or not archived_claim(record, claim)):
                # This historical review uses a protected call-specific association.
                # A meeting-wide Check Session would mix occurrences.
                return None
        return source
    if not record.review_instance_id:
        return None
    from curriculum_api.review_management.infrastructure.instance_rows import get_review_instance
    from curriculum_api.catalogue.domain.values import as_json_value

    instance = get_review_instance(record.review_instance_id)
    if (not instance or instance.get('calendar_event_id') != record.pk
            or instance.get('learner_id') != record.learner_id
            or str(instance.get('coach_email') or '').casefold() != record.owner_email.casefold()
            or instance.get('review_template_id') != record.review_template_id):
        return None
    snapshot = as_json_value(instance.get('definition_snapshot'), {})
    code = snapshot.get('reviewTypeCode') or review_templates.review_type_fields_by_template(
        [record.review_template_id]).get(record.review_template_id, {}).get('reviewTypeCode')
    if review_types.REVIEW_TYPE_EVENT_TYPES.get(code) != record.event_type:
        return None
    return {'reviewKey': record.review_instance_id, 'native': True}


def saved_transcript(record, snapshot):
    if snapshot.get('partial'):
        return None
    source = _saved_generation_context(record, snapshot, stored_snapshots.stored_coach_meeting_transcript_for_summary)
    if source and set(source['transcript']['artifactId'].split(',')) == set(source['transcript_ids']):
        return source['transcript']
    from coach_api.review_captions import recover
    return recover(record, snapshot)


def transcript_version(transcript):
    if transcript:
        return sha256((transcript['artifactId'] + '\0' + transcript['text']).encode()).hexdigest()
    return None


def retry_seconds(end, now, *, settled=False):
    remaining = (end + LOOKBACK - now).total_seconds()
    if remaining <= 0:
        return None
    delay = 3600 if settled or now > end + timedelta(hours=2) else SCAN_SECONDS
    if delivery.enabled():
        delay = delivery.next_check(end, now, settled=settled)
    return max(1, min(delay, int(remaining)))


def session_for_coach(record, review_id):
    """Read local evidence only. The caller has already checked the calendar owner."""
    start, end = booking_window(record)
    now = timezone.now()
    if not start:
        return None
    poll = now <= end + LOOKBACK
    job = CoachingRecordingJob.objects.filter(pk=job_key(KIND, job_context(record))).first()
    if not job:
        return {'poll': poll, 'state': 'waiting'} if poll else None
    if not job.result and job.state != 'failed':
        return {'poll': True, 'state': 'waiting'} if poll and job.next_run_at else None
    source = review_source(record)
    if not source or source['reviewKey'] != review_id:
        return None
    result = job.result or {}
    if result.get('reviewKey') and result['reviewKey'] != review_id:
        return None
    response = {'poll': poll, 'resources': result.get('resources'), 'evidenceVersion': result.get('evidenceVersion'),
                'state': 'failed' if job.state == 'failed' else 'checked',
                'generationFailed': bool(result.get('generationFailed'))}
    draft = result.get('draft')
    if draft:
        snapshot = stored_snapshots.stored_coach_meeting_snapshot(record, safe_diagnostics=True)
        if transcript_version(saved_transcript(record, snapshot)) == draft['version']:
            response['draft'] = {key: draft[key] for key in ('text', 'generatedAt', 'truncated')}
    return response


def refresh_review_session(job):
    record = eligible_bookings().filter(pk=job.context['calendarId'], owner_email__iexact=job.owner_email).first()
    if not record or job_context(record) != job.context:
        return complete(job, {})
    now = timezone.now()
    start, end = booking_window(record)
    if not start or now < start or now > end + LOOKBACK:
        return complete(job, job.result)
    source = review_source(record)
    if source is None:
        return complete(job, {})
    previous = stored_snapshots.stored_coach_meeting_snapshot(record, safe_diagnostics=True)
    if not (previous.get('storage') or {}).get('stored') or previous.get('partial'):
        raise RuntimeError('Stored review evidence is unavailable.')
    snapshot, error, _, target = fetch_verified_review_resources(record, native=bool(source.get('native')))
    if error or not target:
        raise ReviewSessionReadError((error or {}).get('retryAfterSeconds'))
    meeting_id = target.online_meeting_id
    artifacts, media_error = meeting_artifacts(record, snapshot, meeting_id, trusted_fetch=True)
    reports, report_error = meeting_reports(snapshot, meeting_id=meeting_id, graph_event_id=record.graph_event_id)
    stamp_review_resources(record, snapshot, meeting_id, artifacts, reports)
    snapshot['partial'] = bool(snapshot.get('partial') or media_error or report_error)
    if report_error:
        snapshot.setdefault('errors', []).append('Some attendance reports were inconsistent and were skipped.')
    fresh_transcripts = [row for row in artifacts if row.get('artifact_type') == 'transcript']
    incomplete = bool(media_error or not snapshot.get('transcriptCollectionComplete') or any(
        row.get('transcript_fetch_error') or not row.get('transcript_text') or not row.get('transcript_vtt')
        for row in fresh_transcripts))

    database = router.db_for_write(CoachCalendarEvent) or 'default'
    with transaction.atomic(using=database):
        storage = persist_imported_snapshot(record, snapshot, expected_version=snapshot_version(previous),
            context=source, meeting_id=meeting_id, start_review=False,
            revalidate=lambda current: review_source(current) == source)
        if not storage.get('stored'):
            raise RuntimeError('Review evidence changed or could not be saved.')
        saved = stored_snapshots.stored_coach_meeting_snapshot(record, database=database, safe_diagnostics=True)
        if not (saved.get('storage') or {}).get('stored') or saved.get('partial'):
            raise RuntimeError('Could not verify saved review evidence.')
        selected = scope_snapshot(record, saved, meeting_scoped=True, meeting_id=meeting_id)
        transcript = saved_transcript(record, saved)
    version = transcript_version(transcript)
    state = _resource_state(record, snapshot, selected, selected['attendanceReports'], transcript,
                            snapshot.get('errors', []), incomplete, timezone.now(), meeting_scoped=True)
    evidence_version = snapshot_version({key: selected[key] for key in ('artifacts', 'attendanceReports')})
    result = {'reviewKey': source['reviewKey'], 'resources': state, 'evidenceVersion': evidence_version}
    previous_draft = job.result.get('draft') or {}
    draft = previous_draft if version and previous_draft.get('version') == version else None
    if transcript and not incomplete and not selected.get('selectionError') and not draft:
        from coach_api.meetings.application.meeting_summary_context import build_review_context
        try:
            summary, _model = meeting_ai.openai_meeting_summary(record, transcript['text'], review_context=build_review_context())
            text = summary_text.meeting_summary_plain_text(summary)
            if not text.strip():
                raise ValueError('The summary was empty.')
            if transcript.get('savedCaptions'):
                text = 'Draft from saved Teams captions. Please check coverage before use.\n\n' + text
            draft = {'text': text, 'version': version, 'generatedAt': timezone.now().isoformat(),
                     'truncated': summary_payload.meeting_summary_transcript_excerpt(transcript['text'])[1]}
        except Exception as error:
            # The optional AI provider can fail independently of Teams. Retain
            # verified resources and retry without logging the transcript or response.
            log.warning('Automatic review summary unavailable (%s)', type(error).__name__)
            result['generationFailed'] = True

    # Provider I/O runs outside locks. Before publishing, verify this is still
    # the same form, booking and transcript, even if someone signed or rescheduled.
    with transaction.atomic(using=database):
        current = eligible_bookings().using(database).select_for_update().filter(pk=record.pk).first()
        if not current or job_context(current) != job.context:
            return complete(job, {})
        current_source = review_source(current)
        if not current_source or current_source['reviewKey'] != source['reviewKey']:
            return complete(job, {})
        if draft:
            latest = stored_snapshots.stored_coach_meeting_snapshot(current, database=database, safe_diagnostics=True)
            if transcript_version(saved_transcript(current, latest)) != version:
                raise RuntimeError('The review transcript changed during generation.')
            result['draft'] = draft
        settled = bool(draft and not snapshot['partial'] and selected['attendanceReports']
                       and state['recordingStatus'] == 'available' and state['meetingEndStatus'] == 'attendance-confirmed')
        return complete(job, result, seconds=retry_seconds(end, timezone.now(), settled=settled))
