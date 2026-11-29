"""Independent Free Course KSB evidence and achievement projections.

The dedicated relation is optional during the application-first deployment
window. The consolidated FC-05 SQL backfills every completed component before
removing legacy ledger rows. Once installed, write errors remain transactional
and are never converted into fabricated success.
"""

from collections import defaultdict

from django.db import connections

RELATION = '"Learner".ksb_learner_free_course_progress'


def relation_exists(cursor):
    cursor.execute("SELECT to_regclass(%s)", [RELATION])
    return cursor.fetchone()[0] is not None


def project_configured_evidence(learner_id, component_ref, free_course_ref, *, cursor=None):
    """Copy active configured mappings for one completed dedicated component."""
    if cursor is None:
        with connections['enrolment'].cursor() as owned_cursor:
            return project_configured_evidence(
                learner_id, component_ref, free_course_ref, cursor=owned_cursor,
            )
    if not relation_exists(cursor):
        return 0
    cursor.execute(f'''INSERT INTO {RELATION} (
          free_course_progress_id,evidence_key,evidence_origin,
          ksb_code,ksb_description,standard_ksb_id,classification,weight,
          weight_class,source_type,source_id,mapping_status,is_excluded,
          exclusion_reason,exclusion_metadata,legacy_definition_snapshot,
          evidence_accepted,free_course_mapping_id,lineage_metadata)
        SELECT progress.id,'catalogue:' || mapping.id,'configured',
          definition.ksb_code,definition.ksb_description,mapping.standard_ksb_id,
          mapping.classification,mapping.weight,mapping.weight_class,
          coalesce(mapping.source_type,''),coalesce(mapping.source_id,''),
          'verified',false,NULL,NULL,NULL,true,mapping.id,
          jsonb_build_object(
            'mappingStatus',mapping.status,
            'mappingCreatedAt',mapping.created_at,
            'mappingUpdatedAt',mapping.updated_at,
            'sourceRelation','curriculum.ksb_free_course_mappings')
        FROM "Learner".learner_free_course_progress progress
        JOIN curriculum.ksb_free_course_mappings mapping
          ON mapping.free_component_id=progress.component_ref
         AND mapping.status='active'
        JOIN curriculum.ksb_standard_definitions definition
          ON definition.id=mapping.standard_ksb_id
        WHERE progress.learner_id=%s
          AND progress.component_ref=%s
          AND progress.free_course_ref=%s
          AND progress.status='active' AND progress.deleted_at IS NULL
          AND progress.is_completed IS TRUE
        ON CONFLICT (free_course_progress_id,evidence_key) DO NOTHING''',
        [learner_id, component_ref, free_course_ref])
    return cursor.rowcount


def achievements_by_course(learner_id, course_ids, *, cursor=None):
    """Return independent evidence and achievement totals per owned course."""
    course_ids = list(dict.fromkeys(str(value) for value in course_ids if str(value or '')))
    if not course_ids:
        return {}
    if cursor is None:
        with connections['enrolment'].cursor() as owned_cursor:
            return achievements_by_course(learner_id, course_ids, cursor=owned_cursor)
    if not relation_exists(cursor):
        return {course_id: empty_achievement() for course_id in course_ids}
    cursor.execute(f'''SELECT progress.free_course_ref,evidence.standard_ksb_id,
          evidence.ksb_code,evidence.ksb_description,
          count(*) AS evidence_count,
          count(*) FILTER (WHERE evidence.evidence_accepted IS TRUE
            AND evidence.mapping_status='verified'
            AND evidence.is_excluded IS FALSE
            AND progress.is_completed IS TRUE) AS achieved_evidence_count
        FROM {RELATION} evidence
        JOIN "Learner".learner_free_course_progress progress
          ON progress.id=evidence.free_course_progress_id
        WHERE progress.learner_id=%s
          AND progress.free_course_ref=ANY(%s)
          AND progress.status='active' AND progress.deleted_at IS NULL
        GROUP BY progress.free_course_ref,evidence.standard_ksb_id,
          evidence.ksb_code,evidence.ksb_description
        ORDER BY progress.free_course_ref,evidence.standard_ksb_id NULLS LAST,
          evidence.ksb_code,evidence.ksb_description''', [learner_id, course_ids])
    result = {course_id: empty_achievement() for course_id in course_ids}
    definitions = defaultdict(list)
    for course_id, definition_id, code, description, evidence_count, achieved_count in cursor.fetchall():
        course_id = str(course_id)
        evidence_count = int(evidence_count)
        achieved_count = int(achieved_count)
        result[course_id]['evidenceCount'] += evidence_count
        result[course_id]['achievedEvidenceCount'] += achieved_count
        definitions[course_id].append({
            'standardKsbId': str(definition_id) if definition_id is not None else None,
            'code': code,
            'description': description,
            'resolved': definition_id is not None,
            'evidenceCount': evidence_count,
            'achievedEvidenceCount': achieved_count,
            'achieved': achieved_count > 0,
        })
    for course_id, rows in definitions.items():
        result[course_id]['definitions'] = rows
        result[course_id]['achievedDefinitionCount'] = sum(row['achieved'] for row in rows)
    return result


def empty_achievement():
    return {
        'evidenceCount': 0,
        'achievedEvidenceCount': 0,
        'achievedDefinitionCount': 0,
        'definitions': [],
    }
