"""Locate leading general materials using confirmed delivery dates, not titles."""
import json


def _schedule_week_id(component):
    settings = component.get('settings', component.get('settings_json')) or {}
    if isinstance(settings, str):
        try:
            settings = json.loads(settings)
        except (TypeError, ValueError):
            return ''
    return str(settings.get('sessionScheduleWeekId') or '').strip() if isinstance(settings, dict) else ''


def week_plan_offset(weeks, sessions):
    by_date = {}
    for session in sessions or []:
        day, number = str(session.get('date') or '')[:10], session.get('weekNumber')
        if day and isinstance(number, int) and number > 0:
            if day in by_date and by_date[day] != number:
                return 0
            by_date[day] = number
    offsets, anchored_weeks = set(), set()
    for index, week in enumerate(weeks or []):
        for component in week.get('components') or []:
            if str(component.get('type') or '').replace('_', '-') != 'live-session':
                continue
            settings = component.get('settings', component.get('settings_json')) or {}
            if isinstance(settings, str):
                try:
                    settings = json.loads(settings)
                except (TypeError, ValueError):
                    continue
            if not isinstance(settings, dict) or settings.get('extraTeamsMeetingUrl') or component.get('additional_meeting'):
                continue
            if settings.get('sessionRescheduled'):
                continue
            confirmed = settings.get('teamsOccurrenceId') or (settings.get('teamsLiveSessionId') and settings.get('teamsSessionNumber'))
            if not confirmed:
                continue
            number = by_date.get(str(settings.get('sessionDate') or '')[:10])
            if number is None:
                return 0
            source_id = str(settings.get('sessionScheduleWeekId') or '').strip()
            source_index = next((position for position, source in enumerate(weeks)
                                 if str(source.get('id') or '').strip() == source_id), -1) if source_id else index
            if source_index < 0:
                continue
            offsets.add(source_index + 1 - number)
            anchored_weeks.add(number)
    if len(offsets) != 1 or len(anchored_weeks) < 2:
        return 0
    offset = offsets.pop()
    if offset <= 0 or offset >= len(weeks):
        return 0
    if any(str(component.get('type') or '').replace('_', '-') == 'live-session'
           and _schedule_week_id(component) in ('', str(week.get('id') or '').strip())
           for week in weeks[:offset] for component in week.get('components') or []):
        return 0
    return offset
