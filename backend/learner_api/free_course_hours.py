"""Independent Free Course actual-hours projection.

Completed, active rows in ``learner_free_course_progress`` are the only state
that can award Free Course actual. Preserved historical seconds take precedence
over the authored component allocation. Main programme progress is absent from
this reader so the historical Free Course ledger can be retired independently.
"""
from decimal import Decimal, InvalidOperation

from django.db import DatabaseError, connections

INCLUSION_COURSES = frozenset(
    f'FREECOURSE-KBC-INC-M{number:02d}-20260917' for number in range(1, 8))

ADDITIONAL_COURSES = frozenset([
    'FREECOURSE-MM-MOD-20260822CF33C7A02E36',
    'FREECOURSE-MM-MOD-202608225900AF6B327D',
    'FREECOURSE-20260922115607960821CBC54E8162BF',
    'FREECOURSE-MM-MOD-20260822E35A9F7DFC21',
    'FREECOURSE-MBA-MOD-20260822899D822C193B',
    'FREECOURSE-MBA-MOD-2026082202DCF4E837EF',
    'FREECOURSE-MM-MOD-202608220A19E33C5552',
])
REMAINING_COURSES = frozenset({'FREECOURSE-MM-MOD-202608229EA79025AB55'})
# Retained for historical audit tooling; runtime scopes to assigned canonical IDs.
SUPPORTED_COURSES = INCLUSION_COURSES | ADDITIONAL_COURSES | REMAINING_COURSES

HOURS_SQL = '''SELECT progress.free_course_ref,progress.component_ref,
        component.expected_otjh,progress.historical_actual_seconds
    FROM "Learner".learner_free_course_progress progress
    JOIN "Learner".learners learner ON learner.id=progress.learner_id
    JOIN "Learner".learner_free_courses assignment
      ON assignment.learner_id=progress.learner_id
     AND assignment.free_course_ref=progress.free_course_ref
    JOIN curriculum.free_programme_components component
      ON component.id=progress.component_ref
     AND component.deleted_at IS NULL
    JOIN curriculum.free_course_weeks week
      ON week.id=component.free_module_id
     AND week.course_id=progress.free_course_ref
     AND week.deleted_at IS NULL AND week.status='active'
    JOIN curriculum.free_courses course
      ON course.id=week.course_id AND course.status='active'
    WHERE progress.learner_id=%s
      AND progress.free_course_ref=ANY(%s)
      AND progress.is_completed IS TRUE
      AND progress.status='active'
      AND progress.deleted_at IS NULL
    ORDER BY progress.free_course_ref,progress.component_ref'''


def accepted_activity_seconds(learner_id, course_ids):
    """Return independent actual seconds for assigned active components."""
    selected = sorted(set(course_ids))
    if not selected:
        return {}
    with connections['enrolment'].cursor() as cursor:
        cursor.execute(HOURS_SQL, [learner_id, selected])
        return activity_seconds(cursor.fetchall())


def activity_seconds(rows):
    """Use historical seconds once, otherwise convert exact authored hours."""
    result = {}
    for course_id, component_id, expected_otjh, historical_actual_seconds in rows:
        key = (course_id, component_id)
        if key in result:
            raise DatabaseError('Repeated Free Course progress identity.')
        if historical_actual_seconds is not None:
            if type(historical_actual_seconds) is not int or historical_actual_seconds < 0:
                raise DatabaseError('Invalid Free Course historical seconds.')
            result[key] = historical_actual_seconds
            continue
        try:
            hours = Decimal(str(expected_otjh))
            seconds = hours * Decimal(3600)
        except (InvalidOperation, TypeError, ValueError):
            raise DatabaseError('Invalid Free Course expected hours.') from None
        if not hours.is_finite() or hours < 0 or seconds != seconds.to_integral_value():
            raise DatabaseError('Invalid Free Course expected hours.')
        result[key] = int(seconds)
    return result
