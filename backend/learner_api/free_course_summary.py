"""Assigned Free Course counts, using the same population as the learner cards."""
from .free_course_selectors import assigned_course_ids
from . import free_course_history
from .free_courses_view import _completed_refs, _scoped_rows, course_activity_counts


def read_free_course_summary(profile):
    """Read by verified Learner profile, never enrolment JSON or module ids."""
    assigned_ids = assigned_course_ids(profile)
    if not assigned_ids:
        return {'modules': {'completed': 0, 'total': 0},
                'activities': {'completed': 0, 'total': 0}}
    courses, weeks, components = _scoped_rows(assigned_ids, include_component_settings=False)
    completed_refs = _completed_refs(profile.pk, assigned_ids)
    historical = free_course_history.activities(profile.pk, list(courses))
    totals, completed = course_activity_counts(weeks, components, completed_refs, historical)
    counts = [(totals.get(ref, 0), min(completed.get(ref, 0), totals.get(ref, 0)))
              for ref in courses]
    return {'modules': {'completed': sum(total > 0 and done == total for total, done in counts),
                        'total': len(counts)},
            'activities': {'completed': sum(done for total, done in counts),
                           'total': sum(total for total, done in counts)}}
