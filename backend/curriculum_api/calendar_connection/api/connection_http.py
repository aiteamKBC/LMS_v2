"""HTTP pieces of the calendar connection flow: the staff session a connection is bound to,
the JSON refusal, and the page that closes the Microsoft sign-in window.
"""
import html
import json
import secrets

from django.http import HttpResponse, JsonResponse

from curriculum_api.calendar_connection.domain.connection_rules import (
    CalendarConnectionError,
    NONCE_COOKIE,
)
from login.sessions import authenticate_request


def _error(exc):
    return JsonResponse({'error': str(exc), 'code': exc.code}, status=exc.status)


def _actor_binding(request):
    account = authenticate_request(request)
    session = getattr(request, 'login_session', None)
    if not account or account.role not in {'admin', 'staff'} or not session:
        raise CalendarConnectionError('Sign in to the same staff session before connecting this calendar.',
                                      'calendar_connection_session', 403)
    return {'account': str(account.pk), 'session': str(session.pk)}


def _completion(ok, message, *, origin='', live_id=''):
    payload = {'type': 'lms:teams-calendar-connected', 'liveSessionId': live_id, 'ok': bool(ok)}
    if not ok:
        payload['error'] = message
    script = ''
    script_nonce = secrets.token_urlsafe(24)
    if origin:
        safe_payload = json.dumps(payload).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
        script = (f'<script nonce="{script_nonce}">if(window.opener){{window.opener.postMessage('
                  f'{safe_payload},{json.dumps(origin)});window.close();}}</script>')
    response = HttpResponse('<!doctype html><meta charset="utf-8"><title>Calendar connection</title>'
                            '<p>' + html.escape(message) + '</p><p>You can close this window.</p>' + script)
    response['Cache-Control'] = 'no-store, private'
    response['Pragma'] = 'no-cache'
    response['Referrer-Policy'] = 'no-referrer'
    response['X-Frame-Options'] = 'DENY'
    response['Content-Security-Policy'] = f"default-src 'none'; script-src 'nonce-{script_nonce}'; frame-ancestors 'none'; base-uri 'none'"
    response.delete_cookie(NONCE_COOKIE, path='/')
    return response
