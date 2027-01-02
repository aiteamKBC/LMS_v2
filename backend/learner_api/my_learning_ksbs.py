"""Narrow, read-only KSB point facts for the My Learning subject cards."""
from django.db import connections
from curriculum_api.canonical_read_sql import standard_ksb_join_sql
from curriculum_api.catalogue.infrastructure.course_storage_reads import read_sql
from curriculum_api.source_activity_ksbs import relation as source_activity_ksbs_relation
from curriculum_api.week_visibility import visible_child_sql

from . import canonical_learning as canonical
from . import journal_sources
from .dashboard_metrics import point_codes, ratio, unavailable
from .ksb_domain import official_progress_relation
from .ksb_exclusions import and_not_excluded
from .ksb_domain import learner_definition_condition


def read_catalogue_ksb_mappings(owner, definitions):
    """Read saved requirements for the employer's unstarted imported activities.

    Typed catalogue references are not audit activity IDs. Resolve their stored
    source identity inside this owner's exact, visible course membership.
    Quiz/material identities come from stored provenance, never title matches.
    Recorded learner progress remains authoritative when the caller merges it.
    """
    references = sorted({(str(row['source_course_ref']), row['source_activity_id']) for row in definitions})
    if not references:
        return {}
    source_activity_ksbs = source_activity_ksbs_relation('a.id')
    learner_activity_ksbs = journal_sources.table('learner_activity_ksbs')
    rows = canonical.query(f'''
        SELECT a.source_activity_id,c.source_course_ref,
            CASE WHEN jsonb_typeof(mapping.ksbs)='array' THEN
                (SELECT coalesce(jsonb_agg(CASE WHEN jsonb_typeof(item)='object' THEN
                    jsonb_strip_nulls(jsonb_build_object('code',item->'code',
                        'ksbCode',item->'ksbCode','ksb_code',item->'ksb_code'))
                    ELSE item END),'[]'::jsonb) FROM jsonb_array_elements(mapping.ksbs) item)
                ELSE mapping.ksbs END AS mappings
        FROM unnest(%s::text[],%s::text[]) wanted(course,activity)
        JOIN curriculum.source_courses c ON c.source_course_ref=wanted.course
            AND c.source_system='old_lms' AND c.deleted_at IS NULL
        JOIN "Learner".learner_source_course_memberships m ON m.source_course_id=c.id
            AND m.learner_id=%s AND m.deleted_at IS NULL
        JOIN "Learner".learners l ON l.id=m.learner_id
        JOIN curriculum.source_activities a ON a.source_course_id=c.id
            AND a.source_activity_id=wanted.activity AND a.source_system='old_lms' AND a.deleted_at IS NULL
        CROSS JOIN LATERAL (SELECT coalesce(CASE
            WHEN a.source_payload->>'activity_id' ~ '^[1-9][0-9]*$'
            THEN (a.source_payload->>'activity_id')::bigint END,a.source_material_id) AS activity_id) origin
        LEFT JOIN LATERAL {source_activity_ksbs} ak ON ak.activity_id=origin.activity_id
        LEFT JOIN {learner_activity_ksbs} lk
            ON lk.activity_id=origin.activity_id AND lk.aptem_id=l.aptem_id
        LEFT JOIN "Last_audit".activities old ON old.activity_id=origin.activity_id
        CROSS JOIN LATERAL (SELECT coalesce(
            CASE WHEN lk.source_preference='learner' THEN lk.ksbs ELSE ak.ksbs END,
            old.raw #> '{{live_lms_component,ksbs}}') AS ksbs) mapping
    ''', [[course for course, _ in references], [activity for _, activity in references], owner['id']])
    facts = {}
    for row in rows:
        if row['mappings'] is not None:
            codes = point_codes(row['mappings'])
            if codes is not None:
                facts[f"catalogue:{row['source_course_ref']}:{row['source_activity_id']}"] = codes
    return facts


def read_card_ksb_mappings(owner, native, record_ids):
    """Read codes in batches within the card's existing assignment/lineage scope.

    Mappings already present in the native projection take precedence over a
    normalized lookup. Historical codes come only from this learner's exact
    progress rows.
    """
    components = [*native.get('components', []), *native.get('retiredQuizComponents', [])]
    facts = {}
    component_ids = sorted({str(c['componentId']) for c in components if c.get('componentId')})
    connection = connections['enrolment']
    if component_ids:
        # Same codes, order and empty-list rows as component_ksb_codes_sql, but
        # grouped once over this learner's eligible definitions: a per-component
        # subquery made Postgres probe every definition of the standard for
        # every component (~565k index probes for an 8k-component plan).
        rows = canonical.query(read_sql(f'''
            WITH eligible AS MATERIALIZED (
                SELECT standard_ksb.id FROM curriculum.ksb_standard_definitions standard_ksb
                WHERE {learner_definition_condition('standard_ksb','%s')}
            ), visible AS MATERIALIZED (
                SELECT c.id FROM curriculum.components c
                WHERE c.id=ANY(%s) AND {visible_child_sql('c')}
            ), mapped AS (
                SELECT mapping.component_id,
                    jsonb_agg(jsonb_build_object(
                        'code',standard_ksb.ksb_code
                    ) ORDER BY standard_ksb.ksb_code,mapping.id) AS codes
                FROM visible
                JOIN curriculum.ksb_component_mappings mapping ON mapping.component_id=visible.id
                {standard_ksb_join_sql('mapping', 'standard_ksb')}
                WHERE mapping.status='active'
                  AND standard_ksb.id IN (SELECT id FROM eligible)
                  AND nullif(btrim(standard_ksb.ksb_code),'') IS NOT NULL
                GROUP BY mapping.component_id
            )
            SELECT visible.id AS component_id,
                coalesce(mapped.codes,'[]'::jsonb) AS normalized_mappings
            FROM visible LEFT JOIN mapped ON mapped.component_id=visible.id
        ''', connection), [owner['id'],component_ids])
        for row in rows:
            facts.setdefault(row['component_id'], point_codes(row['normalized_mappings']))

    owned_ids = sorted({int(record_id) for ids in record_ids.values() for record_id in ids
                        if str(record_id).isdigit()})
    if owned_ids:
        rows = canonical.query('''
            SELECT p.id,coalesce(jsonb_agg(k.ksb_code)
                FILTER (WHERE k.ksb_code IS NOT NULL),'[]'::jsonb) AS codes
            FROM "Learner".learner_progress_entries p
            LEFT JOIN ''' + official_progress_relation() + ''' k ON k.progress_id=p.id
            ''' + and_not_excluded('k', connection) + '''
            WHERE p.learner_id=%s AND p.deleted_at IS NULL AND p.id=ANY(%s)
            GROUP BY p.id
        ''', [owner['id'], owned_ids])
        by_record = {str(row['id']): point_codes(row['codes']) for row in rows}
        for (course, activity), ids in record_ids.items():
            codes = [by_record.get(str(record_id)) for record_id in ids]
            if codes and all(value is not None for value in codes):
                facts[f'catalogue:{course}:{activity}'] = set().union(*codes)
    return facts


def card_ksb_progress(items, mappings, *, completion_overrides=None):
    """Use the plan's rule: one point per activity/code, not per activity.

    Repeated codes in one activity count once; another activity has its own
    points. Unknown mappings must not make a partial denominator look complete.
    """
    completed = total = missing = 0
    for item in items:
        component = item.get('component')
        if component is not None:
            ident = component.get('componentId')
            codes = mappings.get(ident) if ident else point_codes(component.get('ksbMappings') or [])
        else:
            codes = mappings.get(item['activity_id'])
        if codes is None:
            missing += 1
            continue
        total += len(codes)
        achieved = (completion_overrides or {}).get(component.get('componentId'), item['completed']) if component is not None else item['completed']
        if achieved:
            completed += len(codes)
    if missing:
        return {**unavailable('activity_points_missing'), 'unmappedActivities': missing,
                'mappedCompleted': completed, 'mappedTotal': total}
    return ratio(completed, total)
