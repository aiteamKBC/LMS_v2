"""Current week navigation, separate from saved ownership and evidence."""
from collections import defaultdict
from curriculum_api.week_visibility import visible_week_sql

from .builder_activity_dates import read_builder_activity_dates


def owned_component_week_sql():
    """Aliases are joined to the saved owner module before this expression."""
    return (f"CASE WHEN current_week.id IS NOT NULL AND {visible_week_sql('current_week')} "
            f"THEN current_week.id WHEN saved_week.id IS NOT NULL AND {visible_week_sql('saved_week')} "
            "THEN saved_week.id END")


def active_week_rows(cursor, modules, authored, projected, today):
    """Use the same active weeks and delivery windows as learner detail.

    Empty and undated authored weeks remain navigable. Empty date strings are
    the existing Weekly contract's unscheduled value, never an elapsed date.
    """
    windows = {}
    read_builder_activity_dates(cursor, [row['id'] for row in modules], week_windows=windows)
    titles = {row['id']: row['title'] for row in modules}
    existing = {(row['moduleId'], row.get('weekId')): row for row in projected}
    numbers = defaultdict(int)
    result = []
    for row in authored:
        mid, wid = row['module_catalogue_id'], row['id']
        numbers[mid] += 1
        number = numbers[mid]
        window = windows.get((str(mid), str(wid)), {})
        start, end = window.get('start') or '', window.get('end') or ''
        prior = existing.get((mid, wid), {})
        reading = ' '.join(str(row.get('title') or '').lower().split()) == 'reading week'
        result.append({**prior, 'id': f'{mid}:{number}', 'moduleId': mid,
            'moduleTitle': titles[mid], 'weekId': wid, 'weekNumber': number,
            'slotNumber': number, 'kind': 'reading-week' if reading else prior.get('kind', 'live-session'),
            'title': row.get('title') or f'Week {number}', 'startDate': start, 'endDate': end,
            'status': ('unscheduled' if not start or not end else
                       'upcoming' if start > today else 'past' if end < today else 'current'),
            'progress': 0, 'completedActivities': 0, 'totalActivities': 0,
            'attended': None, 'sessionState': 'unscheduled',
            'holidayNote': prior.get('holidayNote', ''), 'holidays': prior.get('holidays', [])})
    return result
