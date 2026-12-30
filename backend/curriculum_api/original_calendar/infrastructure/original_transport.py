"""The request-scoped original calendar: which imported meeting the current request has
verified, the transport that maps the saved organiser's calendar paths onto the verified
owner calendar (refusing writes outside it), and the online-meeting read that falls back
to application access when the calendar sign-in has no OnlineMeetings scope.
"""
from __future__ import annotations

from contextvars import ContextVar
from urllib.parse import quote, urlsplit

import httpx


_original = ContextVar('curriculum_original_calendar', default=None)


def current_calendar():
    return _original.get()


def calendar_authorized(live_id):
    value = current_calendar()
    return bool(value and value.live_id == str(live_id))


def read_original_online(series, access, client):
    """Calendar delegation and online-meeting policy access are independent.

    Use the existing Azure application's read access when the calendar sign-in
    has no OnlineMeetings scope. The ID, join URL and organiser are still proved.
    """
    from curriculum_api.teams_imported_meeting_edit import online_path, read_online
    from curriculum_api.teams_imported_participants import join_context_oid
    from curriculum_api.teams_imported_calendar_update import GraphRefusal
    from coach_api.shared.infrastructure.graph_client import microsoft_graph_request

    path = online_path(series, access)
    if path:
        try:
            return path, read_online(client, series, path)
        except GraphRefusal:
            pass
    owner, identity = join_context_oid(series.get('join_url')), str(series.get('online_meeting_id') or '')
    if not owner or not identity:
        return None, None
    path = 'users/' + quote(owner, safe='') + '/onlineMeetings/' + quote(identity, safe='')
    class ApplicationReader:
        def read(self, target, *, prefer=''):
            return microsoft_graph_request('GET', target, extra_headers={'Prefer': prefer} if prefer else None)
    try:
        return path, read_online(ApplicationReader(), series, path)
    except (RuntimeError, httpx.HTTPError):
        return None, None


class OriginalCalendar:
    def __init__(self, series, access, path, client, *, read_only=False):
        from curriculum_api.teams_imported_participants import join_context_oid
        self.live_id = str(series['id'])
        self.access, self.client = access, client
        self.read_only = read_only
        self.saved_prefix = 'users/' + quote(series['organizer_email'], safe='')
        self.original_prefix = path.rsplit('/events/', 1)[0]
        self.online_owner = join_context_oid(series.get('join_url'))
        self.online_id = str(series.get('online_meeting_id') or '')

    def check_application_request(self, method, path):
        if self.read_only and method.upper() not in ('GET', 'HEAD'):
            raise RuntimeError('This calendar status check cannot send a Microsoft update.')
        parts = urlsplit(path).path.strip('/').split('/')
        if any(part in ('events', 'calendar', 'calendars') for part in parts):
            raise RuntimeError('This request names a different calendar.')
        if method.upper() in ('POST', 'PATCH', 'DELETE') and 'onlineMeetings' in parts:
            expected = ['users', quote(self.online_owner, safe=''), 'onlineMeetings', quote(self.online_id, safe='')]
            if not self.online_owner or not self.online_id or parts != expected or method.upper() == 'POST':
                raise RuntimeError('This request does not identify the original online meeting.')

    def path(self, path):
        # Only the verified calendar is translated. Directory lookups and
        # onlineMeeting options continue to use the existing application API.
        if urlsplit(path).scheme or '\\' in path or '..' in path.split('?', 1)[0].split('/'):
            return None
        relative = path.lstrip('/')
        for owner in (self.saved_prefix, self.original_prefix):
            for resource in ('/events', '/calendar', '/calendars'):
                prefix = owner + resource
                if relative == prefix or relative.startswith(prefix + '/') or relative.startswith(prefix + '?'):
                    return self.original_prefix + relative[len(owner):]
        return None

    def request(self, method, path, *, payload=None, headers=None):
        if self.read_only and method.upper() not in ('GET', 'HEAD'):
            raise RuntimeError('This calendar status check cannot send a Microsoft update.')
        mapped = self.path(path)
        if mapped is None:
            raise RuntimeError('The request does not belong to the verified original calendar.')
        # Updating an existing module must never replace its original meeting.
        if method.upper() == 'POST' and mapped.split('?', 1)[0].endswith('/events'):
            raise RuntimeError('Creating a replacement meeting is not part of this original calendar update.')
        response = self.client.client.request(method, mapped, json=payload, headers=headers)
        if response.status_code >= 400:
            raise RuntimeError('Microsoft refused the original calendar request (HTTP %s).' % response.status_code)
        if response.status_code == 204 or not response.content:
            return {}
        value = response.json()
        if not isinstance(value, dict):
            raise RuntimeError('Microsoft returned an unreadable original calendar response.')
        return value

    def read(self, path, *, prefer=''):
        from curriculum_api.teams_cancellation_checks import CalendarStateError
        mapped = self.path(path)
        if mapped is None:
            raise CalendarStateError('The calendar read is outside the verified original calendar.')
        response = self.client.client.get(mapped, headers={'Prefer': prefer} if prefer else None)
        if response.status_code == 404 and '/events/' in mapped and '/instances' not in mapped:
            if response.json().get('error', {}).get('code') == 'ErrorItemNotFound':
                return None
        if response.status_code != 200:
            raise CalendarStateError('Microsoft did not allow reading the original calendar.')
        value = response.json()
        if not isinstance(value, dict):
            raise CalendarStateError('Microsoft returned an unreadable original calendar.')
        return value
