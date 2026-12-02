"""Read-only cohort choices for historical Bulk Attendance reporting.

The authoring overview omits deleted cohorts even with visibility=all. Bulk
needs their identities for old registers; this does not restore curriculum rows.
"""
from django.db import DatabaseError, connections
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from login.permissions import require_role


def read_cohorts():
    with connections['enrolment'].cursor() as cursor:
        cursor.execute('''
            SELECT cohort_id, cohort_name, programme_id, programme_name,
                   start_date, end_date, status, deleted_at, is_programme_deleted
            FROM curriculum.cohorts
            ORDER BY lower(coalesce(cohort_name, '')), cohort_id
        ''')
        return [
            {'id': str(identity), 'name': name or '',
             'programmeId': programme_id or '', 'programme': programme_name or '',
             'startDate': str(start or '')[:10], 'endDate': str(end or '')[:10],
             'historical': bool(deleted or programme_deleted or str(status or '').lower() in {'archived', 'deleted'})}
            for identity, name, programme_id, programme_name, start, end, status, deleted, programme_deleted
            in cursor.fetchall()
            if identity
        ]


@require_role('admin', 'staff')
@require_GET
def bulk_attendance_cohorts(request):
    try:
        response = JsonResponse({'cohorts': read_cohorts()})
    except DatabaseError:
        return JsonResponse({'error': 'Historical cohort filters could not be loaded. Please try again.'}, status=503)
    response['Cache-Control'] = 'private, no-store'
    return response
