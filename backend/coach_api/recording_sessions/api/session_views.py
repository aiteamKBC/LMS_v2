"""One coaching session's recording, transcript and attendance, and its private media.
"""

import logging
from coach_api.recordings.infrastructure.recordings_calendar_media import saved_calendar_attendance, calendar_context
from coach_api.recordings.infrastructure.recordings_evidence import check_microsoft_transcript
from coach_api.recordings.infrastructure.recordings_media import in_session_window, session_window
from coach_api.recordings_jobs import queue_attendance, source_details, source_summary

from coach_api.recording_sessions.api.session_access import (
    _authorised_record,
    _saved_session_evidence,
    _with_saved_evidence,
)
from coach_api.recording_sessions.api.transport import _response
from django.db import DatabaseError
from django.http import HttpResponse
from django.views.decorators.http import require_GET
from learner_api.constants import ACCESS_COACH, ACCESS_CURRICULUM
from login.permissions import require_access

log = logging.getLogger('coach_api.recordings_api')


@require_GET
@require_access(ACCESS_CURRICULUM, ACCESS_COACH)
def coaching_recording_session(request):
    record, failure = _authorised_record(request)
    if failure is not None:
        return failure
    part = request.GET.get('part', 'all')
    if part not in ('all', 'attendance', 'evidence'):
        return _response({'error': 'Choose a valid session detail section.'}, 400)
    if part == 'evidence':
        try:
            job = source_details(record, discover=True)
            evidence = _saved_session_evidence(request, record, job, part='evidence')
            from coach_api.completion_status import completion_summary
            evidence = {**evidence, 'completion': completion_summary(record)}
            if request.GET.get('checkMicrosoft') == '1':
                evidence = check_microsoft_transcript(record, job, evidence)
            if request.GET.get('metadataOnly') == '1':
                from coach_api.recordings_parts import evidence_metadata
                evidence = evidence_metadata(evidence)
            return _response({'eventKey': record.event_key, 'reference': getattr(record, 'recording_reference', None),
                'evidence': {key: value for key, value in evidence.items() if key != 'attendance'}})
        except DatabaseError:
            return _response({'error': 'Saved meeting evidence is temporarily unavailable.'}, 503)
    if getattr(record, 'recording_reference', None):
        try:
            job = source_details(record, discover=True)
            media = source_summary(job)
            try:
                attendance = saved_calendar_attendance(record)
            except Exception:
                attendance = {'state': 'unavailable', 'reportCount': 0, 'rows': []}
            evidence, attendance = _with_saved_evidence(request, record, job, attendance, part=part)
            attendance_job = queue_attendance(record) if attendance['state'] != 'available' else None
            if attendance_job and attendance_job.error_code and attendance['state'] != 'available':
                attendance['state'] = 'unavailable'
            return _response({'eventKey': record.event_key, 'reference': record.recording_reference,
                              'media': media, 'attendance': attendance, **({'evidence': evidence} if part == 'all' else {}),
                              'partial': attendance['state'] == 'unavailable' or media['state'] == 'unavailable' or media.get('check', {}).get('state') == 'failed'})
        except Exception:
            return _response({'error': 'Saved calendar meeting evidence could not be loaded.', 'code': 'session_unavailable'}, 503)
    from coach_api.meetings.infrastructure.stored_snapshots import stored_coach_meeting_snapshot
    from coach_api.meetings.infrastructure.graph_snapshot import build_coach_meeting_attendance_tracker
    snapshot = stored_coach_meeting_snapshot(record)
    attendance = snapshot.get('attendance') or {}
    job = None
    try:
        job = source_details(record)
        media = source_summary(job)
    except Exception:
        media = {'state': 'unavailable', 'recordings': [], 'readyCount': 0}
    unavailable = bool(snapshot.get('partial')) or not (snapshot.get('storage') or {}).get('stored')
    reports = snapshot.get('attendanceReports') or []
    verdicts = [in_session_window(row.get('meetingStartDateTime'), row.get('meetingEndDateTime'), session_window(record)) for row in reports]
    if any(value is None for value in verdicts) or (attendance.get('reportCount') and not reports):
        unavailable = True
    selected = [row for row, belongs in zip(reports, verdicts) if belongs]
    tracker = attendance.get('tracker') or []
    if len(selected) != len(reports):
        from coach_api.review_attendance_policy import is_review_event
        tracker = build_coach_meeting_attendance_tracker(attendance.get('expectedAttendees') or [],
            [row for report in selected for row in report.get('records') or []], has_report=bool(selected),
            review=is_review_event(record))['tracker']
    if unavailable or not selected:
        tracker = []
    rows = [{key: row.get(key) for key in ('name', 'displayName', 'email', 'role', 'status', 'totalAttendanceSeconds', 'expected')}
            for row in tracker if isinstance(row, dict)]
    attendance = {'state': 'unavailable' if unavailable else 'available' if selected else 'pending',
                                     'reportCount': len(selected), 'rows': rows,
                                     'syncedAt': (snapshot.get('storage') or {}).get('syncedAt')}
    evidence, attendance = _with_saved_evidence(request, record, job, attendance, part=part)
    return _response({'eventKey': record.event_key, 'media': media, 'attendance': attendance, **({'evidence': evidence} if part == 'all' else {}),
                      'partial': attendance['state'] == 'unavailable' or media['state'] == 'unavailable' or media.get('check', {}).get('state') == 'failed'})


@require_GET
@require_access(ACCESS_CURRICULUM, ACCESS_COACH)
def coaching_recording_content(request):
    record, failure = _authorised_record(request)
    if failure is not None:
        return failure
    artifact_id = request.GET.get('recordingId', '')
    try:
        job = source_details(record)
        artifact = next((item for item in (job.result.get('artifacts', []) if job else [])
                         if item.get('artifact_type', 'recording') == 'recording' and item['graph_artifact_id'] == artifact_id), None)
        if not artifact:
            return _response({'error': 'Recording not found.', 'code': 'not_found'}, 404)
        window = session_window(record)
        from coach_api.recordings_parts import occurrence_parts, artifact_metadata
        from coach_api.recordings_recovery import verified_call
        anchors=[artifact_metadata(row) for row in job.result.get('artifacts',[])]
        recovered = 'lmsOffSchedule' in artifact
        if recovered:
            requested = calendar_context(record.owner_email, record.graph_event_id, *window)
            belongs = job.context == requested and verified_call(job, artifact)
        else:
            belongs = occurrence_parts([artifact_metadata(artifact)],window,anchors=anchors)
        if not belongs:
            return _response({'error': 'Recording occurrence changed.', 'code': 'recording_session_mismatch'}, 409)
        if request.GET.get('format') == 'playback':
            from coach_api.recordings_bunny import playback
            from curriculum_api.bunny_stream import VideoImportError
            try:
                manifest = playback(job, artifact)
            except VideoImportError:
                return _response({'error': 'This recording is still being prepared.', 'code': 'recording_pending'}, 409)
            response = _response(manifest or {'kind': 'microsoft'})
            response['Cache-Control'] = 'private, no-store'
            return response
        from coach_api.shared.infrastructure.graph_client import get_graph_settings, microsoft_graph_request
        from coach_api.recordings_cache import recent_read
        from coach_api.recordings_transport import valid_range, recording_response
        from urllib.parse import quote
        try:
            valid_range(request.headers.get('Range'))
        except ValueError:
            return _response({'error': 'Unsupported video range.', 'code': 'invalid_range'}, 416)
        def verify_identity():
            current = microsoft_graph_request('GET', f'{job.result["base"]}/recordings/{quote(artifact_id, safe="")}')
            if recovered:
                return bool(current) and verified_call(job, artifact, current=current)
            return current.get('id') == artifact_id and bool(occurrence_parts([current],window,anchors=anchors))
        verified = recent_read('source-identity', [get_graph_settings(), record.event_key, artifact_id,
                               artifact.get('lmsOffSchedule'), artifact.get('call_id')],
                               verify_identity, cache_if=lambda value: value is True)
        if not verified:
            return _response({'error': 'Recording occurrence could not be verified.', 'code': 'recording_session_mismatch'}, 409)
        if request.GET.get('format') == 'captions':
            from coach_api.recordings_transcripts import recording_captions
            content = recording_captions(record, job, artifact)
            if not content:
                return _response({'error': 'English captions are not available for this recording yet.',
                                  'code': 'captions_pending'}, 404)
            response = HttpResponse(content, content_type='text/vtt; charset=utf-8')
            response['Cache-Control'] = 'private, no-store'
            response['X-Content-Type-Options'] = 'nosniff'
            return response
        from django.core.handlers.asgi import ASGIRequest
        return recording_response(job.result['base'], artifact_id, preview=request.GET.get('preview') == '1',
            byte_range=request.headers.get('Range'), if_range=request.headers.get('If-Range'),
            asynchronous=isinstance(request, ASGIRequest))
    except Exception:
        return _response({'error': 'Recording access is temporarily unavailable.', 'code': 'recording_unavailable'}, 503)
