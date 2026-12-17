"""Display-only week dates from the existing Curriculum delivery planner."""
from datetime import datetime
from zoneinfo import ZoneInfo

from django.db import connections
from .builder_activity_dates import read_builder_activity_dates


def annotate_visible_week_schedule(detail, *, today=None):
    weeks = detail.get('week') or []
    module_ids = sorted({w['moduleId'] for w in weeks if w.get('moduleId') and w.get('weekId')})
    if not module_ids:
        return
    windows = {}
    with connections['enrolment'].cursor() as cursor:
        read_builder_activity_dates(cursor, module_ids, week_windows=windows)
    day = today or datetime.now(ZoneInfo('Europe/London')).date().isoformat()
    current = []
    for week in weeks:
        window = windows.get((str(week.get('moduleId')), str(week.get('weekId'))))
        if window is None:
            if week.get('moduleId') and week.get('weekId'):
                week['startDate'], week['endDate'] = None, None
            continue
        week['startDate'], week['endDate'] = window['start'], window['end']
        if window['start'] and window['end'] and window['start'] <= day <= window['end']:
            current.append(week)
    # Do not retain an elapsed-programme label when a dated plan has a gap or
    # has finished. Date fields affect display only, never stored hour totals.
    # Match the learner navigation's first current week in assigned order
    # when two modules have overlapping teaching periods.
    selected = next(iter(current), None)
    detail['currentModule'] = selected['module'] if selected else None
    detail['currentWeek'] = selected['week'] if selected else None
