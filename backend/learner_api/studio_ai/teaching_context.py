"""Read only the assigned selected-week teaching metadata, without learner metrics.

Navigation and learner-intelligence keep their canonical full readers. This selector
uses the current active-week ordinal contract and the same availability/presentation
helpers. The persistent retriever independently rechecks authorization and revisions.
"""
from .context import authorize, project, resolve
from .sources import SAFE_TYPES
from .knowledge.store import Store, decoded
from learner_api import canonical_learning
from learner_api.dashboard_weekly import _selection
from learner_api.learner_detail import (_display_component_title, _component_resource_url,
    component_audio_url, _video_url_from_settings, _RESOURCE_URL_KEYS)
from learner_api.weekly_learning import component_content_available, _JS_SPACE
from learner_api.weekly_presentation import presentation_fields, studio_fields, studio_reading_relationships
from learner_api.web_week_points import project_points
from curriculum_api.week_visibility import visible_child_sql, visible_week_sql
from learner_api.module_placement_sql import current_module_sql
from old_otjh.service import ServiceError


def resolve_teaching(account, kind, pk, selection, *, question=''):
    authorize(account, kind, pk)
    from .week_reference import REFERENCE, READING
    if question and (REFERENCE.search(question) or READING.search(question)):
        result = resolve(account, kind, pk, selection, question=question)
        result['_teachingOnly'] = True
        return result
    # Reading-week/legacy selectors retain the established full resolver.
    if not selection or not selection['weekId'].startswith('slot:'):
        return None
    owner = canonical_learning.require_profile(pk)
    if owner['learner_type'] != kind:
        raise ServiceError('Learner not found.', 'not_found', 404)
    module = selection['moduleId']
    ordinal = int(_selection(selection['weekId'], module).rsplit(':', 1)[1])
    keys = tuple(dict.fromkeys((*_RESOURCE_URL_KEYS, 'sourceType','resourceSource','fileSource',
        'readingSource','powerpointSource','uploadSource','videoUrl','embedCode','audioUrl','podcastUrl',
        'recordingSeriesId','recordingSessionNumber','recordingDate','source_content_type','pointNumber',
        'sourceReadingComponentIds','sourceMaterialKey','canonical_component_id','canonical_activity_id',
        'bookNarrationAssetId','publicationBatch','parent_activity_id','teachingWeek','navigationOnly',
        'sourceSectionId','masterstudySectionId','masterstudyCourseId','masterstudyMaterialId','sourceSectionTitle')))
    fields = ','.join(f"'{k}',c.settings_json->'{k}'" for k in keys)
    legacy_fields = ','.join(f"'{k}',legacy.value->'{k}'" for k in keys)
    # Same compact availability gates as the selected-week canonical resolver.
    noise = ('&nbsp;|[' + _JS_SPACE + ']').replace("'", "''")
    sql = f"""WITH owned AS MATERIALIZED (
      SELECT pc.curriculum_component_id AS id,min(pw.curriculum_week_id) AS wid,min(pm.curriculum_module_id) AS mid
      FROM "Learner".learner_training_plan_modules pm
      JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
      JOIN "Learner".learner_training_plan_components pc ON pc.plan_week_id=pw.id
      WHERE pm.learner_id=%s GROUP BY pc.curriculum_component_id HAVING count(*)=1
    ), weeks AS MATERIALIZED (
      SELECT w.*,row_number() OVER(ORDER BY w.display_order,w.week_number,w.id) AS ordinal
      FROM curriculum.weeks w WHERE w.module_catalogue_id=%s AND {visible_week_sql('w')}
    ), selected AS (
      SELECT w.id,w.title,w.ordinal,m.title AS module_title FROM weeks w
      JOIN curriculum.modules m ON m.module_catalogue_id=w.module_catalogue_id
      WHERE w.ordinal=%s AND {current_module_sql('m')}
        AND EXISTS(SELECT 1 FROM "Learner".learner_training_plan_modules pm
          JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
          WHERE pm.learner_id=%s AND pm.retired_at IS NULL AND pm.curriculum_module_id=m.module_catalogue_id
            AND pw.curriculum_week_id=w.id)
    ), activities AS (
      SELECT c.id,c.type,c.title,c.expected_otjh AS hours,c.display_order,
        c.module_catalogue_id,c.week_id,
        jsonb_build_object({fields}) || jsonb_build_object('legacySettings',jsonb_build_object({legacy_fields})) AS presentation,
        coalesce(jsonb_typeof(c.settings_json),'object') NOT IN ('object','null') AS unsupported,
        coalesce(regexp_replace(c.settings_json->>'readingContent','<[^>]*>|&nbsp;|\\s','','g'),'')<>'' AS reading,
        CASE WHEN regexp_replace(regexp_replace(coalesce(c.description,''),'<[^>]*>','','g'),'{noise}','','g')<>''
          THEN 'content' ELSE '' END AS description
      FROM owned o JOIN curriculum.components c ON c.id=o.id AND c.week_id=o.wid AND c.module_catalogue_id=o.mid
      JOIN selected w ON w.id=c.week_id
      CROSS JOIN LATERAL (SELECT CASE
        WHEN jsonb_typeof(c.settings_json->'legacySettings')='object' THEN c.settings_json->'legacySettings'
        WHEN (c.settings_json->>'legacySettings') IS JSON OBJECT THEN (c.settings_json->>'legacySettings')::jsonb
        ELSE '{{}}'::jsonb END AS value) legacy
      WHERE c.module_catalogue_id=%s AND c.type=ANY(%s) AND {visible_child_sql('c')}
        AND NOT EXISTS(SELECT 1 FROM curriculum.quiz_component_links q WHERE q.component_id=c.id)
        AND coalesce(c.settings_json->>'linkedQuizId','')=''
    ) SELECT selected.*,
      coalesce((SELECT jsonb_agg(to_jsonb(a) ORDER BY a.display_order,a.id) FROM activities a),'[]'::jsonb) AS activities,
      (SELECT points_json FROM curriculum.web_week_points p WHERE p.module_id=%s AND p.week_id=selected.id) AS points
      FROM selected"""
    row = Store().one(sql,[owner['id'],module,ordinal,owner['id'],module,list(SAFE_TYPES),module])
    if not row:
        raise ServiceError('This assigned week is unavailable.', 'not_found', 404)
    raw = decoded(row['activities'])
    if any(r['unsupported'] for r in raw) or row['title'].strip().lower() == 'reading week':
        return None
    if len(raw)>150:
        raise ServiceError('This week is too large for Studio AI.', 'context_limit', 413)
    if selection.get('activityId') and selection['activityId'] not in {r['id'] for r in raw}:
        return None
    relationships = studio_reading_relationships(raw,module,row['id'])
    activities=[]
    for r in raw:
        settings=decoded(r['presentation'])
        fields=presentation_fields(settings)
        fields.update(studio_fields(settings,r['title'],module_id=module))
        if r['id'] in relationships:
            fields['sourceReadingComponentIds']=relationships[r['id']]['readingIds']
            fields['additionalPointReadingRoomIds']=relationships[r['id']].get('additionalPointReadingRoomIds',[])
        available=component_content_available(dict(type=r['type'],isQuiz=False,
            videoUrl=_video_url_from_settings(settings),audioUrl=component_audio_url(settings,r['type']),
            resourceUrl=_component_resource_url(settings),hasReadingContent=r['reading'],description=r['description'],
            **{k:settings.get(k) for k in ('recordingSeriesId','recordingSessionNumber','recordingDate')}))
        activities.append(dict(id=r['id'],title=_display_component_title(r['type'],r['title']),type=r['type'],
            status='unknown',contentAvailable=available,expectedHours=r['hours'],isQuiz=False,**fields))
    points=project_points([(a['id'],row['id'],module) for a in activities],
        {row['id']:{'moduleId':module,'points':decoded(row['points']) or []}})['weeks'][row['id']]['points'] if activities else []
    week=dict(moduleId=module,weekId=row['id'],kind='live-session',slotNumber=ordinal,title=row['title'],weekNumber=ordinal)
    result=project(kind,{'modules':[{'id':module,'title':row['module_title']}]},week,activities,points,selection.get('activityId'))
    result['_teachingOnly']=True
    from .assignment_scope import ResolvedAssignment, ResolvedContext
    return ResolvedContext(result, ResolvedAssignment(owner['id'], kind, pk, module, row['id'],
        frozenset(a['id'] for a in activities)))
