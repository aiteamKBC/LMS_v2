"""Read-only identity and clock projection for authored Teams lessons.

An authored position is not a Teams occurrence number. These helpers never
move a booking, rewrite content, or infer a different meeting from a stale date.
"""
import json
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .session_component_identity import TIMEZONE_ALIASES


BINDING_FIELDS = (
    'teamsOccurrenceId', 'teamsLiveSessionId', 'teamsSessionNumber',
    'teamsCalendarBinding', 'extraTeamsLiveSessionId', 'extraTeamsMeetingUrl',
    'sessionDate', 'sessionTime', 'sessionDateTimeUtc', 'durationMinutes',
    'sessionTimeZone', 'liveSessionLinkOverride', 'sessionScheduleWeekId', 'sessionScheduleSlot',
)


def settings_dict(value):
    if isinstance(value, dict):
        return value
    try:
        value = json.loads(value or '{}')
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def has_identity(settings):
    return any(settings.get(key) for key in (
        'teamsOccurrenceId', 'teamsLiveSessionId', 'extraTeamsLiveSessionId'))


def lesson_title(card, week):
    title = str((card or {}).get('title') or '').strip()
    label = re.sub(r'^(?:Live\s+)?Teams\s+Session\b\s*[:\-\u2013\u2014]?\s*', '', title, flags=re.I).strip()
    if label and not label.isdigit():
        return label
    return str((week or {}).get('title') or '').strip()


def resolve_occurrence(settings, occurrences, module_id=None, *, calendar_identity=False):
    if settings.get('teamsCalendarBinding') in {'unverified', 'missing', 'ambiguous'}:
        return None
    additional = bool(settings.get('extraTeamsMeetingUrl'))
    series = str(settings.get('extraTeamsLiveSessionId' if additional else 'teamsLiveSessionId') or '')
    occurrence = '' if additional else str(settings.get('teamsOccurrenceId') or '')
    number = '1' if additional else str(settings.get('teamsSessionNumber') or '')
    if not occurrence and not (series and number):
        return None
    matches = [row for row in occurrences
               if (not module_id or str(row.get('module_catalogue_id') or module_id) == str(module_id))
               and (not occurrence or str(row['id']) == occurrence)
               and (not series or str(row['live_session_id']) == series)
               # The immutable occurrence key wins over a cached ordinal.
               # Reordering authored lessons must not detach a real booking.
               and ((calendar_identity and bool(occurrence)) or not number or str(row.get('session_number')) == number)]
    return matches[0] if len(matches) == 1 else None


def aware(value):
    if not isinstance(value, datetime):
        try:
            value = datetime.fromisoformat(str(value or '').replace('Z', '+00:00'))
        except ValueError:
            return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def delivery_settings(occurrence):
    start, end = aware(occurrence.get('scheduled_start')), aware(occurrence.get('scheduled_end'))
    if not start or not end or end <= start:
        return {}
    zone = occurrence.get('timezone') or 'Europe/London'
    local = start.astimezone(ZoneInfo(TIMEZONE_ALIASES.get(zone, zone)))
    return {
        'teamsLiveSessionId': occurrence['live_session_id'],
        'teamsOccurrenceId': occurrence['id'],
        'teamsSessionNumber': occurrence['session_number'],
        'sessionDate': local.date().isoformat(), 'sessionTime': local.strftime('%H:%M'),
        'sessionDateTimeUtc': start.isoformat(),
        'durationMinutes': (end - start).total_seconds() / 60,
    }


def authored_calendar_slots(module_id, weeks, components, series, occurrences, plan, delivery_days):
    """Identity-bound calendar slots, or None for the unchanged legacy path.

    Unbooked cards retain their own authored/planned slot. They never consume
    an ordinal in somebody else's recurring series. Unclaimed booked sessions
    keep their identity with a neutral label rather than borrowing a topic.
    """
    cards = [row for row in components if str(row.get('module_catalogue_id')) == str(module_id)]
    settings = {row['id']: settings_dict(row.get('live_session_settings')) for row in cards}
    if not any(has_identity(value) for value in settings.values()):
        return None
    series_by_id = {str(row['id']): row for row in series
                    if str(row.get('module_catalogue_id')) == str(module_id)}
    if not series_by_id:
        return None  # Shared-only modules retain their verified source-calendar resolver.
    own = [{**row, 'module_catalogue_id': module_id,
            'timezone': series_by_id[str(row['live_session_id'])].get('timezone')}
           for row in occurrences if str(row.get('live_session_id')) in series_by_id]
    week_by_id = {str(row['id']): row for row in weeks}
    bound, primary_ids, resolved_cards = {}, set(), set()
    for card in cards:
        value = settings[card['id']]
        match = resolve_occurrence(value, own, module_id, calendar_identity=True)
        if match:
            bound.setdefault(str(match['id']), []).append(card)
            resolved_cards.add(card['id'])
        if value.get('teamsLiveSessionId'):
            primary_ids.add(str(value['teamsLiveSessionId']))
    slots = []
    primary_id = next((key for key in series_by_id if key in primary_ids), None)
    for occurrence in own:
        owners = bound.get(str(occurrence['id']), [])
        if not owners and str(occurrence.get('status') or '').lower() in {
                'cancelled', 'canceled', 'deleted', 'superseded', 'failed'}:
            continue
        if not owners and str(occurrence['live_session_id']) not in primary_ids:
            continue
        # Multiple references in the same week still name one calendar event.
        owner_weeks = {str(card['week_id']) for card in owners}
        card = owners[0] if len(owner_weeks) == 1 else None
        week = week_by_id.get(str(card['week_id'])) if card else None
        clock = delivery_settings(occurrence)
        if not clock:
            continue
        slots.append({'session': {'sessionNumber': occurrence['session_number'], 'date': clock['sessionDate']},
                      'week': week, 'component': card, 'occurrence': occurrence,
                      'series': series_by_id[str(occurrence['live_session_id'])], 'clock': clock,
                      'title': lesson_title(card, week),
                      'primary': str(occurrence['live_session_id']) == primary_id,
                      'warning': ('This Teams session is linked to multiple course weeks. Its lesson needs review.'
                                  if len(owner_weeks) > 1 else '')})
    planned_by_week = {}
    ordered = sorted(weeks, key=lambda week: int(week.get('week_number') or 0))
    for session in plan.get('sessions') or []:
        index = (int(session.get('weekNumber') or 0) - 1 if plan.get('_calendar_weeks')
                 else (int(session['sessionNumber']) - 1) // max(1, delivery_days))
        if 0 <= index < len(ordered):
            planned_by_week.setdefault(str(ordered[index]['id']), []).append(session)
    unbooked_counts = {}
    for card in cards:
        value = settings[card['id']]
        wid = str(card['week_id'])
        offset = unbooked_counts.get(wid, 0)
        unbooked_counts[wid] = offset + 1
        if card['id'] in resolved_cards:
            continue
        source_week = str(value.get('sessionScheduleWeekId') or wid)
        if value.get('sessionScheduleWeekId'):
            offset = max(0, int(value.get('sessionScheduleSlot') or 1) - 1)
        candidates = planned_by_week.get(source_week, [])
        planned = candidates[offset] if offset < len(candidates) else {}
        day = value.get('sessionDate') or planned.get('date')
        if not day:
            continue
        slots.append({'session': {'sessionNumber': planned.get('sessionNumber') or 1, 'date': day},
                      'week': week_by_id.get(wid), 'component': card, 'occurrence': {}, 'series': {},
                      'clock': value, 'primary': False,
                      'title': lesson_title(card, week_by_id.get(wid)),
                      'warning': ('This lesson\'s Teams link needs review. Its meeting has not been reassigned.'
                                  if has_identity(value) else '')})
    return slots
