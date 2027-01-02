"""Project the authorized selected week, never lesson bodies or quiz answers."""
import json

from django.core.exceptions import ObjectDoesNotExist
from old_otjh.service import ServiceError
from learner_api import canonical_learning
from learner_api.activity_requirements import has_required_hours
from learner_api.dashboard_weekly import read_dashboard_weekly, WEEKLY_SOURCE_FIELDS, slot_id
from learner_api.learner_detail import SOURCE_MODELS
from learner_api.web_week_points import project_points
from curriculum_api.web_week_points import read_configurations
from learner_api.studio_read_context import studio_read_scope, current_studio_read
from .recommendations import semantic_role


def authorize(account, kind, pk):
    # Deliberately fail closed even if the legacy development auth toggle is off.
    if account is None:
        raise ServiceError('Please sign in to use Studio AI.', 'unauthenticated', 401)
    if account.role not in ('learner', 'staff', 'admin'):
        raise ServiceError('Studio AI is unavailable for this account.', 'forbidden', 403)
    if account.role == 'learner' and account.subject_id != pk:
        raise ServiceError('Learner not found.', 'not_found', 404)
    if kind not in ('commercial', 'apprenticeship'):
        raise ServiceError('Learner not found.', 'not_found', 404)


@studio_read_scope()
def resolve(account, kind, pk, selection, *, question=''):
    authorize(account, kind, pk)
    owner = canonical_learning.require_profile(pk)
    if owner['learner_type'] != kind:
        raise ServiceError('Learner not found.', 'not_found', 404)
    # The endpoint's eligibility check already prepared the authoritative plan.
    # Reuse only the matching source in this request, never another learner's
    # plan or a process cache. Weekly still validates identity and selection.
    prepared = [plan for key,plan in current_studio_read()['plans'].items() if key[:2] == (kind, pk)]
    if len(prepared) == 1:
        source = prepared[0].context.source
    else:
        try:
            source = SOURCE_MODELS[kind].all_learners.only(*WEEKLY_SOURCE_FIELDS).get(pk=pk)
        except ObjectDoesNotExist:
            raise ServiceError('Learner not found.', 'not_found', 404)
    # This is the existing read-only, selected-module Studio projection. No
    # learner_detail endpoint, ensure_* helper or full Training Plan fetch.
    plan = read_dashboard_weekly(source, pk, module_id=selection['moduleId'],
        week_id=selection['weekId'], prefer_current=False, module_navigation=True,
        home_projection=True)
    selected = plan.get('selectedWeek')
    week = next((w for w in plan['weeks'] if selected and w['id'] == selected['weekId']), None)
    if not week or week['moduleId'] != selection['moduleId']:
        raise ServiceError('This assigned week is unavailable.', 'not_found', 404)
    from .week_reference import requested_week
    target = requested_week(question, plan['weeks'], selection['moduleId'], week)
    active_id = selection.get('activityId')
    if target is not None and target['id'] != week['id']:
        target_id = slot_id(target['moduleId'], dict(type=target['kind'], slotNumber=target['slotNumber']))
        plan = read_dashboard_weekly(source, pk, module_id=selection['moduleId'],
            week_id=target_id, prefer_current=False, module_navigation=True, home_projection=True)
        selected = plan.get('selectedWeek')
        week = next((w for w in plan['weeks'] if selected and w['id'] == selected['weekId']), None)
        if not week or week.get('weekId') != target.get('weekId') or week['moduleId'] != selection['moduleId']:
            raise ServiceError('The requested assigned week could not be verified.', 'not_found', 404)
        active_id = None  # An open activity belongs to the original selection.
    rows = selected['activities']
    if len(rows) > 150:
        raise ServiceError('This week is too large for Studio AI. Please use the week menu.', 'context_limit', 413)
    physical = week.get('weekId')
    points = project_points([(a['id'], physical, week['moduleId']) for a in rows],
        read_configurations([physical]) if physical else {}).get('weeks', {}).get(physical, {}).get('points', [])
    result = project(kind, plan, week, rows, points, active_id)
    from .assignment_scope import ResolvedAssignment, ResolvedContext
    return ResolvedContext(result, ResolvedAssignment(owner['id'], kind, pk,
        result['moduleId'], result['_physicalWeekId'], frozenset(a['id'] for a in result['activities'])))


def project(kind, plan, week, rows, points, active_id=None):
    """Explicit allowlist: no names, email, URLs, HTML, answers or submissions."""
    activities = []
    for row in rows:
        studio = row.get('studio') or {}
        if studio.get('navigationOnly') is True:
            continue
        activities.append(dict(id=str(row['id']), title=str(row['title'])[:240],
            semanticRole=semantic_role(row),
            type=row['type'], status=row['status'], available=row.get('contentAvailable') is True,
            required=has_required_hours(row.get('expectedHours')), pointNumber=row.get('pointNumber'),
            isQuiz=bool(row.get('isQuiz') or row['type'] == 'quiz'),
            weeklyRole=studio.get('weeklyRole'), sourceContentType=row.get('sourceContentType'),
            sectionId=studio.get('sectionId'), sectionTitle=studio.get('sectionTitle'),
            sectionKind=studio.get('sectionKind')))
    ids = {a['id'] for a in activities}
    readings = {a['id'] for a in activities if a['type'] == 'reading' and a['available']
                and a['semanticRole'] not in ('poster', 'overview')}
    original = {str(row['id']): row for row in rows}
    for a in activities:
        row = original[a['id']]
        direct = row.get('sourceReadingComponentIds') or []
        references = direct or row.get('additionalPointReadingRoomIds') or []
        a['readingComponentIds'] = [cid for cid in references if cid in readings]
        a['tutorConversation'] = (a['type'].lower() in ('audio', 'podcast') and not a['isQuiz']
            and (a['sourceContentType'] == 'point_narrated' or bool(direct))
            and bool(a['readingComponentIds']))
        aliases = []
        if a['tutorConversation']:
            aliases.append('Tutor conversation')
        if (a['weeklyRole'] or a['sourceContentType']) == 'chapter_reading':
            aliases.append('KBC Book Reading')
        if (a['weeklyRole'] or a['sourceContentType']) == 'podcast':
            aliases.append('Weekly podcast')
        a['navigationAliases'] = aliases
    projected_points = [dict(id=p['id'], title=p['title'][:240],
        componentIds=[cid for cid in p['componentIds'] if cid in ids]) for p in points]
    projected_points = [p for p in projected_points if p['componentIds']]
    # Source sections are canonical Studio metadata (including Risk sections).
    # Navigation uses an assigned member, so the browser resolves its actual
    # displayed group instead of trusting an invented section URL.
    for a in activities:
        if a['sectionKind'] != 'point' or not a['sectionId'] or not a['sectionTitle']:
            continue
        if any(a['id'] in p['componentIds'] for p in projected_points):
            continue
        key = 'section:' + a['sectionId']
        point = next((p for p in projected_points if p['id'] == key), None)
        if point is None:
            point = dict(id=key, title=a['sectionTitle'][:240], componentIds=[])
            projected_points.append(point)
        point['componentIds'].append(a['id'])
    # Match Studio's allocated-hours rule and required Point knowledge checks.
    required_numbers = {a['pointNumber'] for a in activities if a['required'] and a['pointNumber']}
    required_members = set()
    for point in projected_points:
        members = [a for a in activities if a['id'] in point['componentIds']]
        if any(a['required'] for a in members):
            required_members.update(a['id'] for a in members)
        numbers = {a['pointNumber'] for a in members if a['pointNumber']}
        point['number'] = next(iter(numbers)) if len(numbers) == 1 else None
    for a in activities:
        if a['isQuiz'] and (a['id'] in required_members or a['pointNumber'] in required_numbers):
            a['required'] = True
    if active_id and active_id not in ids:
        raise ServiceError('This assigned activity is unavailable.', 'not_found', 404)
    result = dict(learnerType=kind, moduleId=week['moduleId'],
        moduleTitle=next((m['title'] for m in plan['modules'] if m['id'] == week['moduleId']), '')[:240],
        weekId=slot_id(week['moduleId'], dict(type=week['kind'], slotNumber=week['slotNumber'])),
        weekTitle=week['title'][:240], weekNumber=week['weekNumber'],
        activeActivityId=active_id, activities=activities, learningPoints=projected_points)
    result['_physicalWeekId'] = week.get('weekId')
    from .week_reference import teaching_number
    result['teachingWeekNumber'] = teaching_number(week)
    selected = plan.get('selectedWeek') or {}
    result['_weekProgress'] = {key: week.get(key) for key in ('progress', 'completedActivities', 'totalActivities')}
    result['_weekContent'] = [('Introduction', selected.get('introduction') or ''),
        ('Learning outcomes', '\n'.join(v for v in selected.get('learningOutcomes', []) if isinstance(v, str)))]
    if len(json.dumps(result)) > 60000:
        raise ServiceError('This week is too large for Studio AI.', 'context_limit', 413)
    return result
