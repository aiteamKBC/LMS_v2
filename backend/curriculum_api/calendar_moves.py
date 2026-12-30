"""Import only unambiguous future moves. Never send a Graph write or an invitation."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .teams_calendar_checks import event_instant, utc_datetime
from .teams_cancellation_checks import CalendarStateError


def checked_module(series, snapshot):
    from .teams_calendar_actions import load_module, require_managed_calendar
    require_managed_calendar(series)
    if (snapshot.get('management') or {}).get('status') in ('processing', 'uncertain'):
        raise CalendarStateError('Calendar management is still pending.')
    return load_module(series)


def move_for(row, event, link, now, zone):
    from .session_overrides import schedule_override
    from .teams_calendar_actions import eligible
    if not event or event.get('isCancelled') or not eligible(row) or row.get('actual_end'):
        return None
    before = utc_datetime(row['scheduled_start'])
    start, end = event_instant(event, 'start'), event_instant(event, 'end')
    if before == start and utc_datetime(row['scheduled_end']) == end:
        return None
    if before <= now:
        return None
    if ((event.get('onlineMeeting') or {}).get('joinUrl') != link or not link
            or not event.get('id') or start <= now):
        raise CalendarStateError('The moved meeting needs identity or timing review.')
    seconds = (end - start).total_seconds()
    if seconds % 60 or not 15*60 <= seconds <= 1440*60:
        raise CalendarStateError('The moved meeting duration needs review.')
    return {'start': start.isoformat(), 'end': end.isoformat(), 'eventId': event['id'],
            'sessionNumber': row['session_number'], 'occurrenceId': row['id'],
            'exception': schedule_override(start, int(seconds // 60), zone)}


def apply_verified_moves(series, rows, module, plan, observed):
    from . import views as v
    from .session_overrides import session_overrides, validate_exception_plan
    from .teams_calendar_actions import load_module, persist_move
    zone = ZoneInfo(v.graph_timezone_iana({'timezone': series.get('timezone') or 'GMT Standard Time'}))
    now = datetime.now(timezone.utc)
    moves = []
    for row in rows:
        if row['id'] in plan['cancelledIds']:
            continue
        link = row.get('join_url') or series.get('join_url')
        move = move_for(row, observed.get(row['id']), link, now, zone)
        if move:
            moves.append(move)
    if not moves:
        return False
    current = load_module(series, lock=True)
    if (current != module or 'session_overrides' not in module or module.get('deleted_at')
            or module.get('is_programme_deleted') or len(moves) > 52):
        raise CalendarStateError('The module changed or needs review.')
    holidays = [*v.module_cohort_selected_holidays(module),
                *(v.parse_json_value(module.get('session_holidays'), []) or [])]
    closed = v.holiday_date_set(holidays)
    candidate = {**module, 'session_overrides': dict(session_overrides(module))}
    count = v.module_stored_session_count(candidate)
    for move in moves:
        if (not 1 <= move['sessionNumber'] <= count
                or datetime.fromisoformat(move['exception']['date']).date() in closed):
            raise CalendarStateError('The move conflicts with the module plan.')
        candidate['session_overrides'][str(move['sessionNumber'])] = move['exception']
    validate_exception_plan(v.module_session_plan_for_count(candidate, count))
    if v.find_tutor_schedule_conflicts(v.module_schedule_view(candidate)):
        raise CalendarStateError('Tutor timetable conflict.')
    # Each write is inside the caller's guarded transaction. Apply the complete
    # override set so a second moved session cannot erase the first.
    for move in moves:
        persist_move(series, rows, candidate, move, plan['snapshot'])
    return True
