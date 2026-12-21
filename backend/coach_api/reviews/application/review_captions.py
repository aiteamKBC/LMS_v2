"""Recover a draft input from verified, already saved Teams captions only."""
from hashlib import sha256

from curriculum_api.models import CurriculumVideoImport
from coach_api.migrated_session_scope import booking_fingerprint, booking_window, scope_snapshot
from coach_api.recordings_calendar_media import calendar_context, calendar_key
from coach_api.recordings_jobs import job_key
from coach_api.recordings_saved_evidence import online_identity
from coach_api.models import CoachingRecordingJob


def verified_parts(record, snapshot):
    if not (snapshot.get('storage') or {}).get('stored') or snapshot.get('partial'):
        return
    parts = [a for a in snapshot.get('artifacts', []) if a.get('artifact_type') in ('recording', 'transcript')]
    # Never silently replace a partial, disputed or inaccessible transcript.
    if not parts or len(parts) > 20 or any(a['artifact_type'] != 'recording' for a in parts):
        return
    fingerprint = booking_fingerprint(record)
    meetings = set()
    for part in parts:
        fields = part.get('metadata') or {}
        if (fields.get('_lms_graph_event_id') != record.graph_event_id
                or fields.get('_lms_booking_fingerprint') != fingerprint):
            return
        meetings.add(fields.get('_lms_verified_online_meeting_id'))
    if len(meetings) != 1 or not all(meetings):
        return
    meeting = meetings.pop()
    selected = scope_snapshot(record, snapshot, meeting_scoped=True, meeting_id=meeting)
    if selected.get('selectionError') or len(selected['artifacts']) != len(parts):
        return
    identifiers = [p.get('graph_artifact_id') for p in sorted(parts, key=lambda x: str(x.get('created_datetime')))]
    if all(identifiers) and len(set(identifiers)) == len(identifiers):
        return meeting, identifiers


def recover(record, snapshot):
    from coach_api.meetings.domain.transcripts import coach_meeting_transcript_text
    choice = verified_parts(record, snapshot)
    if not choice:
        return
    meeting, ids = choice
    context = calendar_context(record.owner_email, record.graph_event_id, *booking_window(record))
    job = CoachingRecordingJob.objects.filter(pk=job_key('evidence', context), kind='evidence',
        owner_email=context['owner']).first()
    if not job or job.context != context or online_identity(job) != meeting:
        return
    saved = {x.get('graph_artifact_id'): x.get('lmsBunnyRecording') or {}
             for x in job.result.get('artifacts', [])}
    rows = CurriculumVideoImport.objects.filter(target_kind='coach_recording', target_id=calendar_key(context),
        status='ready', scope__evidence_job=job.pk, scope__owner_email=context['owner'],
        scope__graph_artifact_id__in=ids)
    text = {}
    for asset in rows:
        scope = asset.scope
        key = scope.get('graph_artifact_id')
        stamp = saved.get(key, {})
        vtt = scope.get('microsoft_captions_vtt')
        if (key in text or scope.get('context') != context or scope.get('microsoft_base') != job.result.get('base')
                or str(asset.pk) != str(stamp.get('importId')) or stamp.get('state') != 'ready'
                or asset.video_id != stamp.get('videoId') or str(asset.library_id) != str(stamp.get('libraryId'))
                or not isinstance(vtt, str) or not vtt.lstrip().startswith('WEBVTT') or len(vtt)>2*1024*1024):
            return
        text[key] = coach_meeting_transcript_text(vtt)
    if all(text.get(key) for key in ids):
        key = sha256('\0'.join(ids).encode()).hexdigest()
        return {'artifactId': 'saved-captions:'+key, 'text': '\n\n'.join(text[k] for k in ids),
                'savedCaptions': True}
