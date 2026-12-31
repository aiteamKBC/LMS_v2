"""Presentation projections, applied after all existing accounting calculations.

The unfiltered readers remain available to evidence, certificates and activity
players. This boundary is owned by My Learning. Studio integration remains separate.
"""
import json
import math
import re
from functools import wraps

from django.db import DatabaseError
from django.http import JsonResponse

from .activity_requirements import has_required_hours, is_required_component
from .learner_presentation import required_only


def required_rows(rows, *, weekly=False, groups=()):
    """Mirror activityPlan.requiredActivityRows, including same-placement quizzes."""
    def quiz(row):
        return row.get('isQuiz') or str(row.get('type') or '').strip().lower() == 'quiz'

    def component(row):
        return {**row, 'expectedOtjh': row.get('expectedHours')} if weekly else row

    selected = {index for index, row in enumerate(rows) if is_required_component(component(row))}
    points = {}
    for index, row in enumerate(rows):
        point = row.get('pointNumber')
        if type(point) in (int, float) and math.isfinite(point) and point == int(point) and 0 < point <= 9007199254740991:
            points.setdefault((row.get('moduleId') or '', row.get('weekId') or '', point), []).append(index)
    for indexes in points.values():
        if any(index in selected for index in indexes):
            selected.update(index for index in indexes if quiz(rows[index]))
    # requiredWeekProgress also includes quizzes in authored Point/case groups.
    for ids in groups:
        indexes = [i for i, row in enumerate(rows) if row.get('id') in ids]
        if any(has_required_hours(rows[i].get('expectedHours')) for i in indexes):
            selected.update(i for i in indexes if quiz(rows[i]))
    return [row for i, row in enumerate(rows) if i in selected]


def weekly_poster_id(rows):
    # Same assignedWeeklyPoster validation as the existing weekly UI.
    for row in rows:
        poster = (row.get('studio') or {}).get('poster') or {}
        url = poster.get('url', '')
        if (row.get('contentAvailable') is not False and not (row.get('pointNumber') or 0) > 0
                and isinstance(url, str) and (url.lower().startswith('https://') or url.startswith('/curriculum_api/curriculum/uploads/'))):
            return row['id']
    return None


def weekly_projection(payload, groups=()):
    selected = payload.get('selectedWeek')
    if not selected:
        return payload
    poster_id = weekly_poster_id(selected['activities'])
    def structural(row):
        return ((row.get('studio') or {}).get('navigationOnly') is True
                or row['id'] == poster_id or row.get('sourceContentType') == 'poster' or (row.get('studio') or {}).get('weeklyRole') == 'poster')
    rows = [row for row in selected['activities'] if not structural(row)]
    visible = required_rows(rows, weekly=True, groups=groups)
    ids = {row['id'] for row in visible}
    completed = sum(row.get('status') == 'completed' for row in visible)
    return {**payload, 'requiredActivityIds': [row['id'] for row in visible],
            'requiredActivityProgress': {'total': len(visible), 'completed': completed,
                'progress': round(completed / len(visible) * 100, 2) if visible else 0},
            'selectedWeek': {**selected, 'activities': [row for row in selected['activities'] if row['id'] in ids or structural(row)]}}


# Only accounting and placement facts. Optional activity names, lesson bodies,
# routes, files and media never cross this boundary. The browser feeds these
# facts to its EXISTING aggregation/week grouping functions, never a renderer.
COMPONENT_FACTS = ('componentId', 'moduleId', 'module', 'weekId', 'week', 'type', 'isQuiz',
    'expectedOtjh', 'optionalVideo', 'pointNumber', 'sessionDate', 'quizMeta', 'retired',
    'attendanceCompleted', 'liveSessionLearning', 'previousLearning')
LEGACY_FACTS = ('activity_id', 'source_activity_id', 'catalogue_kind', 'group_id', 'group_name',
    'source_material_activity_id', 'can_open_material',
    'date', 'category', 'status', 'completed', 'actual', 'planned', 'planned_hours_mapped',
    'hours_mapped', 'quiz_score', 'quiz_maximum_score', 'source_section', 'date_source',
    'date_needs_review', 'month', 'week_start', 'week_end', 'position')


def required_legacy_rows(rows):
    """Apply the same verified Reading + Quiz pairing as combinedActivities."""
    parents = {row['activity_id']: row for row in rows}
    children = {}
    for row in rows:
        parent = parents.get(row.get('source_material_activity_id'))
        if (row.get('catalogue_kind') == 'quiz' and parent
                and parent.get('catalogue_kind') == 'material' and parent.get('can_open_material') is not False
                and parent.get('group_id') == row.get('group_id')
                and re.fullmatch(r'reading\s*\+\s*quiz', str(parent.get('category') or ''), re.I)):
            children.setdefault(parent['activity_id'], []).append(row['activity_id'])
    paired = {items[0]: parent for parent, items in children.items() if len(items) == 1}
    def required(row):
        return row.get('planned_hours_mapped') and has_required_hours(row.get('planned'))
    return [row for row in rows if required(parents[paired[row['activity_id']]] if row['activity_id'] in paired else row)]


def my_learning_projection(payload):
    detail, history = payload.get('detail'), payload.get('activity')
    if detail is None:
        # Catalogue cards are module aggregates, not activity lists. Keep their
        # metrics, including modules which have no required activities.
        return payload
    facts = {key: detail.get(key) for key in ('modules', 'quizAttempts', 'videoProgress', 'componentProgress')}
    # Attempt results/evidence remain in their original existing fields. The
    # snapshot needs only completion identifiers, not another copy of answers.
    facts['quizAttempts'] = [{key: row[key] for key in ('quizId', 'componentId', 'grade', 'passed', 'startedAt', 'submittedAt') if key in row}
                             for row in detail.get('quizAttempts', [])]
    for bucket in ('components', 'retiredQuizComponents'):
        facts[bucket] = [{**{key: row[key] for key in COMPONENT_FACTS if key in row}, 'component': ''}
                         for row in detail.get(bucket, [])]
    all_rows = [*detail.get('components', []), *detail.get('retiredQuizComponents', [])]
    visible = {id(row) for row in required_rows(all_rows)}
    projected = {**detail, **{bucket: [row for row in detail.get(bucket, []) if id(row) in visible]
                             for bucket in ('components', 'retiredQuizComponents')}}
    history_facts = None
    if history is not None:
        history_facts = {key: history.get(key) for key in ('subjects', 'progress_basis', 'activity_sources', 'replacement_hours')}
        history_facts['activities'] = [{**{key: row[key] for key in LEGACY_FACTS if key in row}, 'activity': ''}
                                       for row in history.get('activities', [])]
        # Legacy classification is subjectActivityHours: only verified mapped hours.
        visible_history = {id(row) for row in required_legacy_rows(history.get('activities', []))}
        history = {**history, 'activities': [row for row in history.get('activities', []) if id(row) in visible_history]}
    return {**payload, 'detail': projected, 'activity': history,
            'progressFacts': {'detail': facts, 'activity': history_facts}}


def present_activities(project):
    """Outside response caching, inside caller authorization; no client opt-out."""
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            response = view(request, *args, **kwargs)
            if response.status_code != 200:
                return response
            try:
                enabled = required_only(kwargs.get('pk', args[1] if len(args) > 1 else None))
                payload = json.loads(response.content)
                if enabled:
                    payload = project(payload)
                payload['showRequiredActivitiesOnly'] = enabled
                result = JsonResponse(payload)
                result['Cache-Control'] = 'private, no-store'
                return result
            except DatabaseError:
                return JsonResponse({'error': 'Could not load learning presentation settings. Please try again.'}, status=503)
        return wrapped
    return decorator








def my_learning_presentation(request, kind, pk, subject_id):
    from .my_learning import my_learning
    return present_activities(my_learning_projection)(my_learning)(request, kind=kind, pk=pk, subject_id=subject_id)
