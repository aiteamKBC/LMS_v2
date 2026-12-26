"""Downloads of a session's saved evidence, as a file or an inline PDF.
"""

import json
import logging
from coach_api.recordings.infrastructure.recordings_calendar_media import saved_calendar_attendance
from coach_api.recordings.infrastructure.recordings_evidence import check_microsoft_transcript
from coach_api.recordings.infrastructure.recordings_saved_evidence import empty_evidence
from coach_api.recordings_jobs import source_details

from coach_api.recording_sessions.api.session_access import (
    _authorised_record,
    _saved_session_evidence,
)
from coach_api.recording_sessions.api.transport import _response
from django.db import DatabaseError
from django.http import HttpResponse
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_GET
from learner_api.constants import ACCESS_COACH, ACCESS_CURRICULUM
from login.permissions import require_access

log = logging.getLogger('coach_api.recordings_api')


@require_GET
@require_access(ACCESS_CURRICULUM, ACCESS_COACH)
def coaching_saved_evidence_download(request):
    record, failure = _authorised_record(request)
    if failure is not None:
        return failure
    kind = request.GET.get('kind')
    if kind not in ('transcript', 'analysis', 'attendance'):
        return _response({'error': 'Choose a saved evidence file.'}, 400)
    local_attendance = None
    if kind == 'attendance' and getattr(record, 'calendar_window', None):
        try:
            local_attendance = saved_calendar_attendance(record)
        except Exception:
            local_attendance = None
    try:
        job = source_details(record) if not local_attendance or local_attendance['state'] != 'available' else None
        evidence = empty_evidence('matched') if local_attendance and local_attendance['state'] == 'available' else (
            _saved_session_evidence(request, record, job, part='attendance' if kind == 'attendance' else 'evidence'))
        if kind == 'transcript' and not evidence['transcript'] and request.GET.get('checkMicrosoft') == '1':
            evidence = check_microsoft_transcript(record, job, evidence)
            if (evidence.get('transcriptCheck') or {}).get('state') == 'unavailable':
                return _response({'error': 'Microsoft could not return this transcript. Please retry.', 'code': 'transcript_unavailable'}, 503)
    except DatabaseError:
        return _response({'error': 'Saved meeting evidence is temporarily unavailable.'}, 503)
    if evidence['state'] == 'unavailable' and kind != 'attendance':
        return _response({'error': 'Saved meeting evidence is temporarily unavailable.'}, 503)
    if kind == 'transcript':
        content = (evidence['transcript'] or {}).get('content')
        content_type, extension = 'text/plain; charset=utf-8', 'txt'
    elif kind == 'analysis':
        report = next((row for row in evidence['analyses'] if row['id'] == request.GET.get('analysisId')
                       and row['status'] == 'completed' and row['report'] is not None), None)
        content = json.dumps(report['report'], ensure_ascii=False, indent=2) if report else None
        content_type, extension = 'application/json; charset=utf-8', 'json'
    else:
        # Use the drawer's same precedence: verified local, then saved source.
        attendance = local_attendance
        if not attendance or attendance['state'] != 'available':
            attendance = evidence['attendance']
        content = json.dumps(attendance, ensure_ascii=False, indent=2) if attendance and attendance['state'] == 'available' else None
        content_type, extension = 'application/json; charset=utf-8', 'json'
    if content is None:
        return _response({'error': 'No saved file was found for this meeting.'}, 404)
    response = HttpResponse(content, content_type=content_type)
    response['Content-Disposition'] = f'attachment; filename="coaching-{kind}.{extension}"'
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@require_GET
@require_access(ACCESS_CURRICULUM, ACCESS_COACH)
@xframe_options_sameorigin
def coaching_saved_evidence_pdf(request):
    record, failure = _authorised_record(request)
    if failure is not None:
        return failure
    kind = request.GET.get('kind')
    if kind not in ('transcript', 'analysis'):
        return _response({'error': 'Choose a transcript or saved report PDF.'}, 400)
    try:
        job = source_details(record)
        evidence = _saved_session_evidence(request, record, job, part='pdf')
        if kind == 'transcript' and not evidence['transcript'] and request.GET.get('checkMicrosoft') == '1':
            evidence = check_microsoft_transcript(record, job, evidence)
        if evidence['state'] == 'unavailable' or (kind == 'transcript' and not evidence['transcript']
                and (evidence.get('transcriptCheck') or {}).get('state') == 'unavailable'):
            return _response({'error': 'This PDF could not be prepared because its saved evidence is unavailable. Please retry.', 'code': 'pdf_evidence_unavailable'}, 503)
        analysis = next((row for row in evidence['analyses'] if row['id'] == request.GET.get('analysisId')
                         and row['status'] == 'completed' and row['report'] is not None), None) if kind == 'analysis' else None
        if evidence['state'] != 'matched' or (kind == 'transcript' and not evidence['transcript']) or (kind == 'analysis' and not analysis):
            return _response({'error': 'No verified saved evidence is available for this PDF.', 'code': 'pdf_not_found'}, 404)
        from coach_api.recordings_pdf import evidence_pdf
        content = evidence_pdf(record, evidence, kind=kind, analysis=analysis)
    except DatabaseError:
        return _response({'error': 'Saved PDF evidence is temporarily unavailable.', 'code': 'pdf_evidence_unavailable'}, 503)
    except Exception as failure:
        log.warning('Coaching PDF rendering failed (%s).', type(failure).__name__)
        return _response({'error': 'This PDF could not be prepared. Please retry.', 'code': 'pdf_render_failed'}, 503)
    response = HttpResponse(content, content_type='application/pdf')
    disposition = 'inline' if request.GET.get('preview') == '1' else 'attachment'
    response['Content-Disposition'] = f'{disposition}; filename="coaching-{kind}.pdf"'
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    response['Content-Length'] = str(len(content))
    response['Content-Security-Policy'] = "frame-ancestors 'self'"
    return response
