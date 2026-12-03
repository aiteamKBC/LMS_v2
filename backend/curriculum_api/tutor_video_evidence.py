"""Read recording-scoped Teams evidence; never infer a tutor from LMS assignment."""
from urllib.parse import quote, unquote, urlsplit
import re

from .bunny_stream import VideoImportError
from .session_graph import collection
from .session_media_policy import artifact_metadata, recording_transcript_links
from .tutor_video_policy import instant
from .tutor_video_vision import PrivacyReview
from .canonical_read_sql import current_status_sql

CURRENT_RECORDING_SQL = f'''SELECT a.*,o.scheduled_start,o.join_url AS occurrence_join_url,
    o.online_meeting_id AS occurrence_meeting_id,s.* FROM curriculum.live_session_artifacts a
    JOIN curriculum.live_session_occurrences o ON o.id=a.occurrence_id
    JOIN curriculum.live_sessions s ON s.id=o.live_session_id
    JOIN curriculum.modules m ON m.module_catalogue_id=s.module_catalogue_id
    WHERE a.id=%s AND a.occurrence_id=%s AND s.id=%s AND a.artifact_type='recording'
      AND s.module_catalogue_id=%s AND coalesce(m.programme_id,'')=%s
      AND coalesce(m.cohort_id,'')=%s AND coalesce(m.group_id,'')=%s
      AND {current_status_sql('m')}
      AND s.status NOT IN ('deleted','cancelled','superseded','failed')
      AND o.status NOT IN ('deleted','cancelled','superseded')'''


def current_recording(asset):
    from .session_results import read
    rows = read(CURRENT_RECORDING_SQL,
        [asset.component_id, asset.scope['occurrence_id'], asset.target_id, asset.scope['module_id'],
         asset.scope['programme_id'], asset.scope['cohort_id'], asset.scope['group_id']])
    if len(rows) != 1:
        raise PrivacyReview('recording_occurrence_no_longer_active')
    row = rows[0]
    from .session_bunny import source_identity
    occurrence = {'join_url': row.get('occurrence_join_url'), 'online_meeting_id': row.get('occurrence_meeting_id')}
    if source_identity(row, occurrence, row) != asset.source_at_start or asset.source_url != asset.source_at_start:
        raise PrivacyReview('recording_source_identity_changed')
    row['id'] = asset.component_id
    return row


def saved_cues(recording, artifacts):
    links = recording_transcript_links(recording, artifacts)
    if not links or any(not row['timingReady'] or row['offsetSeconds'] is None for row in links):
        return []
    by_id = {row['id']: row for row in artifacts}
    cues = []
    for link in links:
        timeline = artifact_metadata(by_id[link['id']]).get('lmsTranscriptTimeline', {})
        for cue in timeline.get('cues', []):
            if isinstance(cue.get('start'), (int, float)) and isinstance(cue.get('end'), (int, float)):
                cues.append({'speaker': str(cue.get('speaker') or ''),
                             'start': cue['start'] + link['offsetSeconds'],
                             'end': cue['end'] + link['offsetSeconds']})
    return cues


def participants(source, recording, *, graph_get, graph_base):
    parsed = urlsplit(source)
    match = re.fullmatch(r'/v1\.0/users/([^/]+)/onlineMeetings/([^/]+)/recordings/[^/]+/content', parsed.path)
    if (parsed.scheme != 'https' or parsed.netloc != 'graph.microsoft.com' or parsed.query
            or parsed.fragment or not match):
        raise VideoImportError('The tutor recording has an invalid Microsoft source.')
    begin, finish = instant(recording.get('created_datetime')), instant(recording.get('end_datetime'))
    if not begin or not finish or finish <= begin:
        return [], 'recording_timing_unavailable'
    path = 'users/' + quote(unquote(match[1]), safe='') + '/onlineMeetings/' + quote(unquote(match[2]), safe='')
    reports = collection(graph_get, path + '/attendanceReports', graph_base)
    candidates = []
    for report in reports:
        start, end = instant(report.get('meetingStartDateTime')), instant(report.get('meetingEndDateTime'))
        if start and end:
            overlap = (min(end, finish) - max(start, begin)).total_seconds()
            if overlap > 0:
                candidates.append((overlap, report))
    candidates.sort(key=lambda row: row[0], reverse=True)
    if not candidates or (len(candidates) > 1 and candidates[0][0] == candidates[1][0]):
        return [], 'attendance_report_ambiguous'
    report = candidates[0][1]
    records = collection(graph_get, path + '/attendanceReports/' + quote(report['id'], safe='') + '/attendanceRecords', graph_base)
    people = {}
    for row in records:
        identity = row.get('identity') or {}
        identity = identity.get('user') or identity
        key = str(identity.get('id') or row.get('emailAddress') or '').casefold()
        name = str(identity.get('displayName') or '').strip()
        if not key or not name:
            continue
        current = people.setdefault(key, {'id': key, 'name': name, 'role': str(row.get('role') or '').lower(),
                                         'email': str(row.get('emailAddress') or '').strip().casefold(),
                                         'intervals': [], 'service_account': 'application' in str(identity.get('@odata.type', '')).lower()})
        if current['name'] != name or current['role'] != str(row.get('role') or '').lower():
            current['service_account'] = True  # Conflicting identity evidence is ineligible.
        if current['email'] != str(row.get('emailAddress') or '').strip().casefold():
            current['service_account'] = True
        for interval in row.get('attendanceIntervals') or []:
            joined, left = instant(interval.get('joinDateTime')), instant(interval.get('leaveDateTime'))
            if joined and left and left > joined:
                current['intervals'].append(((joined - begin).total_seconds(), (left - begin).total_seconds()))
    return list(people.values()), ''


def evidence(asset, recording):
    from .session_results import read
    artifacts = read('SELECT * FROM curriculum.live_session_artifacts WHERE occurrence_id=%s', [asset.scope['occurrence_id']])
    cues = saved_cues(recording, artifacts)
    from coach_api.views import get_graph_settings, microsoft_graph_request
    try:
        roster, reason = participants(asset.source_at_start, recording,
            graph_get=microsoft_graph_request, graph_base=get_graph_settings()['base_url'])
    except Exception:
        # Missing Graph permissions/telemetry must reduce the camera evidence,
        # never cause a raw-video fallback or persist a private provider error.
        roster, reason = [], 'attendance_unavailable'
    from .tutor_video_staff import trusted_teaching_addresses
    addresses, staff_reason = trusted_teaching_addresses()
    for person in roster:
        person['trusted_staff'] = bool(person.get('email') and person['email'] in addresses)
    return {'people': roster, 'cues': cues, 'reason': reason or staff_reason,
            'staff_verified': not staff_reason}
