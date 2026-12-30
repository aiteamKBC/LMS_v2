"""The rules of a delegated calendar connection: its fixed names and lifetimes, the scope
each calendar kind asks for, the refusal it raises, how a Microsoft OAuth error becomes
that refusal, and the keys that bind a credential to one series and one staff session.
"""
import hashlib
import json
import re

from curriculum_api.teams_imported_participants import text


STATE_PREFIX = 'teams-calendar:'
STATE_SALT = 'imported-teams-calendar-connect-v1'
NONCE_COOKIE = 'kbc_teams_calendar_nonce'
STATE_TTL = 600
ACCESS_TTL = 900
AUTHORITY = 'https://login.microsoftonline.com'
SCOPES = {'group': 'Group.ReadWrite.All', 'user': 'Calendars.ReadWrite'}


class CalendarConnectionError(RuntimeError):
    def __init__(self, message, code='calendar_connection_unavailable', status=409):
        super().__init__(message)
        self.code, self.status = code, status


def _oauth_error(details, kind):
    """Classify by OAuth error; expose only a numeric Microsoft diagnostic.

    Microsoft descriptions can contain account details. AADSTS numbers are
    diagnostic context only, never a basis for authorization or recovery.
    """
    details = details if isinstance(details, dict) else {}
    error = details.get('error')
    code = 'calendar_connection_unavailable'
    if error in {'invalid_client', 'unauthorized_client', 'invalid_request', 'invalid_scope', 'invalid_resource'}:
        message = 'Microsoft rejected the calendar sign-in configuration. Ask the LMS administrator to check its registered app and callback.'
        code = 'calendar_connection_configuration'
    elif error in {'interaction_required', 'login_required', 'account_selection_required'}:
        message = 'Complete Microsoft sign-in and any security checks in the connection window, then reconnect this calendar.'
        code = 'calendar_connection_interaction'
    elif error == 'invalid_grant':
        message = 'The Microsoft sign-in could not be redeemed. Start a fresh calendar connection from the LMS.'
        code = 'calendar_connection_restart'
    elif error == 'temporarily_unavailable':
        message = 'Microsoft sign-in is temporarily unavailable. Retry the calendar connection shortly.'
    else:
        scope = SCOPES.get(kind, SCOPES['group'])
        message = f'Microsoft did not grant this calendar connection. Sign in with an account allowed to manage the original calendar and approve {scope} if requested.'
    numbers = details.get('error_codes')
    diagnostic = next((str(number) for number in numbers[:10] if re.fullmatch(r'[0-9]{4,12}', str(number))), '') if isinstance(numbers, list) else ''
    if not diagnostic:
        match = re.search(r'\bAADSTS([0-9]{4,12})\b', text(details.get('error_description'))[:2048])
        diagnostic = match.group(1) if match else ''
    if diagnostic:
        message += f' (AADSTS{diagnostic})'
    return CalendarConnectionError(message, code)


def _series_binding(series):
    # The same LMS row must not silently lend its credential to a replacement
    # meeting. Oid is only an identity candidate, never proof of calendar ownership.
    value = [text(series.get('id')), text(series.get('join_url')),
             text(series.get('organizer_email')).casefold()]
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


def _access_key(binding, live_id):
    key = json.dumps([binding['account'], binding['session'], str(live_id)])
    return 'teams-calendar:access:' + hashlib.sha256(key.encode()).hexdigest()
