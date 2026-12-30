"""Re-send a series' pending option groups to every meeting it owns, read each one back,
and save what is still waiting. The curriculum views module and the Graph request are
passed in.
"""
from __future__ import annotations

import inspect
import json
from datetime import datetime, timezone

from curriculum_api.options_retry.domain.option_confirmation import (
    confirm_options,
    expected_options,
    meetings_of,
)
from curriculum_api.options_retry.domain.option_state import (
    _is_marker,
    _text,
    microsoft_update_summary,
    pending_state,
)
from curriculum_api.teams_meeting_options_policy import SETTINGS, json_list, pending_warning


def retry_options(v, graph_request, live_session_id, *, record_failure=None, now=None):
    """Re-send a series' pending option groups and confirm them. Returns ``(body, status)``.

    ``v`` is the curriculum views module (injected so this can be tested
    without Django or Microsoft).
    """
    if record_failure is None:
        from curriculum_api.teams_graph_failure_log import record_graph_failure as record_failure
    from curriculum_api.teams_graph_failure_log import OPTIONS_CONFIRM, OPTIONS_PATCH, OPTIONS_RESOLVE

    now = now or datetime.now(timezone.utc)
    rows = v.authoring_fetch_all(v.LIVE_SESSIONS_TABLE, 'id = %s', [live_session_id])
    if not rows:
        return {'error': 'Live session series not found.', 'code': 'not_found'}, 404
    series = rows[0]
    if _text(series.get('status')).lower() == 'cancelled':
        return {'error': 'This Teams calendar is cancelled. Nothing was sent.', 'code': 'cancelled'}, 409
    warnings = json_list(series.get('warnings'))
    pending = pending_state(warnings)
    groups = set(pending['groups'])
    if not groups:
        return {'retried': [], 'microsoftUpdate': microsoft_update_summary(warnings),
                'message': 'Nothing is waiting for Microsoft on this meeting. Nothing was sent.'}, 200

    organizer = _text(series.get('organizer_email')) or v.teams_meeting_default_organizer()
    stored = {'recording': _text(series.get('recording')).lower() or 'none',
              'lobby_bypass': _text(series.get('lobby_bypass')).lower() or 'invited',
              'spoken_language': _text(series.get('spoken_language')) or 'en-GB'}
    # The settings the author asked for when Microsoft refused them. Without
    # them only the settings saved here can be re-sent -- said plainly below.
    requested = {**stored, **{key: _text(value) for key, value in (pending['requested'] or {}).items()
                              if key in stored and _text(value)}}
    requested_unknown = SETTINGS in groups and not pending['requested']
    presenters = v.teams_series_email_list(series.get('presenters'))
    co_organizers = v.teams_series_email_list(series.get('co_organizers'))
    attendees = v.teams_series_email_list(series.get('attendees'))
    invited = list(dict.fromkeys([*co_organizers, *presenters, *attendees]))
    expected = expected_options(groups, requested, {'presenters': presenters, 'co_organizers': co_organizers},
                                v.TEAMS_LOBBY_VALUES)

    occurrences = v.authoring_fetch_all(v.LIVE_SESSION_OCCURRENCES_TABLE, 'live_session_id = %s', [live_session_id])
    stored_calendar_series = getattr(v, 'stored_calendar_series', None)
    if stored_calendar_series is None:
        from curriculum_api.teams_weekly_calendar import stored_calendar_series
    meetings = meetings_of(series, stored_calendar_series(series), occurrences)
    if not meetings:
        return {'error': 'This series has no Teams meeting to update yet. Nothing was sent.',
                'code': 'no_meeting'}, 409

    confirmed_everywhere = set(groups)
    results, last_error = [], None
    # Name the series in the failure log when the options PATCH records it itself.
    log_context = ({'live_session_id': live_session_id}
                   if 'live_session_id' in inspect.signature(v.apply_teams_meeting_options).parameters else {})
    for meeting in meetings:
        owner_id = v.teams_online_meeting_owner_id(organizer, meeting['joinUrl'])
        context = {'live_session_id': live_session_id, 'organizer': organizer, 'organizer_object_id': owner_id,
                   'groups': sorted(groups)}
        applied, resolved, option_warnings = v.apply_teams_meeting_options(
            organizer, meeting['joinUrl'], recording=requested['recording'], lobby_bypass=requested['lobby_bypass'],
            spoken_language=requested['spoken_language'], attendees=invited, presenters=presenters,
            co_organizers=co_organizers, online_meeting_id=meeting['onlineMeetingId'], groups=groups, **log_context,
        )
        meeting_id = meeting['onlineMeetingId'] or _text((resolved or {}).get('id'))
        result = {'meeting': meeting['label'], 'accepted': bool(applied), 'confirmed': [], 'problems': []}
        if not applied:
            for item in option_warnings:
                detail = _text(item.get('detail'))
                if not item.get('failureLogged'):
                    record_failure(OPTIONS_PATCH if '/onlineMeetings/' in detail and ' PATCH ' in f' {detail}'
                                   else OPTIONS_RESOLVE, detail or _text(item.get('message')),
                                   online_meeting_id=meeting_id, **context)
                last_error = item
                result['problems'].append(_text(item.get('message')))
            confirmed_everywhere = set()
            results.append(result)
            continue
        # Accepted is not confirmed: read the meeting back.
        try:
            if not meeting_id:
                raise RuntimeError('Microsoft has not exposed this meeting’s ID, so it cannot be read back.')
            held = graph_request('GET', v.teams_meeting_base_path(organizer, meeting_id, meeting['joinUrl']))
            confirmed, problems = confirm_options(held, expected)
        except RuntimeError as exc:
            record_failure(OPTIONS_CONFIRM, str(exc), online_meeting_id=meeting_id, **context)
            confirmed, problems = set(), [f'Microsoft accepted the update, but it could not be read back: {exc}']
        if problems and not last_error:
            last_error = {'detail': '', 'graphError': None, 'message': ' '.join(problems)}
        if problems:
            record_failure(OPTIONS_CONFIRM, ' '.join(problems), online_meeting_id=meeting_id, **context)
        result.update(confirmed=sorted(confirmed), problems=problems)
        confirmed_everywhere &= confirmed
        results.append(result)

    remaining = groups - confirmed_everywhere
    # Written only if nobody saved this meeting while Microsoft was answering:
    # a newer save owns the marker and the settings, and this retry must not
    # put back what it replaced.
    fresh_rows = v.authoring_fetch_all(v.LIVE_SESSIONS_TABLE, 'id = %s', [live_session_id])
    fresh_warnings = json_list((fresh_rows[0] if fresh_rows else {}).get('warnings'))
    superseded = (json.dumps(pending['marker'], sort_keys=True, default=str)
                  != json.dumps(pending_state(fresh_warnings)['marker'], sort_keys=True, default=str))
    if not superseded:
        kept = [item for item in fresh_warnings if not _is_marker(item)]
        update = {'updated_at': now.replace(tzinfo=None)}
        if remaining:
            marker = pending_warning(remaining, last_error or pending['marker'] or {})
            previous = pending['marker'] if isinstance(pending['marker'], dict) else {}
            marker.update({'requested': pending['requested'] or {}, 'attempts': int(previous.get('attempts') or 1) + 1,
                           'lastAttemptAt': now.isoformat()})
            kept.append(marker)
        if SETTINGS in confirmed_everywhere and pending['requested']:
            # Microsoft now holds the requested settings: so does the LMS.
            update.update({'recording': requested['recording'], 'lobby_bypass': requested['lobby_bypass'],
                           'spoken_language': requested['spoken_language']})
        update['warnings'] = v.json_db_value(kept)
        v.update_authoring_rows(v.LIVE_SESSIONS_TABLE, 'id = %s', [live_session_id], update)
        v.invalidate_curriculum_cache()
        summary = microsoft_update_summary(kept, verified=not remaining)
    else:
        summary = microsoft_update_summary(fresh_warnings)

    if superseded:
        message = 'This meeting was saved again while Microsoft was answering. Its latest state is shown.'
    elif not remaining:
        message = ('Microsoft confirmed the meeting settings.' if not requested_unknown else
                   'Microsoft now holds the settings saved here. The settings change Microsoft refused earlier was '
                   'not kept; choose it again in the meeting settings.')
    else:
        message = 'Microsoft did not confirm every setting. Invitations and dates are unchanged.'
    return {
        'retried': sorted(groups), 'confirmed': sorted(confirmed_everywhere), 'remaining': sorted(remaining),
        'meetings': results, 'superseded': superseded, 'requestedChangeUnknown': requested_unknown,
        'microsoftUpdate': summary, 'message': message,
    }, 200
