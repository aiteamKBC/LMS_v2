"""Delegated access to an imported meeting's original calendar.

Reuses the registered Microsoft SSO callback, but never signs somebody into the
LMS or changes a meeting. Personal connections stay session/series-bound and
short-lived. Administrators may explicitly establish renewable, encrypted
organization delegation for group calendars, shared by authorised staff.

The connection rules, credential sealing, sign-in settings, Microsoft identity
checks and HTTP helpers live in ``curriculum_api/calendar_connection/`` and are
re-exported here. ``_series`` (it reads through ``views``), the access check and
the three endpoints stay in this file. They are the only callers of the names
tests patch on this module (``_series``, ``_configuration``,
``_frontend_origin``, ``_exchange``), so those patches still reach them without
attribute forwarding.
"""
import base64
import hashlib
import json
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

import httpx
from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from login.permissions import require_role
from login.security import hash_token, tokens_equal

from .teams_imported_participants import text

from .calendar_connection.domain.connection_rules import (  # noqa: F401 - compatibility exports
    ACCESS_TTL,
    AUTHORITY,
    CalendarConnectionError,
    NONCE_COOKIE,
    SCOPES,
    STATE_PREFIX,
    STATE_SALT,
    STATE_TTL,
    _access_key,
    _oauth_error,
    _series_binding,
)
from .calendar_connection.infrastructure.credential_sealing import (  # noqa: F401 - compatibility exports
    _cipher,
    _seal,
    _unseal,
)
from .calendar_connection.infrastructure.connection_settings import (  # noqa: F401 - compatibility exports
    _configuration,
    _frontend_origin,
    _origin,
)
from .calendar_connection.infrastructure.microsoft_identity import (  # noqa: F401 - compatibility exports
    _decode64,
    _exchange,
    _verified_id_claims,
)
from .calendar_connection.api.connection_http import (  # noqa: F401 - compatibility exports
    _actor_binding,
    _completion,
    _error,
)


def _series(live_id):
    from . import views as v
    rows = v.authoring_fetch_all(v.LIVE_SESSIONS_TABLE, 'id = %s', [live_id], ensure_tables=False)
    if not rows:
        raise CalendarConnectionError('Imported meeting not found.', 'not_found', 404)
    item = rows[0]
    if text(item.get('meeting_type')) != 'linked-external' or text(item.get('status')) != 'active':
        raise CalendarConnectionError('Connect only an active imported Teams series.', 'not_imported')
    return item


def delegated_calendar_access(request, live_session_id):
    """Return a server-only credential dict, or None; never return it as JSON.

    actorId is the verified Microsoft user object ID. lmsAccountId identifies
    the existing LMS actor. All callers still need to prove original calendar
    ownership and the exact master/link before permitting a calendar write.
    """
    binding = _actor_binding(request)
    encrypted = cache.get(_access_key(binding, live_session_id))
    if not encrypted:
        return None
    record = _unseal(encrypted)
    if (not record or record.get('expires', 0) <= time.time() + 30
            or record.get('binding') != binding or not record.get('origin')):
        return None
    series = _series(live_session_id)
    cfg = _configuration(request, series, browser_origin=record['origin'])
    if (record.get('seriesBinding') != _series_binding(series) or
            record.get('tenant') != cfg['tenant'] or record.get('clientId') != cfg['client_id']):
        return None
    return {
        'accessToken': record['accessToken'], 'actorId': record['actorId'],
        'tenantId': record['tenant'],
        'lmsAccountId': binding['account'], 'scopes': record['scopes'],
        'expiresAt': datetime.fromtimestamp(record['expires'], timezone.utc).isoformat(),
        'calendarKind': record['calendarKind'],
        'accountName': record['accountName'], 'accountEmail': record['accountEmail'],
    }


@never_cache
@require_role('admin', 'staff')
@require_GET
def imported_calendar_connection(request, live_session_id):
    try:
        series = _series(live_session_id)
        cfg = _configuration(request, series)
        if request.GET.get('organization') == '1':
            from . import teams_organization_calendar as organization
            _actor_binding(request)
            applicable = organization.group_calendar(series)
            info = organization.status(cfg) if applicable else {
                'connected': False, 'available': False, 'state': 'not_applicable', 'message': ''}
            return JsonResponse({'configured': True, 'calendarKind': 'group', 'applicable': applicable,
                                 'organizationManaged': info['connected'],
                                 'canManageOrganization': request.login_account.role == 'admin', **info})
        access = delegated_calendar_access(request, live_session_id)
        public = {name: access[name] for name in
                  ('expiresAt', 'calendarKind', 'accountName', 'accountEmail')} if access else {}
        return JsonResponse({'configured': True, 'connected': bool(access),
                             'callbackOrigin': cfg['callbackOrigin'], **public,
                             'message': ('Connected for this staff session. Preview verifies original calendar access.' if access else
                                         'Connect the Microsoft account that can manage the original calendar.')})
    except CalendarConnectionError as exc:
        if exc.status in {403, 404} or request.GET.get('organization') == '1':
            return _error(exc)
        return JsonResponse({'configured': False, 'connected': False, 'message': str(exc)})
    except DatabaseError:
        return JsonResponse({'error': 'The calendar connection could not be read. Retry.'}, status=503)


@never_cache
@require_role('admin', 'staff')
@require_POST
def imported_calendar_connect(request, live_session_id):
    """Begin interactive consent. Django CSRF protection remains enabled."""
    try:
        if len(request.body) > 4096:
            raise ValueError()
        payload = json.loads(request.body or b'{}')
        kind = payload.get('calendarKind', 'group') if isinstance(payload, dict) else ''
        managed = payload.get('organizationManaged', False) if isinstance(payload, dict) else False
        action = payload.get('action', 'connect') if isinstance(payload, dict) else ''
        if kind not in SCOPES or not isinstance(managed, bool) or action not in ('connect', 'disconnect'):
            raise ValueError()
        binding = _actor_binding(request)
        series = _series(live_session_id)
        origin = _frontend_origin(request)
        cfg = _configuration(request, series, browser_origin=origin)
        revision = ''
        if managed:
            from . import teams_organization_calendar as organization
            organization.require_admin(request)
            if kind != 'group' or not organization.group_calendar(series):
                raise CalendarConnectionError('The organization connection is for original Microsoft group calendars only.')
            if action == 'disconnect':
                revision = payload.get('organizationRevision')
                if not isinstance(revision, str) or not revision or len(revision) > 128:
                    raise ValueError()
                organization.disconnect(request, cfg, revision)
                return JsonResponse({'disconnected': True, 'organizationManaged': False})
            revision = organization.begin(request, cfg)
        elif action != 'connect':
            raise ValueError()
        nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        nonce_hash = hash_token(nonce)
        # oid is required below to bind /me to the verified identity. Microsoft
        # emits that ID-token claim only when the OIDC profile scope is asked for.
        scope = organization.OAUTH_SCOPE if managed else f'openid profile User.Read {SCOPES[kind]}'
        pending = {'binding': binding, 'liveId': str(live_session_id), 'seriesBinding': _series_binding(series),
                   'origin': origin, 'tenant': cfg['tenant'], 'clientId': cfg['client_id'],
                   'callback': cfg['callback'], 'calendarKind': kind, 'scope': scope,
                   'verifier': verifier, 'oidcNonce': secrets.token_urlsafe(32)}
        if managed:
            pending.update(organizationManaged=True, organizationRevision=revision)
        encrypted = _seal(pending)
        cache.set('teams-calendar:pending:' + nonce_hash, encrypted, STATE_TTL)
        if cache.get('teams-calendar:pending:' + nonce_hash) != encrypted:
            raise CalendarConnectionError('The temporary calendar connection could not be stored. Retry.', status=503)
        state = STATE_PREFIX + signing.dumps({'n': nonce_hash}, salt=STATE_SALT)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        query = urlencode({'client_id': cfg['client_id'], 'redirect_uri': cfg['callback'],
                           'response_type': 'code', 'response_mode': 'query', 'scope': scope,
                           'state': state, 'nonce': pending['oidcNonce'], 'prompt': 'select_account',
                           'code_challenge': challenge, 'code_challenge_method': 'S256'})
        response = JsonResponse({'authorizationUrl': f'{AUTHORITY}/{cfg["tenant"]}/oauth2/v2.0/authorize?{query}',
                                 'callbackOrigin': cfg['callbackOrigin']})
        response.set_cookie(NONCE_COOKIE, nonce, max_age=STATE_TTL, httponly=True, path='/',
                            secure=getattr(settings, 'SESSION_COOKIE_SECURE', not settings.DEBUG), samesite='Lax')
        return response
    except (ValueError, TypeError, UnicodeDecodeError):
        return JsonResponse({'error': 'Choose a user or group calendar connection.'}, status=400)
    except CalendarConnectionError as exc:
        return _error(exc)
    except DatabaseError:
        return JsonResponse({'error': 'The imported meeting could not be read. Retry.'}, status=503)


@never_cache
@require_GET
def imported_calendar_callback(request):
    """Dispatch target for only our prefixed state at the existing SSO callback."""
    origin, live_id = '', ''
    try:
        state = text(request.GET.get('state'))
        if not state.startswith(STATE_PREFIX):
            raise CalendarConnectionError('The calendar connection could not be verified.')
        signed = signing.loads(state[len(STATE_PREFIX):], salt=STATE_SALT, max_age=STATE_TTL)
        nonce_hash = text(signed.get('n'))
        nonce = text(request.COOKIES.get(NONCE_COOKIE))
        if not nonce or not tokens_equal(hash_token(nonce), nonce_hash):
            raise CalendarConnectionError('Reconnect the calendar from the same browser window.')
        key = 'teams-calendar:pending:' + nonce_hash
        pending = _unseal(cache.get(key))
        if not pending or pending.get('binding') != _actor_binding(request):
            raise CalendarConnectionError('This calendar connection expired or belongs to another staff session.')
        origin, live_id = pending['origin'], pending['liveId']
        series = _series(live_id)
        cfg = _configuration(request, series, browser_origin=origin)
        if (pending['seriesBinding'] != _series_binding(series) or
                pending['tenant'] != cfg['tenant'] or pending['clientId'] != cfg['client_id'] or
                pending['callback'] != cfg['callback']):
            raise CalendarConnectionError('The imported meeting or Microsoft connection changed. Start again.')
        if pending.get('organizationManaged'):
            from . import teams_organization_calendar as organization
            organization.require_admin(request)
        if not cache.add('teams-calendar:used:' + nonce_hash, True, STATE_TTL):
            raise CalendarConnectionError('This calendar connection has already been used. Start again.')
        cache.delete(key)
        if request.GET.get('error'):
            raise _oauth_error(request.GET, pending['calendarKind'])
        code = text(request.GET.get('code'))
        if not code:
            raise CalendarConnectionError('Microsoft did not return a calendar authorization code.')
        access, ttl = _exchange(code, cfg, pending)
        if pending.get('organizationManaged'):
            from .teams_imported_calendar_update import CalendarClient, original_master, verify_master, Blocked, GraphRefusal
            candidate = {**access, 'mode': 'delegated', 'tenantId': cfg['tenant']}
            try:
                with CalendarClient(candidate) as client:
                    _, master = original_master(series, client)
                    verify_master(master, series['join_url'])
            except (Blocked, GraphRefusal) as exc:
                raise CalendarConnectionError('The connected account could not verify this original group calendar. '
                                              'No organization connection was saved.', 'organization_calendar_original_access') from exc
            organization.save(request, cfg, access, pending['organizationRevision'])
            return _completion(True, 'Organization calendar connected. Authorised staff use it automatically; no meeting was changed.',
                               origin=origin, live_id=live_id)
        access.update(binding=pending['binding'], seriesBinding=pending['seriesBinding'],
                      tenant=cfg['tenant'], clientId=cfg['client_id'], origin=origin)
        encrypted = _seal(access)
        access_key = _access_key(pending['binding'], live_id)
        cache.set(access_key, encrypted, ttl)
        if cache.get(access_key) != encrypted:
            raise CalendarConnectionError('The temporary connection could not be stored. Retry.')
        return _completion(True, 'Microsoft calendar connected for this staff session. No meeting was changed.', origin=origin, live_id=live_id)
    except CalendarConnectionError as exc:
        message = str(exc)
    except (signing.BadSignature, ValueError, TypeError, KeyError, AttributeError, httpx.HTTPError, DatabaseError):
        message = 'The Microsoft calendar connection could not be completed. Retry from the LMS; no calendar was changed.'
    return _completion(False, message, origin=origin, live_id=live_id)
