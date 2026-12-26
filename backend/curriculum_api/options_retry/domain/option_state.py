"""Where a meeting stands with Microsoft: read the unapplied-options marker saved on a
series (or an additional week meeting's sentence) into saved, pending or failed, with
the summary the page shows.
"""
from __future__ import annotations

from curriculum_api.teams_meeting_options_policy import (
    ALL_GROUPS,
    NOT_APPLIED,
    ROLES,
    SETTINGS,
    json_list,
)


#: How an additional week meeting words its unapplied-options warning (it saves
#: its warnings as sentences, not markers).
WEEK_MEETING_MARKERS = ('did not apply its lobby', 'has not applied this meeting')
UNVERIFIED = 'teams_calendar_unverified'
SAVED, PENDING, FAILED = 'saved', 'pending', 'failed'


def _text(value):
    return str(value or '').strip()


def _is_week_marker(item):
    message = item if isinstance(item, str) else (item or {}).get('message') if isinstance(item, dict) else ''
    return any(marker in _text(message) for marker in WEEK_MEETING_MARKERS)


def _is_marker(item):
    return (isinstance(item, dict) and item.get('code') == NOT_APPLIED) or _is_week_marker(item)


def pending_state(warnings):
    """The unapplied option groups saved on a series, and what Microsoft last said.

    Reads both the structured marker and an additional week meeting's sentence.
    A marker that names no groups means every group is unapplied.
    """
    groups, marker, graph_error, requested = set(), None, None, {}
    for item in json_list(warnings) if not isinstance(warnings, list) else warnings:
        if not _is_marker(item):
            continue
        if isinstance(item, dict):
            named = item.get('groups')
            groups |= ({group for group in named if group in ALL_GROUPS}
                       if isinstance(named, list) and named else set(ALL_GROUPS))
            marker = marker or item
            if isinstance(item.get('graphError'), dict) and not graph_error:
                graph_error = item['graphError']
            if isinstance(item.get('requested'), dict) and not requested:
                requested = item['requested']
        else:
            groups |= set(ALL_GROUPS)
            marker = marker or {'message': _text(item)}
    return {'groups': groups, 'marker': marker, 'graphError': graph_error, 'requested': requested}


def microsoft_update_summary(warnings, verified=False):
    """``{state, pendingGroups, lastError, retryable, verification, message}`` for one series' saved warnings.

    ``verification`` keeps three facts apart: ``read_back`` (Microsoft's
    read-back just showed the values -- only Retry establishes this),
    ``accepted`` (Microsoft accepted the last write and nothing is pending, but
    nobody has read it back since) and ``not_applied``.
    """

    items = json_list(warnings) if not isinstance(warnings, list) else warnings
    pending = pending_state(items)
    unverified = next((item for item in items if isinstance(item, dict) and item.get('code') == UNVERIFIED), None)
    error = pending['graphError'] if isinstance(pending['graphError'], dict) else None
    refused = bool(error and error.get('status'))
    if pending['groups']:
        state = FAILED if refused else PENDING
        names = {SETTINGS: 'lobby, recording, transcription and language', ROLES: 'presenter and co-organiser roles'}
        what = ' and '.join(names[group] for group in sorted(pending['groups']))
        message = (f'Microsoft refused this meeting’s {what}. Invitations and dates are saved.' if refused else
                   f'This meeting’s {what} are waiting for Microsoft. Invitations and dates are saved.')
    elif unverified:
        state = FAILED
        message = ('The last save could not be confirmed with Microsoft. Update the Teams calendar again to finish it.')
    elif verified:
        state, message = SAVED, 'Microsoft’s read-back shows the meeting settings saved here.'
    else:
        state, message = SAVED, ('Microsoft accepted the last update of these meeting settings. '
                                 'Nothing is waiting to be retried.')
    return {
        'state': state,
        'pendingGroups': sorted(pending['groups']),
        'lastError': ({key: error.get(key) for key in ('status', 'code', 'message', 'requestId', 'at')}
                      if error else None),
        # Retry only ever re-sends the meeting options. A save that could not
        # be confirmed is finished with the calendar update itself.
        'retryable': bool(pending['groups']),
        'verification': ('not_applied' if pending['groups'] or unverified
                         else 'read_back' if verified else 'accepted'),
        'message': message,
    }
