"""Resolve an authorised coaching player and verified criterion offsets."""
import re
from types import SimpleNamespace

from django.http import JsonResponse

from coach_api import recordings_api
from coach_api.recordings_calendar import _instant
from coach_api.recordings_calendar_media import calendar_context, calendar_reference, event_context
from coach_api.recordings_media import session_window, in_session_window
from coach_api.recordings_parts import artifact_metadata
from .hub_detail import assessment, current_analyses
from .hub_sources import inventory, external, lms
from .hub_team import eligible, transcript_clock
from .video.core import stamp, Blocked


def _source(row):
    b = row['lms']
    if row.get('report_key'):
        sources = lms("""
            SELECT 'lms-transcript:'||id AS ref, created_datetime AS origin,
                   content_correlation_id AS correlation, updated_at
            FROM "Coach".coach_meeting_artifacts
            WHERE id::text=%s AND calendar_event_id::text=%s AND event_key=%s
              AND graph_event_id=%s AND lower(trim(owner_email))=%s AND artifact_type='transcript'
        """, [row.get('artifact'), b['booking'], row['event_key'], b['graph_event_id'], b['owner']])
        return {'eventKey': row['event_key']}, sources
    sources = external('sessions', """
        SELECT m.start_at, m.end_at, t.id::text ref, t.updated_at,
               t.metadata->>'createdDateTime' AS origin,
               t.metadata->>'contentCorrelationId' AS correlation
        FROM public.meetings m LEFT JOIN public.meeting_transcripts t
          ON t.meeting_id=m.id AND t.status='synced'
        WHERE m.id=%s AND m.event_id=%s AND lower(trim(m.coach_email))=%s AND m.is_cancelled=false
    """, [row['meeting_id'], b['graph_event_id'], b['owner']])
    if not sources:
        return None, []
    context = calendar_context(b['owner'], b['graph_event_id'], sources[0]['start_at'], sources[0]['end_at'])
    return {'reference': calendar_reference(context)}, sources


def _timing(row, sources, part):
    if len(sources) != 1 or not row.get('synced'):
        return {'cues': {}}
    source = sources[0]
    origin = _instant(source['origin'])
    if (not origin or not source['ref'] or source['updated_at'] != row['latest']
            or not source['correlation'] or source['correlation'] != part.get('contentCorrelationId')):
        return {'cues': {}}
    start = _instant(part['createdDateTime'])
    offset = round((origin - start).total_seconds() * 1000)
    duration = round((_instant(part['endDateTime']) - start).total_seconds() * 1000)
    result = {}
    answers = assessment(row, current_analyses(row['id']))['answers']
    if not answers:
        return {'cues': {}}
    for answer in answers:
        for cue in answer['evidence']:
            if (cue.get('sessionId') != row['id'] or cue.get('sourceReference') != source['ref']
                    or not re.fullmatch(r'C\d+', cue.get('id', ''))):
                continue
            try:
                at = offset + stamp(cue.get('timestamp') or '')
            except Blocked:
                continue
            if 0 <= at < duration:
                result[cue['id']] = dict(timestamp=cue['timestamp'], startMs=at, sourceReference=source['ref'])
    return dict(cues=result, offsetMs=offset, durationMs=duration,
                clockKey=transcript_clock(row['id'], source['ref'], source['updated_at'], source['correlation']))


def recording(account, key):
    missing = JsonResponse({'error': 'No verified recording'}, status=404)
    row = next(inventory(key), None)
    if not row or not eligible(row):
        return missing
    params, sources = _source(row)
    if not params:
        return missing
    record, failure = recordings_api._authorised_record(SimpleNamespace(login_account=account, GET=params))
    if failure is not None:
        return failure
    b = row['lms']
    if (record.graph_event_id != b['graph_event_id'] or record.owner_email.strip().lower() != b['owner']
            or ('eventKey' in params and (str(record.pk) != b['booking']
                or str(record.learner_id) != b['learner_key']))):
        return missing
    window = session_window(record)
    job = recordings_api.source_details(record, discover=False)
    context = calendar_context(b['owner'], b['graph_event_id'], *window)
    if not job or job.kind != 'evidence' or job.context != context or job.owner_email.strip().lower() != b['owner']:
        return missing
    event = job.result.get('event')
    if not event or event.get('isCancelled') or event_context(b['owner'], event) != context:
        return missing
    parts = []
    for item in job.result.get('artifacts', []):
        if item.get('artifact_type', 'recording') != 'recording':
            continue
        part = artifact_metadata(item)
        if part['id'] and all(in_session_window(part['createdDateTime'], part['endDateTime'], interval)
                              for interval in (window, (row['begins'], row['ends']))):
            parts.append(part)
    if not parts or len({p['id'] for p in parts}) != len(parts):
        return missing
    parts.sort(key=lambda p: _instant(p['createdDateTime']))
    return JsonResponse(dict(sessionId=key, eventKey=record.event_key, reference=params.get('reference'),
        parts=[dict(recordingId=p['id'], **(_timing(row, sources, p)
                    if sum(x.get('contentCorrelationId') == p.get('contentCorrelationId') for x in parts) == 1
                    else {'cues': {}})) for p in parts]))
