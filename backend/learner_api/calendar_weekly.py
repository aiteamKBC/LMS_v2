"""Calendar-week navigation facts; delivery dates and evidence stay separate."""


def study_week_rows(module, today):
    rows = []
    for window in module['studyWeeks']:
        number = window['weekNumber']
        start, end = window['startDate'], window['endDate']
        rows.append({
            'id': f"{module['id']}:{number}", 'moduleId': module['id'], 'moduleTitle': module['title'],
            'weekId': window.get('weekId'), 'weekNumber': number, 'slotNumber': number,
            'weekBoundaryMode': 'calendar', 'kind': window['type'],
            'title': window.get('weekTitle') or f'Week {number}',
            'startDate': start, 'endDate': end,
            'status': 'upcoming' if start > today else 'past' if end < today else 'current',
            'progress': 0, 'completedActivities': 0, 'totalActivities': 0,
            'attended': None, 'sessionState': 'unscheduled', 'sessionCount': 0,
            'holidayNote': window.get('holidayNote') or '',
            'holidays': [{key: value for key, value in holiday.items()
                          if key in {'id', 'label', 'startDate', 'endDate'}}
                         for holiday in window.get('holidays') or []],
            # A moved session remains attached to its authored week, while the
            # visible study-week boundaries continue to describe the curriculum.
            '_deliveryDates': window.get('deliveryDates', []),
            '_excludedDeliveryDates': window.get('excludedDeliveryDates', []),
        })
    return rows


def session_day_in_week(week, day):
    if week.get('weekBoundaryMode') == 'calendar':
        if day in week.get('_deliveryDates', []):
            return True
        if day in week.get('_excludedDeliveryDates', []):
            return False
    return week['startDate'] <= day <= week['endDate']
