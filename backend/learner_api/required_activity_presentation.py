"""Presentation projections, applied after all existing accounting calculations.

The unfiltered readers remain available to evidence, certificates and activity
players. These boundaries are owned only by Weekly Learning and My Learning.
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

    # Studio's explicit optional classification wins over Point membership.
    # Exclude before grouping so an optional quiz with hours cannot seed a group.
    if weekly:
        rows = [row for row in rows if not (quiz(row) and (row.get('studio') or {}).get('optionalQuiz') is True)]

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


def project_weekly(payload):
    from curriculum_api.web_week_points import read_configurations
    selected = payload.get('selectedWeek')
    week = next((row for row in payload.get('weeks', []) if selected and row['id'] == selected['weekId']), None)
    config = None
    if week and week.get('weekId'):
        config = read_configurations([week['weekId']]).get(week['weekId'])
    return weekly_projection(payload, weekly_groups(week, selected['activities'], config) if week and selected else [])


def weekly_groups(week, rows, config):
    """The authored Point/case membership used by partitionHomeResources.

    Shared contract tests compare this projection with the existing browser
    classifier. Numbered quizzes are handled separately by required_rows.
    """
    from .risk_studio import RISK_MODULES
    from .weekly_presentation import STAKEHOLDER_MODULES
    mid = week['moduleId']
    risk, editorial = mid in RISK_MODULES, mid in RISK_MODULES | STAKEHOLDER_MODULES

    def container(title):
        title = title.strip().lower().replace('’', "'")
        if title == 'live & overview' or editorial and title == 'live & week overview':
            return 'overview'
        if title in ("week's case study", 'weekly case study') or editorial and title.startswith("week's case study:"):
            return 'case'
        return 'other' if title == 'other assigned activities' else None

    points = [{'title': point['title'], 'ids': set(point['componentIds'])} for point in (config or {}).get('points', [])]
    if not config or config.get('moduleId') != mid:
        points = []
    teaching = lambda: [point for point in points if container(point['title']) not in ('overview', 'other')]
    if risk:
        sections = {}
        for row in rows:
            meta = row.get('studio') or {}
            if meta.get('sectionId') and meta.get('sectionTitle') and meta.get('sectionKind') in ('point', 'case-study') and not meta.get('weeklyRole'):
                section = sections.setdefault(meta['sectionId'], {'title': meta['sectionTitle'], 'kind': meta['sectionKind'], 'ids': set()})
                section['ids'].add(row['id'])
        for section in sections.values():
            owners = [point for point in teaching() if point['ids'] & section['ids']]
            if len(owners) == 1:
                owners[0]['ids'].update(section['ids'])
            elif not owners:
                points.append({'title': ("Week's Case Study: " if section['kind'] == 'case-study' else '') + section['title'], 'ids': set(section['ids'])})
        for row in rows:
            if any(row['id'] in point['ids'] for point in teaching()) or (row.get('studio') or {}).get('weeklyRole'):
                continue
            refs = set(row.get('sourceReadingComponentIds') or [])
            owners = [point for point in teaching() if refs & point['ids']]
            if len(owners) == 1 and refs <= owners[0]['ids']:
                owners[0]['ids'].add(row['id'])
    points = [point for point in points if container(point['title']) is None] + [point for point in points if container(point['title']) == 'case']
    point_ids = set().union(*(point['ids'] for point in points))
    point_ids.update(row['id'] for row in rows if type(row.get('pointNumber')) is int and row['pointNumber'] > 0
                     or str(row.get('sourceContentType') or '').startswith('point_'))
    changed = True
    while changed:
        count = len(point_ids)
        for row in rows:
            refs = set(row.get('sourceReadingComponentIds') or [])
            if row['id'] in point_ids or refs & point_ids:
                point_ids.update(refs | {row['id']})
        changed = len(point_ids) != count
    claimed = set()
    verified_roles = {(row.get('studio') or {}).get('weeklyRole') for row in rows}
    poster_id = weekly_poster_id(rows) if editorial else None
    for row in rows:
        meta = row.get('studio') or {}
        if mid in STAKEHOLDER_MODULES or risk and meta.get('weeklyRole'):
            role = meta.get('weeklyRole')
        else:
            role = row.get('sourceContentType') if row.get('sourceContentType') in ('song', 'podcast', 'chapter_reading') else None
        if risk and not meta.get('weeklyRole') and role in verified_roles:
            role = None
        if (role in ('song', 'podcast', 'chapter_reading', 'teaching_slides') and (meta.get('weeklyRole') or row['id'] not in point_ids)
                or editorial and meta.get('weeklyRole') == 'chapter_overview'
                or editorial and row.get('type') == 'live_session' and row['id'] not in point_ids
                or row['id'] == poster_id
                or meta.get('navigationOnly') is True or meta.get('weeklyRole') == 'poster' or row.get('sourceContentType') == 'poster'):
            claimed.add(row['id'])
    groups = []
    owned = {row['id'] for row in rows}
    for point in points:
        members = point['ids'] & owned - claimed
        claimed.update(members)
        groups.append(members)
    groups.append({row['id'] for row in rows if row['id'] not in claimed
                   and row.get('sourceContentType') in ('case_reading', 'case_study')})
    return groups


def weekly_learning_presentation(request, kind, pk):
    from .dashboard_weekly import dashboard_weekly
    # Reuse the authorized canonical reader; preserve activity-player endpoints.
    return present_activities(project_weekly)(dashboard_weekly)(request, kind=kind, pk=pk, home_projection=True)


def dashboard_weekly_presentation(request, kind, pk):
    from .dashboard_weekly import dashboard_weekly
    # Tab View supports all assigned modules, independently of Studio eligibility.
    return present_activities(project_weekly)(dashboard_weekly)(
        request, kind=kind, pk=pk, week_id=request.GET.get('weekId') or None)


def my_learning_presentation(request, kind, pk, subject_id):
    from .my_learning import my_learning
    return present_activities(my_learning_projection)(my_learning)(request, kind=kind, pk=pk, subject_id=subject_id)
