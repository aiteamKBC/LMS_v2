"""Read-only delivery dates for every component in assigned Builder modules."""

import json
import re
from copy import deepcopy
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .subject_dates import activity_schedule, as_date
from .weekly_calendar import normalise_projected_calendar
from curriculum_api.week_visibility import visible_child_sql, visible_week_sql


def _dated_schedule(day, source):
    return {**activity_schedule('', day), 'date_source': source, 'date_needs_review': False}


def _component_schedule(component, week_title, fallback_cache=None):
    settings = component['settings']
    # Teams timestamps name an instant; the course calendar uses UK dates.
    for key in ('sessionDateTimeUtc', 'teamsStartDateTimeUtc'):
        try:
            instant = datetime.fromisoformat(str(settings.get(key) or '').replace('Z', '+00:00'))
            if instant.tzinfo is None:
                instant = instant.replace(tzinfo=timezone.utc)
            return _dated_schedule(instant.astimezone(ZoneInfo('Europe/London')).date(), 'builder_session')
        except ValueError:
            pass
    day = as_date(settings.get('sessionDate'))
    if day:
        return _dated_schedule(day, 'builder_session')
    key = (component['title'], week_title)
    if fallback_cache is not None and key in fallback_cache:
        return dict(fallback_cache[key])
    schedule = activity_schedule(component['title'], section_title=week_title,
                                 section_source='builder_section_title')
    if fallback_cache is not None:
        fallback_cache[key] = dict(schedule)
    return schedule


def _with_due_timing(schedule, settings):
    return {**schedule, 'due_timing': str(settings.get('dueTiming') or '')}


# Only the scheduling keys of component settings, which also contain large bodies.
COMPONENT_SCHEDULE_SETTINGS = '''jsonb_build_object(
            'sessionDate',c.settings_json->>'sessionDate',
            'sessionDateTimeUtc',c.settings_json->>'sessionDateTimeUtc',
            'teamsStartDateTimeUtc',c.settings_json->>'teamsStartDateTimeUtc',
            'teamsLiveSessionId',c.settings_json->>'teamsLiveSessionId',
            'teamsSessionNumber',c.settings_json->>'teamsSessionNumber',
            'extraTeamsMeetingUrl',c.settings_json->>'extraTeamsMeetingUrl',
            'dueTiming',c.settings_json->>'dueTiming')'''
# Module Builder's component order.
COMPONENT_ORDER = 'c.module_catalogue_id,c.display_order,c.id'

# Opt-in metadata only: legacy module projections keep their original rules.
# Shared with My Learning's already-resolved catalogue, without reading bodies.
STUDY_WEEK_SCHEDULE_SQL = """CASE WHEN m.week_boundary_mode='calendar'
    THEN jsonb_build_object(
        'week_boundary_mode','calendar', 'week_starts_on',m.week_starts_on,
        'end_date',m.end_date, 'schedule_mode',m.schedule_mode,
        'weekly_schedule',m.weekly_schedule,
        'calendar_country_code',m.calendar_country_code,
        'observe_public_holidays',m.observe_public_holidays,
        'weekend_days_mode',m.weekend_days_mode,'weekend_days',m.weekend_days)
    ELSE '{}'::jsonb END"""


def _merge_study_schedule(module):
    schedule = module.pop('study_schedule', None) or {}
    module.update(json.loads(schedule) if isinstance(schedule, str) else schedule)
    # Raw cursor JSON can contain the text "null". Decode at the read boundary;
    # malformed non-null values still reach the scheduler's strict validators.
    module.update(normalise_projected_calendar(module))


def read_schedule_components(cursor, module_ids):
    """The lightweight component facts used to place Monthly activities."""
    if not module_ids:
        return []
    cursor.execute(f'''SELECT c.id,c.module_catalogue_id,c.week_id,c.title,c.type,
        {COMPONENT_SCHEDULE_SETTINGS}
        FROM curriculum.components c
        WHERE c.module_catalogue_id=ANY(%s)
          AND {visible_child_sql('c')}
        ORDER BY {COMPONENT_ORDER}''', [module_ids])
    return cursor.fetchall()


def _legacy_session_day(title, components):
    # Imported session labels distinguish lectures from general resource folders.
    if not re.match(r'^(?:L\d+\b|W\d+-S\d+\b|Revision and Practice Questions$)', title.strip(), re.I):
        return None
    days = set()
    for component in components:
        schedule = activity_schedule(component.get('title'))
        if schedule['date_needs_review']:
            return None
        if schedule['date_source'] == 'title':
            days.add(schedule['date'])
    return as_date(next(iter(days))) if len(days) == 1 else None


def delivery_week(module_id, week, *, source_type=None):
    """Readonly display placement; never replace activity/meeting/report dates."""
    study_start = as_date(week.get('studyWeekStartDate'))
    if study_start:
        return {'id': week['id'], 'module_id': module_id,
                'start': study_start.isoformat(), 'end': week['studyWeekEndDate'],
                'month': study_start.strftime('%Y-%m')}
    primary = next((component for component in week['components']
                    if component['type'] == 'live-session'
                    and not component['settings'].get('extraTeamsMeetingUrl')), None)
    # Ignore title/upload dates here: the linked occurrence (or the existing
    # delivery plan when no occurrence is dated) owns the authored week.
    session = _component_schedule({**primary, 'title': ''}, '') if primary else {}
    start = as_date(session.get('date')) or as_date(week.get('sessionDate'))
    if start is None and source_type == 'mba-legacy':
        # Imported section headings are an existing activity-date authority.
        # Reuse its strict parser only when no delivery/booking date exists.
        # Partial/conflicting dates and general materials remain undated; an
        # activity/upload timestamp cannot stand in for a whole week's date.
        # Some imported headings use backslashes. Keep the four-digit year
        # requirement here and let the usual parser reject conflicting dates.
        title = re.sub(r'(?<!\S)(\d{1,2})\\(\d{1,2})\\(\d{4})(?=\s|$)',
                       r'\1/\2/\3', str(week.get('title') or ''))
        section = activity_schedule(title)
        if section['date'] and not section['date_needs_review']:
            start = as_date(section['date'])
        elif section['date_source'] == 'undated':
            start = _legacy_session_day(title, week['components'])
    return {'id': week['id'], 'module_id': module_id,
            'start': start.isoformat() if start else None,
            'end': (start + timedelta(days=6)).isoformat() if start else None,
            'month': start.strftime('%Y-%m') if start else None}


def align_reading_windows(weeks, placements, *, explicit_component_ids=None):
    """Bound consecutive Reading Weeks by two explicit weekly lecture dates.

    A generic slot plan can drift when an introductory event consumes a slot.
    Only a fully bounded seven-day sequence is authoritative here; unbounded
    runs, different cadence, study windows and explicitly dated readings keep
    their existing projection. This changes no component/occurrence dates.
    """
    def reading(week):
        return ' '.join(str(week.get('title') or '').lower().split()) == 'reading week'

    def explicit(week):
        primary = next((c for c in week['components'] if c['type'] == 'live-session'
                        and not c['settings'].get('extraTeamsMeetingUrl')
                        and (explicit_component_ids is None or c['id'] in explicit_component_ids)), None)
        return as_date(_component_schedule({**primary, 'title': ''}, '').get('date')) if primary else None

    index = 0
    while index < len(weeks):
        if not reading(weeks[index]):
            index += 1
            continue
        first = index
        while index < len(weeks) and reading(weeks[index]):
            index += 1
        if first == 0 or index == len(weeks):
            continue
        start, finish = explicit(weeks[first - 1]), explicit(weeks[index])
        if not start or not finish or (finish - start).days != 7 * (index - first + 1):
            continue
        if any(week.get('studyWeekStartDate') or explicit(week) for week in weeks[first:index]):
            continue
        for offset in range(first, index):
            day = start + timedelta(days=7 * (offset - first + 1))
            placements[offset].update(start=day.isoformat(), end=(day + timedelta(days=6)).isoformat(),
                                      month=day.strftime('%Y-%m'))


def read_builder_activity_dates(cursor, module_ids, components=None, *, resolved_metadata=None, week_windows=None):
    """Use the same full week plan as Module Builder, never upload timestamps.

    Read empty weeks too: they still consume delivery slots. Only select the
    scheduling keys from component settings, which also contain large bodies.

    ``components`` lets a caller that already read these modules' undeleted
    components pass them as ``(id, module_id, week_id, title, type, settings)``
    in ``COMPONENT_ORDER``, with settings from ``COMPONENT_SCHEDULE_SETTINGS``.
    """
    if not module_ids:
        return {}
    from curriculum_api.delivery_calendar import CalendarUnavailable, project_module_session_plan_to_weeks
    from .weekly_calendar import prepare_weekly_calendars

    if resolved_metadata is not None and all(key in resolved_metadata for key in
                                             ('schedule_modules', 'weeks', 'schedule_components')):
        wanted = set(map(str, module_ids))
        modules = {str(mid): dict(row) for mid, row in resolved_metadata['schedule_modules'].items()
                   if str(mid) in wanted}
        for module in modules.values():
            _merge_study_schedule(module)
        if not modules:
            return {}
        ids = list(modules)
        weeks = {(str(mid), str(wid)): {'id': str(wid), 'title': title, 'components': []}
                 for wid, mid, title, _, _ in sorted(resolved_metadata['weeks'],
                     key=lambda row: (row[1], row[4] is None, row[4], row[3] is None, row[3], row[0])) if str(mid) in modules}
        if components is None:
            components = resolved_metadata['schedule_components']
    else:
        module_fields = ('module_catalogue_id', 'start_date', 'sessions_number',
                         'session_week_day', 'session_start_time', 'session_end_time', 'cohort_id', 'session_overrides', 'study_schedule')
        cursor.execute(f'''SELECT module_catalogue_id,start_date,sessions_number,
            session_week_day,session_start_time,session_end_time,cohort_id,m.session_overrides,
            {STUDY_WEEK_SCHEDULE_SQL} AS study_schedule
            FROM curriculum.modules m WHERE module_catalogue_id=ANY(%s)''', [module_ids])
        modules = {str(row[0]): dict(zip(module_fields, row)) for row in cursor.fetchall()}
        for module in modules.values():
            _merge_study_schedule(module)
        if not modules:
            return {}
        ids = list(modules)
        cursor.execute('''SELECT id,module_catalogue_id,title FROM curriculum.weeks
            WHERE module_catalogue_id=ANY(%s)
              AND ''' + visible_week_sql('weeks') + '''
            ORDER BY module_catalogue_id,display_order,week_number,id''', [ids])
        weeks = {(str(module_id), str(week_id)): {'id': str(week_id), 'title': title, 'components': []}
                 for week_id, module_id, title in cursor.fetchall()}
    if components is None:
        components = read_schedule_components(cursor, ids)
    else:
        components = [row for row in components if str(row[1]) in modules]
    dates = {}
    stored_settings = {}
    fallback_schedule_cache = {}
    for component_id, module_id, week_id, title, component_type, settings in components:
        week = weeks.get((str(module_id), str(week_id)))
        if week_id and week is None:
            continue  # A directly deleted week must not reappear via its children.
        if isinstance(settings, str):
            settings = json.loads(settings)
        component = {'id': str(component_id), 'title': title,
                     'type': str(component_type or '').replace('_', '-'),
                     'settings': deepcopy(settings) if isinstance(settings, dict) else {}}
        dates[component['id']] = _with_due_timing(
            _component_schedule(component, week['title'] if week else '', fallback_schedule_cache),
            component['settings'],
        )
        if dates[component['id']]['date_source'] == 'builder_session':
            stored_settings[component['id']] = deepcopy(component['settings'])
        if week is not None:
            week['components'].append(component)

    modules = {str(row['module_catalogue_id']): row for row in prepare_weekly_calendars(modules.values())}
    for module_id, module in modules.items():
        module_weeks = [week for (parent_id, _), week in weeks.items() if parent_id == module_id]
        project_module_session_plan_to_weeks(module, {}, module_weeks)
        if module.get('_calendar_error') and any(
            dates[component['id']]['date_source'] == 'undated'
            for week in module_weeks for component in week['components']
        ):
            raise CalendarUnavailable(module['_calendar_error'])
        # The projection may stamp a new fallback date on an unbooked component.
        # Explicit stored dates remain authoritative for learner presentation.
        for week in module_weeks:
            for component in week['components']:
                if component['id'] in stored_settings:
                    component['settings'] = stored_settings[component['id']]
        placements = [delivery_week(module_id, week, source_type=module.get('source_type'))
                      for week in module_weeks]
        align_reading_windows(module_weeks, placements, explicit_component_ids=set(stored_settings))
        starts = sorted({placement['start'] for week, placement in zip(module_weeks, placements)
                         if placement['start'] and (not week['components'] or any(
                             dates[component['id']]['date_source'] not in ('introduction', 'extra_activity')
                             for component in week['components']))})
        for placement in placements:
            offset = bisect_right(starts, placement['start']) if placement['start'] else len(starts)
            following = starts[offset] if offset < len(starts) else None
            if following and placement['end'] and following <= placement['end']:
                placement['end'] = (as_date(following) - timedelta(days=1)).isoformat()
        for week, placement in zip(module_weeks, placements):
            if week_windows is not None:
                week_windows[(module_id, week['id'])] = dict(placement)
            for component in week['components']:
                if component['type'] == 'live-session' and component['settings'].get('sessionRescheduled'):
                    dates[component['id']] = _component_schedule(component, week['title'])
                # Explicit dates, Introduction and ambiguous authored dates keep
                # their placement. Only genuinely undated content inherits a slot.
                elif dates[component['id']]['date_source'] == 'undated':
                    day = (as_date(component['settings'].get('sessionDate'))
                           or as_date(week.get('studyWeekStartDate')) or as_date(week.get('sessionDate')))
                    if day:
                        dates[component['id']] = _with_due_timing(
                            _dated_schedule(day, 'builder_week'), component['settings'],
                        )
                        if week.get('studyWeekStartDate'):
                            dates[component['id']].update(week_start=placement['start'], week_end=placement['end'])
                dates[component['id']] = {**dates[component['id']], 'delivery_week': placement}
    return dates
