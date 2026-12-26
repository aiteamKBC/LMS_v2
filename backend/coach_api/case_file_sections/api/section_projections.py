"""Which transport resources each Case File section may ask for, and the trimmed attendance
and monthly-focus responses sent back.
"""

import json

from django.http import JsonResponse


# Resource names are transport projections, never client-selected data sources.
RESOURCES = {
    'overview': {'detail', 'activity', 'covers', 'week', 'schedule', 'hours'},
    'weekly-learning': set(),
    'monthly-focus': {'focus'},
    'otjh-ksb': set(),
    'learning-plan': {'detail', 'activity', 'covers', 'week', 'schedule', 'hours', 'module'},
    'assignments': {'detail', 'covers', 'contract', 'statuses', 'marking', 'submission', 'historical'},
    'attendance': {'summary', 'history'},
    'reviews': {'rows'},
    'enrolment-documents': {'rows'},
}


def project_attendance(response, *, history=False):
    if response.status_code != 200 or history:
        return response
    data = json.loads(response.content)
    attendance = data.get('attendance')
    if attendance:
        data['attendance'] = {key: value for key, value in attendance.items() if key != 'sessionHistory'}
    return JsonResponse(data)


def project_month_focus(response, month):
    if response.status_code != 200:
        return response
    data = json.loads(response.content)
    return JsonResponse({
        'month': month,
        'months': {month: data['months'][month]} if month in data.get('months', {}) else {},
        'actual': [row for row in data.get('actual', []) if row.get('month') == month],
        'actualAvailable': data.get('actualAvailable', False),
        'reviews': [row for row in data.get('reviews', [])
                    if str(row.get('scheduledDate') or row.get('targetDate') or row.get('date') or '').startswith(month)],
    })
