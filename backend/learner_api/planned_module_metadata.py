"""Read target metadata for historical subjects already authorized by callers."""
from django.db import connections

from curriculum_api.canonical_read_sql import module_expected_otjh_sql
from curriculum_api.learning_storage import read_sql
from curriculum_api.week_visibility import visible_week_sql

from .module_placement_sql import current_module_sql


def with_legacy_targets(subjects, modules, *, links=None):
    """Enrich hour targets without extending the native assignment/content scope.

    Subjects must come from the learner's verified course memberships. An
    absent mapping or a deleted module remains unknown; titles never match IDs.
    """
    links = links or {}
    missing = sorted({(links.get(subject['id']) or {}).get('id') or subject.get('moduleId')
        for subject in subjects if subject['id'].startswith('legacy:')} - {None, '', *modules})
    if not missing:
        return modules
    from .training_plan_dashboard import rows

    with connections['enrolment'].cursor() as cursor:
        cursor.execute(read_sql(f'''SELECT m.module_catalogue_id AS id,
            {module_expected_otjh_sql('m')} AS total_otjh,
            (SELECT COUNT(*) FROM curriculum.weeks w
             WHERE w.module_catalogue_id=m.module_catalogue_id
               AND {visible_week_sql('w')}) AS weeks_number,
            m.source_type,m.sessions_number,m.start_date,m.end_date
            FROM curriculum.modules m WHERE m.module_catalogue_id=ANY(%s)
              AND {current_module_sql('m')}''', cursor.db), [missing])
        return {**modules, **{row['id']: row for row in rows(cursor)}}
