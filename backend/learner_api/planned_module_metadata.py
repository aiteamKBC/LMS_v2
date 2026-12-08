"""Read target metadata for historical subjects already authorized by callers."""
from django.db import connections

from curriculum_api.learning_storage import read_sql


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
        cursor.execute(read_sql('''SELECT module_catalogue_id AS id,total_otjh,weeks_number,source_type,
            sessions_number,start_date,end_date
            FROM curriculum.modules WHERE module_catalogue_id=ANY(%s)
              AND (deleted_at IS NULL OR COALESCE(deleted_via_parent,'')<>'')''', cursor.db), [missing])
        return {**modules, **{row['id']: row for row in rows(cursor)}}
