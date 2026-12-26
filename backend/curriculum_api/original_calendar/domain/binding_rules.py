"""When an imported meeting's saved original-calendar binding may be trusted: the error
raised when an imported calendar has not entered its verified owner transport, and the
check that a previously proved owner path still names this meeting, owner and event
(read-only recovery only).
"""
from __future__ import annotations

from urllib.parse import quote, urlsplit

from curriculum_api.teams_cancellation_checks import CalendarStateError


class OriginalCalendarRequired(CalendarStateError):
    """An imported calendar must first enter its verified owner transport."""


def saved_binding(series, snapshot, access):
    """Previously proved owner path, usable only for read-only recovery."""
    binding = snapshot.get('originalCalendar') or {}
    path = str(binding.get('path') or '')
    owner_kind = 'group' if path.startswith('groups/') else 'user' if path.startswith('users/') else ''
    if (binding.get('liveId') == str(series['id']) and binding.get('joinUrl') == series.get('join_url')
            and binding.get('organizer') == series.get('organizer_email')
            and binding.get('eventId') == series.get('graph_event_id') and binding.get('eventId')
            and owner_kind == access.get('calendarKind', 'user')
            and path.endswith('/events/' + quote(binding['eventId'], safe=''))
            and len(path.split('/')) == 4 and not urlsplit(path).query):
        return path
    return None
