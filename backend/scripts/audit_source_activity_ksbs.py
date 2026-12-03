"""Read-only canonical source-activity KSB integrity audit.

The legacy command name is retained for operators, but every query targets the
current normalized Curriculum schema. No fixed row totals are treated as an
integrity rule and no local or database state is written.
"""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from curriculum_api.source_activity_ksbs import relation
from verify_inclusion_canonical_targets import connect_development


CHECKS = {
    'removed_relations_present': '''SELECT count(*) FROM (VALUES
        (to_regclass('curriculum.source_activity_ksbs')),
        (to_regclass('curriculum.source_activity_ksbs_normalized')),
        (to_regclass('curriculum.standard_ksbs'))) removed(relation)
        WHERE relation IS NOT NULL''',
    'orphan_source_activities': '''SELECT count(*)
        FROM curriculum.ksb_source_activity_mappings mapping
        LEFT JOIN curriculum.source_activities activity ON activity.id=mapping.source_activity_id
        WHERE mapping.source_activity_id IS NOT NULL AND activity.id IS NULL''',
    'orphan_standard_definitions': '''SELECT count(*)
        FROM curriculum.ksb_source_activity_mappings mapping
        LEFT JOIN curriculum.ksb_standard_definitions definition
          ON definition.id=mapping.standard_ksb_id
        WHERE mapping.standard_ksb_id IS NOT NULL AND definition.id IS NULL''',
    'invalid_mapping_statuses': '''SELECT count(*)
        FROM curriculum.ksb_source_activity_mappings
        WHERE mapping_status NOT IN ('verified','unresolved','ambiguous_or_incompatible')''',
    'verified_standard_version_mismatches': '''SELECT count(*)
        FROM curriculum.ksb_source_activity_mappings mapping
        JOIN curriculum.source_activities activity ON activity.id=mapping.source_activity_id
        JOIN curriculum.source_courses course ON course.id=activity.source_course_id
        JOIN curriculum.programmes programme
          ON programme.programme_id=course.curriculum_programme_ref
        JOIN curriculum.ksb_standard_definitions definition
          ON definition.id=mapping.standard_ksb_id
        WHERE mapping.mapping_status='verified'
          AND (programme.standard_ref,programme.standard_version)
              IS DISTINCT FROM (definition.standard_ref,definition.standard_version)''',
    'duplicate_source_definition_pairs': '''SELECT count(*) FROM (
        SELECT source_activity_id,standard_ksb_id
        FROM curriculum.ksb_source_activity_mappings
        WHERE source_activity_id IS NOT NULL AND standard_ksb_id IS NOT NULL
        GROUP BY 1,2 HAVING count(*)>1) duplicate''',
    'projection_duplicate_codes': f'''SELECT count(*) FROM (
        SELECT activity_id,item->>'code'
        FROM {relation()} projected
        CROSS JOIN LATERAL jsonb_array_elements(projected.ksbs) item
        GROUP BY 1,2 HAVING count(*)>1) duplicate''',
}


def main():
    with connect_development() as connection:
        identity = connection.execute(
            "SELECT current_database(),current_setting('neon.project_id'),"
            "current_setting('neon.branch_id'),current_setting('transaction_read_only')"
        ).fetchone()
        expected = ('neondb', 'green-term-97168878', 'br-raspy-sky-abvs8lq9', 'on')
        if identity != expected:
            raise RuntimeError('The verified read-only Development branch is not selected.')
        results = {name: connection.execute(sql).fetchone()[0] for name, sql in CHECKS.items()}
        connection.rollback()
    print(json.dumps({'identity': identity, 'defectCounts': results}, indent=2, default=str))
    return int(any(results.values()))


if __name__ == '__main__':
    raise SystemExit(main())
