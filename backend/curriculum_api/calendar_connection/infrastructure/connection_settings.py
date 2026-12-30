"""Check where a calendar connection may come from and read the Microsoft sign-in settings
it needs: allowed browser origins, the registered callback and the tenant of the
imported link.
"""
from urllib.parse import urlsplit

from django.conf import settings

from curriculum_api.calendar_connection.domain.connection_rules import CalendarConnectionError
from curriculum_api.calendar_connection.infrastructure.credential_sealing import _cipher
from curriculum_api.teams_imported_participants import GUID, join_context, text


def _origin(value):
    try:
        url = urlsplit(text(value))
        local = url.hostname in {'localhost', '127.0.0.1', '::1'}
        if (url.username or url.password or not url.hostname or
                (url.scheme != 'https' and not (settings.DEBUG and local and url.scheme == 'http'))):
            return ''
        # Accessing port also rejects invalid/out-of-range ports.
        _ = url.port
        return f'{url.scheme}://{url.netloc}'.lower()
    except ValueError:
        return ''


def _frontend_origin(request):
    from login.invitations import frontend_base_url
    own = _origin(request.build_absolute_uri('/'))
    supplied = text(request.headers.get('Origin'))
    requested = _origin(supplied) if supplied else own
    allowed = {own, _origin(frontend_base_url()), *(_origin(item) for item in settings.CSRF_TRUSTED_ORIGINS)}
    allowed.discard('')
    if not requested or requested not in allowed or (supplied and supplied.rstrip('/').lower() != requested):
        raise CalendarConnectionError('Open the calendar connection from the LMS.', 'calendar_connection_origin', 403)
    return requested


def _configuration(request, series, *, browser_origin=None):
    from coach_api.shared.infrastructure.graph_client import get_graph_settings
    from login.microsoft_sso import config, missing_settings
    value = config()
    if missing_settings():
        raise CalendarConnectionError('Microsoft sign-in must be configured before connecting the original calendar.', status=503)
    _cipher()
    tenant = text(get_graph_settings().get('tenant_id')).lower()
    saved_tenant = join_context(series.get('join_url')).get('Tid', '').lower()
    if not GUID.fullmatch(tenant) or not saved_tenant or tenant != saved_tenant:
        raise CalendarConnectionError('The imported link must belong to the configured Microsoft tenant before it can be connected.')
    callback = urlsplit(value['callback'])
    callback_origin = _origin(value['callback'])
    if (not callback_origin or callback.query or callback.fragment or
            not callback.path.endswith('/login_api/microsoft/callback/')):
        raise CalendarConnectionError('The registered Microsoft sign-in callback is not valid for calendar connection.', status=503)
    # Compare the browser's cookie host, not the upstream HTTP Host. The local
    # Vite proxy rewrites localhost:3000 to 127.0.0.1:8000 on both API routes.
    # Connect supplies an allowlisted Origin; callback/access supply only the
    # origin kept in their encrypted, session-bound record. A disconnected GET
    # has no browser Origin and only reports configuration readiness here.
    if browser_origin is not None:
        origin = _origin(browser_origin)
        if not origin or origin != browser_origin:
            raise CalendarConnectionError('The calendar browser origin could not be verified. Reconnect from the LMS.', 'calendar_connection_origin', 403)
        if callback.hostname != urlsplit(origin).hostname:
            raise CalendarConnectionError('Open the LMS on the Microsoft sign-in callback host to connect this calendar. The current browser host cannot share its staff session with that callback.', status=503)
    return {**value, 'tenant': tenant, 'callbackOrigin': callback_origin}
