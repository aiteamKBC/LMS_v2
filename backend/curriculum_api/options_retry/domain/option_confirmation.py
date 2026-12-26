"""What Microsoft's read-back must show for the option groups asked for, how a read-back is
compared with it, and which Teams meetings a series owns.
"""
from __future__ import annotations

from curriculum_api.options_retry.domain.option_state import _text
from curriculum_api.teams_meeting_options_policy import ROLES, SETTINGS


def expected_options(groups, settings, roles, lobby_values):
    """What Microsoft's read-back must show once these groups are applied."""

    expected = {}
    if SETTINGS in groups:
        recording = _text(settings.get('recording')).lower() or 'none'
        lobby = _text(settings.get('lobby_bypass')).lower() or 'invited'
        expected.update({
            'allowRecording': recording != 'none',
            'recordAutomatically': recording != 'none',
            'allowTranscription': recording == 'record-transcribe',
            'lobbyScope': lobby_values.get(lobby, lobby_values.get('invited', 'invited')),
            'spokenLanguage': _text(settings.get('spoken_language')) or 'en-GB',
        })
    if ROLES in groups:
        co = [_text(email).casefold() for email in roles.get('co_organizers') or () if _text(email)]
        presenters = [_text(email).casefold() for email in roles.get('presenters') or ()
                      if _text(email) and _text(email).casefold() not in co]
        expected['roles'] = {**{email: 'presenter' for email in presenters}, **{email: 'coorganizer' for email in co}}
    return expected


def confirm_options(meeting, expected):
    """Compare Microsoft's read-back with what was asked for.

    Returns ``(confirmed_groups, problems)``. A value Microsoft does not return
    is unconfirmed, never assumed. The spoken language is compared only when
    Microsoft returns it (not every tenant exposes it on a read).
    """
    meeting = meeting if isinstance(meeting, dict) else {}
    problems, confirmed = [], set()
    if 'allowRecording' in expected:
        before = len(problems)
        for key in ('allowRecording', 'recordAutomatically', 'allowTranscription'):
            if key not in meeting:
                problems.append(f'Microsoft did not return {key}.')
            elif bool(meeting.get(key)) != expected[key]:
                problems.append(f'Microsoft holds {key}={str(bool(meeting.get(key))).lower()}.')
        scope = _text((meeting.get('lobbyBypassSettings') or {}).get('scope'))
        if not scope:
            problems.append('Microsoft did not return the lobby setting.')
        elif scope.casefold() != _text(expected['lobbyScope']).casefold():
            problems.append(f'Microsoft holds lobby={scope}.')
        language = _text(meeting.get('meetingSpokenLanguageTag'))
        if language and language.casefold() != _text(expected['spokenLanguage']).casefold():
            problems.append(f'Microsoft holds language={language}.')
        if len(problems) == before:
            confirmed.add(SETTINGS)
    if 'roles' in expected:
        attendees = (meeting.get('participants') or {}).get('attendees')
        if not isinstance(attendees, list):
            problems.append('Microsoft did not return the meeting’s participants.')
        else:
            held = {_text(item.get('upn') or ((item.get('identity') or {}).get('user') or {}).get('userPrincipalName')
                          ).casefold(): _text(item.get('role')).casefold()
                    for item in attendees if isinstance(item, dict)}
            wrong = [email for email, role in expected['roles'].items() if held.get(email) != role]
            if wrong:
                problems.append(f'Microsoft does not hold the requested role for {len(wrong)} '
                                f'{"person" if len(wrong) == 1 else "people"}.')
            else:
                confirmed.add(ROLES)
    return confirmed, problems


def meetings_of(series, manifest, occurrences):
    """Every Teams meeting this series owns: the series meeting, each weekday's, each standalone session's.

    Keyed by join link, so one meeting is never written twice.
    """
    seen, meetings = set(), []

    def add(join_url, online_meeting_id, label):
        join_url, online_meeting_id = _text(join_url), _text(online_meeting_id)
        key = join_url or online_meeting_id
        if key and key not in seen:
            seen.add(key)
            meetings.append({'joinUrl': join_url, 'onlineMeetingId': online_meeting_id, 'label': label})

    add(series.get('join_url'), series.get('online_meeting_id'), 'series')
    for entry in manifest or ():
        if isinstance(entry, dict):
            add(entry.get('joinUrl'), entry.get('onlineMeetingId'), f"day-{_text(entry.get('day'))}")
    series_event = _text(series.get('graph_event_id'))
    for row in occurrences or ():
        event_id = _text(row.get('graph_event_id'))
        if event_id and event_id != series_event and _text(row.get('status')).lower() not in {'cancelled', 'superseded'}:
            add(row.get('join_url'), row.get('online_meeting_id'), f"session-{_text(row.get('session_number'))}")
    return meetings
