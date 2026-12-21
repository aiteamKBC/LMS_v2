"""Session attachments reuse saved artifacts and the existing authorized file routes.

No curriculum activities, completion requirements, attendance, or hours are created.
"""
import logging

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST
from login.permissions import require_role

from ...meetings.infrastructure.session_attachment_policy import AttachmentError, settings_payload
from ...meetings.infrastructure.session_attachment_files import prepare_file, save_file

__all__ = ['AttachmentError', 'log', 'prepare_file', 'save_file', 'settings_payload', 'upload_attachment']

log = logging.getLogger(__name__)


@require_POST
@csrf_protect
@require_role('admin', 'staff')
def upload_attachment(request, series_id, session_number):
    from ...session_results import read
    if settings_payload()['storageProvider'] == 'unavailable':
        return JsonResponse({'error': 'Session attachment storage needs configuration.'}, status=503)
    rows = read('''SELECT o.id,o.live_session_id FROM curriculum.live_session_occurrences o
        JOIN curriculum.live_sessions s ON s.id=o.live_session_id
        WHERE o.live_session_id=%s AND o.session_number=%s
        AND lower(coalesce(o.status,'')) NOT IN ('cancelled','canceled','deleted','failed','superseded')
        AND lower(coalesce(s.status,'')) NOT IN ('cancelled','canceled','deleted','failed','superseded')''',
        [series_id, session_number])
    if len(rows) != 1:
        return JsonResponse({'error': 'Session not found.'}, status=404)
    files = request.FILES.getlist('file')
    if len(files) != 1:
        return JsonResponse({'error': 'Choose one session attachment.'}, status=400)
    try:
        ident = save_file(rows[0], files[0], files[0].name)
        response = JsonResponse({'id': ident, 'state': 'ready'}, status=201)
        response['Cache-Control'] = 'private, no-store'
        return response
    except AttachmentError as error:
        return JsonResponse({'error': str(error)}, status=400)
    except Exception as error:
        log.warning('Session attachment upload unavailable (%s).', type(error).__name__)
        return JsonResponse({'error': 'Session attachments are temporarily unavailable.'}, status=503)
