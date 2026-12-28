"""Assigned Free Courses counts, separate from programme progress and hours."""
from django.db import connection
from old_otjh.service import ServiceError

from curriculum_api.learning_storage import free_read_table
from curriculum_api.views import active_component_rows, active_week_rows, free_programme_component_response, rows_as_dicts
from .free_course_catalogue import builder_free_courses
from .free_course_progress import completed_component_refs
from .free_course_records import progress_owner
from .free_courses_view import _activity
from .mappers import _normalize_free_courses


def has_content(activity):
    """The Free Courses viewer's existing completable-activity rule."""
    if 'quiz' in activity['type'].lower():
        return bool(activity.get('quizId'))
    return any(activity.get(key) for key in ('videoUrl', 'audioUrl', 'contentHtml', 'resourceUrl'))


def standalone_counts(source, course_ids):
    """Two bounded catalogue reads; no schema provisioning or content responses."""
    counts = {ref: {'total': 0, 'completed': 0, 'hasWeeks': False} for ref in course_ids}
    if not course_ids:
        return counts
    placeholders = ', '.join(['%s'] * len(course_ids))
    with connection.cursor() as cursor:
        cursor.execute(f'''SELECT w.id,w.course_id,w.deleted_at,
            to_jsonb(w)->>'is_programme_deleted' AS is_programme_deleted,
            to_jsonb(w)->>'library_state' AS library_state
            FROM (SELECT * FROM {free_read_table('free_course_weeks')}) w
            WHERE w.course_id IN ({placeholders})''', course_ids)
        weeks = active_week_rows(rows_as_dicts(cursor))
        week_courses = {row['id']: row['course_id'] for row in weeks}
        for ref in week_courses.values():
            counts[ref]['hasWeeks'] = True
        if not week_courses:
            return counts
        placeholders = ', '.join(['%s'] * len(week_courses))
        cursor.execute(f'''SELECT c.id,c.free_module_id,c.type,c.settings_json,c.deleted_at,
            to_jsonb(c)->>'is_programme_deleted' AS is_programme_deleted,
            to_jsonb(c)->>'library_state' AS library_state
            FROM (SELECT * FROM {free_read_table('free_programme_components')}) c
            WHERE c.programme_id=%s AND c.free_module_id IN ({placeholders})''', ['FREE-COURSES', *week_courses])
        components = active_component_rows(rows_as_dicts(cursor))
    owner_id = progress_owner(source)
    if owner_id is None:
        raise ServiceError('Free course progress identity is unavailable.', 'identity_review_required', 409)
    completed = completed_component_refs(owner_id)
    seen = set()
    for row in components:
        ref = row['id']
        if ref in seen or not has_content(_activity(free_programme_component_response(row))):
            continue
        seen.add(ref)
        course = counts[week_courses[row['free_module_id']]]
        course['total'] += 1
        course['completed'] += int(ref in completed)
    return counts


def read_free_course_summary(source, cards, module_ids):
    """Match the Free Courses tab's Builder / standalone / history precedence."""
    builder = builder_free_courses(module_ids, include_content=False)
    by_module = {card.get('moduleId') or card['id'].removeprefix('current:'): card for card in cards}
    courses = {}
    for course in builder:
        card = by_module.get(course['moduleId'])
        if card is None:
            raise ServiceError('Free course progress is unavailable.', 'free_course_progress_unavailable', 503)
        courses[course['freeCourseId']] = {'completed': card['completedActivityCount'], 'total': card['activityCount']}
    assigned = _normalize_free_courses(source.free_courses if isinstance(source.free_courses, list) else [])
    standalone = standalone_counts(source, list(dict.fromkeys(
        row['freeCourseId'] for row in assigned if row['freeCourseId'] not in courses)))
    courses.update(standalone)
    for card in cards:
        ref = card.get('freeCourseId')
        if not ref or (ref in courses and (ref not in standalone or standalone[ref]['hasWeeks'])):
            continue
        courses[ref] = {'completed': card['completedActivityCount'], 'total': card['activityCount']}
    return {'modules': {'completed': sum(c['total'] > 0 and c['completed'] == c['total'] for c in courses.values()),
                        'total': len(courses)},
            'activities': {'completed': sum(c['completed'] for c in courses.values()),
                           'total': sum(c['total'] for c in courses.values())}}
