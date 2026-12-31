"""Read the authoritative attendance register for the programme summary."""
from django.db import connections

from .attendance import _normalize_kbc_attendance_row, combined_attendance_rows, kbc_attendance_rows
from .attendance_lectures import lecture_register as project_register
from .student_activity_access import student_activity_available
from .training_plan_dashboard import rows as dict_rows


HISTORICAL_SQL = '''
    SELECT a.source_key AS key, a.attendance_date AS date,
           a.attendance_value AS "Attendance", a.attendance_status,
           a.module, a.lecture_name, a.source_created_at AS updated_at
    FROM "Learner".source_lms_attendance a
    JOIN "Learner".learners l ON l.id=a.learner_id AND l.aptem_id=a.aptem_id
    WHERE l.enrolment_id=%s AND l.aptem_id=%s
      AND a.attendance_value IN (0,1) AND a.attendance_date IS NOT NULL
    ORDER BY a.attendance_date DESC,a.source_key
'''


def historical_rows(source):
    """Keep enrolment/profile/Aptem ownership distinct; never match by email."""
    if not student_activity_available(getattr(source, 'aptem_id', None)):
        return []
    with connections['enrolment'].cursor() as cursor:
        cursor.execute(HISTORICAL_SQL, [source.id, int(str(source.aptem_id).strip())])
        records = dict_rows(cursor)
    return [dict(_normalize_kbc_attendance_row(
        row, learner_id=source.id,
        learner_name=getattr(source, 'username', '') or '',
        learner_email=getattr(source, 'email', '') or '',
    ), source='kbc-attendance') for row in records]


def lecture_register(source):
    # Home and Attendance must use the same live historical register. The
    # canonical import is a separate snapshot used by historical hour readers;
    # stale/retired snapshot rows must not change this programme lecture count.
    # The existing Aptem-only reader preserves ownership and propagates errors.
    records = kbc_attendance_rows(source) + combined_attendance_rows(source, teams_only=True)
    return project_register(source, records=records)
