"""Whole-week Live closures over a session plan: pure date rules, no I/O.

with_closed_weeks marks the weeks a holiday closes; it never moves a session.
Moved from catalogue/application/live_holiday_policy.py so the domain session
plan can use it; that module re-exports the same objects.
"""
from datetime import date, timedelta


def _day(value):
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value or '')[:10])
    except ValueError:
        return None


def with_closed_weeks(plan, holidays_by_date, start, end=None, first_weekday=0):
    """Keep the legacy slot grid/identities; expose whole-week Live closures."""
    study_weeks = plan.get('weeks')
    if isinstance(study_weeks, list):
        return {**plan, 'closedWeeks': [week for week in study_weeks if week.get('holidays')]}
    sessions = plan.get('sessions') or []
    if not sessions or not holidays_by_date:
        return {**plan, 'closedWeeks': []}
    first = sessions[0]
    first_date = _day(first.get('slotDate') or first.get('date'))
    if not first_date:
        return {**plan, 'closedWeeks': []}
    anchor = first_date - timedelta(days=(first_date.weekday() - first_weekday) % 7)
    anchor -= timedelta(weeks=max(0, int(first.get('weekNumber') or 1) - 1))
    lower, upper = _day(start), _day(end)
    closed = []
    for number in sorted({int(item.get('weekNumber') or 1) for item in sessions}):
        begin = anchor + timedelta(weeks=number - 1)
        finish = begin + timedelta(days=6)
        begin = max(begin, lower) if lower else begin
        finish = min(finish, upper) if upper else finish
        holidays = []
        for value, entries in holidays_by_date.items():
            day = _day(value)
            if day and begin <= day <= finish:
                for entry in entries:
                    if entry not in holidays:
                        holidays.append(entry)
        if holidays:
            closed.append({'weekNumber': number, 'startDate': begin.isoformat(),
                           'endDate': finish.isoformat(), 'holidays': holidays, 'holidayWeek': True})
    return {**plan, 'closedWeeks': closed}
