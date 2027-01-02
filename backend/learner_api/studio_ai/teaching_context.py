"""Content-only projection over the existing canonical Studio navigation gate."""
from .context import resolve, authorize, project
from learner_api.studio_read_context import studio_read_scope, current_studio_read


@studio_read_scope()
def resolve_teaching(account, kind, pk, selection, *, question=''):
    if not selection or not selection['weekId'].startswith(('slot:', 'reading:')):
        return None
    authorize(account, kind, pk)
    prepared = [p for key,p in current_studio_read()['plans'].items() if key[:2] == (kind, pk)]
    # Ambiguous/generated rails still use the complete canonical reader. An
    # independent authored rail has already resolved identity, effective plan,
    # current-module eligibility, calendar visibility and the selected week.
    if len(prepared) == 1 and not prepared[0].complete:
        from learner_api.studio_eligibility import require_studio_module
        require_studio_module(kind, pk, selection['moduleId'])
        result = from_prepared(account, kind, pk, selection, question, prepared[0])
    else:
        result = resolve(account, kind, pk, selection, **({'question': question} if question else {}))
    result['_teachingOnly'] = True
    return result


def from_prepared(account, kind, pk, selection, question, prepared):
    from old_otjh.service import ServiceError
    from learner_api import canonical_learning
    from learner_api.dashboard_weekly import slot_id
    from learner_api.weekly_presentation import weekly_presentation
    from learner_api.web_week_points import project_points
    from curriculum_api.web_week_points import read_configurations
    from curriculum_api.week_visibility import visible_child_sql, visible_week_sql
    from learner_api.module_placement_sql import current_module_sql
    from learner_api.learner_detail import _RESOURCE_URL_KEYS
    from .assignment_scope import ResolvedAssignment, ResolvedContext
    from .knowledge.search import ASSIGNMENT_CTES
    from .week_reference import requested_week

    authorize(account, kind, pk)
    owner = canonical_learning.require_profile(pk)
    if owner['learner_type'] != kind:
        raise ServiceError('Learner not found.', 'not_found', 404)
    mid = selection['moduleId']
    weeks = [w for w in prepared.navigation['weeks'] if w['moduleId'] == mid]
    selected = [w for w in weeks if slot_id(mid,dict(type=w['kind'],slotNumber=w['slotNumber'])) == selection['weekId']]
    if len(selected) != 1:
        raise ServiceError('This assigned week is unavailable.', 'not_found', 404)
    week = requested_week(question,weeks,mid,selected[0]) or selected[0]
    wid = week.get('weekId')
    if not wid:
        return resolve(account,kind,pk,selection,question=question)
    active = selection.get('activityId') if week['id'] == selected[0]['id'] else None
    # Keep the SAME cross-plan duplicate counting as retrieval. The subquery
    # chooses candidate IDs, never filters their other placements before HAVING.
    prefix = ASSIGNMENT_CTES.replace('id=ANY(%s)',
        'id IN (SELECT id FROM curriculum.components WHERE module_catalogue_id=%s AND week_id=%s)')
    presence = ' OR '.join(f"coalesce(btrim(c.settings_json->>'{key}'),'') <> ''"
        for key in ('videoUrl','readingContent','podcastUrl','audioUrl','liveSessionUrl','teamsMeetingUrl',*_RESOURCE_URL_KEYS))
    rows = canonical_learning.query(prefix + f''' SELECT c.id,c.title,c.type,
        EXISTS(SELECT 1 FROM curriculum.quiz_component_links q WHERE q.component_id=c.id)
          OR c.type='quiz' OR c.settings_json->>'linkedQuizId' ~ '^[0-9]+$' AS "isQuiz",
        (lower(replace(c.type,'-','_'))<>'video' OR {presence}
          OR coalesce(c.settings_json->>'embedCode','') ~* '<iframe[^>]+src=["'']([^"'']+)["'']'
          OR coalesce(btrim(c.live_sessions_link),'')<>'') AS "contentAvailable"
        FROM owned a JOIN curriculum.components c ON c.id=a.id AND c.week_id=a.wid AND c.module_catalogue_id=a.mid
        JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
        JOIN curriculum.modules m ON m.module_catalogue_id=c.module_catalogue_id
        WHERE {visible_child_sql('c')} AND {visible_week_sql('w')} AND {current_module_sql('m')}
          AND coalesce(btrim(m.title),'')<>'' ORDER BY c.display_order,c.id''',
        [owner['id'],mid,wid,mid,wid,mid,wid])
    if len(rows)>150:
        raise ServiceError('This week is too large for Studio AI. Please use the week menu.', 'context_limit', 413)
    metadata = weekly_presentation(mid,wid,[r['id'] for r in rows],studio=True)
    for row in rows:
        row.update(metadata.get(row['id'],{}))
        # Unknown personal state must never masquerade as learner progress.
        row['status'] = None
    points = project_points([(r['id'],wid,mid) for r in rows],read_configurations([wid])).get('weeks',{}).get(wid,{}).get('points',[])
    titles = getattr(prepared.context.source,'_studio_plan_facts',{}).get('module_titles',{})
    plan = {'modules':[{'id':mid,'title':titles.get(mid,'')}], 'selectedWeek':{}}
    result = project(kind,plan,week,rows,points,active)
    return ResolvedContext(result, ResolvedAssignment(owner['id'],kind,pk,mid,wid,
        frozenset(a['id'] for a in result['activities'])))
