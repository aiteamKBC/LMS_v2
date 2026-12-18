"""Historical completion for owned imported plan components, without ledger writes.

The retained import crosswalk identifies the component copy in this exact
module/week. Source catalogue component refs can point at a different copy of
reused material, so they cannot establish this placement by themselves.
"""
from collections import defaultdict

from curriculum_api.week_visibility import visible_child_sql, visible_week_sql
from . import canonical_learning as canonical


def _historical_content(component):
    # Attendance-backed delivery keeps its existing meeting/requirements rule.
    return str(component.get('type') or '').replace('-', '_') not in {'live_session', 'recording_placeholder'}


def annotate_source_completion(owner, components, records, *, excluded_modules=()):
    """Enrich My Learning display only; never manufacture attempts or hours."""
    eligible = [c for c in components if c.get('moduleId') not in excluded_modules and _historical_content(c)]
    component_ids = sorted({c['componentId'] for c in eligible if c.get('componentId')})
    module_ids = sorted({c['moduleId'] for c in eligible if c.get('moduleId')})
    if not component_ids or not module_ids or not records:
        return components
    courses = canonical.owned_source_courses(owner, module_ids=module_ids)
    if not courses:
        return components
    # Expand each historical crosswalk once. A lateral scan inside the plan
    # join can otherwise reparse the whole export per owned component.
    definitions = canonical.query(f'''WITH exports AS MATERIALIZED (
        SELECT course_id,CASE WHEN jsonb_typeof(curriculum)='string'
            THEN (curriculum #>> '{{}}')::jsonb ELSE curriculum END AS payload
        FROM "MBA".course_curriculum WHERE course_id=ANY(%s)),
        placements AS MATERIALIZED (
            SELECT e.course_id::text AS course_ref, section->>'week_id' AS week_id,
                   material->>'component_id' AS component_id,
                   (CASE
                       WHEN material->>'component_kind'='quiz' OR material->>'post_type'='stm-quizzes' THEN 'quiz:'
                       WHEN material->>'component_kind'='lesson' OR material->>'post_type'='stm-lessons' THEN 'material:'
                   END) || (material->>'source_component_id') AS activity_id
            FROM exports e
            CROSS JOIN LATERAL jsonb_array_elements(e.payload->'sections') section
            CROSS JOIN LATERAL jsonb_array_elements(section->'materials') material)
        SELECT DISTINCT sc.source_course_ref,a.source_activity_id,
            c.id AS component_id,c.module_catalogue_id AS module_id
        FROM "Learner".learner_training_plan_modules pm
        JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
        JOIN "Learner".learner_training_plan_components pc ON pc.plan_week_id=pw.id
        JOIN curriculum.modules m ON m.module_catalogue_id=pm.curriculum_module_id
            AND m.source_type='mba-legacy'
        JOIN curriculum.source_courses sc ON sc.curriculum_module_ref=m.module_catalogue_id
            AND sc.source_course_ref=m.source_id::text AND sc.source_system='old_lms'
            AND sc.deleted_at IS NULL AND sc.id=ANY(%s)
        JOIN placements p ON p.course_ref=sc.source_course_ref
        JOIN curriculum.weeks w ON w.id=pw.curriculum_week_id
            AND w.id=p.week_id AND w.module_catalogue_id=m.module_catalogue_id
        JOIN curriculum.components c ON c.id=pc.curriculum_component_id
            AND c.id=p.component_id AND c.week_id=w.id
            AND c.module_catalogue_id=m.module_catalogue_id
        JOIN curriculum.source_activities a ON a.source_course_id=sc.id
            AND a.source_system='old_lms' AND a.deleted_at IS NULL
            AND a.source_activity_id=p.activity_id
        WHERE pm.learner_id=%s AND c.id=ANY(%s)
          AND {visible_week_sql('w')} AND {visible_child_sql('c')}
        ORDER BY sc.source_course_ref,a.source_activity_id,c.id''',
        [[int(c['source_course_ref']) for c in courses], [c['id'] for c in courses], owner['id'], component_ids])
    return project_source_completion(components, records,
        canonical.learner_course_catalogue(courses, definitions))


def project_source_completion(components, records, definitions):
    """Require unique typed identities in both directions; titles never match."""
    owned = {c['componentId']: c for c in components if c.get('componentId')}
    by_component, by_source = defaultdict(set), defaultdict(set)
    for definition in definitions:
        component = owned.get(definition['component_id'])
        if component is None or not _historical_content(component) or component.get('moduleId') != definition['module_id']:
            continue
        key = (str(definition['source_course_ref']), definition['source_activity_id'])
        kind = 'quiz' if component.get('isQuiz') or component.get('type') == 'quiz' else 'material'
        # Keep contradictory candidates in the ambiguity indexes: filtering a
        # bad candidate must not make an otherwise ambiguous route look unique.
        by_component[definition['component_id']].add(key)
        by_source[key].add((definition['component_id'], kind))
    candidates = {}
    for ident, keys in by_component.items():
        if len(keys) != 1:
            continue
        key = next(iter(keys))
        targets = by_source[key]
        if len(targets) != 1 or not key[1].startswith(next(iter(targets))[1] + ':'):
            continue
        candidates[key] = {'source_course_ref': key[0], 'source_activity_id': key[1], 'component_id': ident}
    done = set()
    for record, placements in canonical.course_record_placements(candidates, records, include_catalogue=True):
        if not record.get('deleted_at') and not record.get('hours_only') and canonical.counts_as_completed(record, include_source_evidence='completed' in record):
            done.update(d['component_id'] for d in placements)
    return [{**c, 'sourceCompleted': True} if c.get('componentId') in done else c for c in components]
