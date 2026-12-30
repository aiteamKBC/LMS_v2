"""Reads for the learner activity status: the display override and audit tables, the row
query and lock clause, the activity records of learners and components, and a once-read
protected-months reader.
"""
from django.db import connection


TABLES = ('learner_activity_display_overrides', 'learner_activity_display_audit')


def table(name, schema='Learner'):
    return f'"{schema}"."{name}"' if connection.vendor == 'postgresql' else f'"{name}"'


def query(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        if cursor.description is None:
            return []
        keys = [col[0] for col in cursor.description]
        return [dict(zip(keys, row)) for row in cursor.fetchall()]


def lock():
    return ' FOR UPDATE' if connection.vendor == 'postgresql' else ''


def protected_months_reader(learner_ids):
    """``protected_months`` for any subset of ``learner_ids``, read once.

    One learner's protected months come from that learner's rows alone, so one
    read for every learner of the module answers each caller's subset. The
    hour rows and the attendance register both asked, two queries each.
    """
    known, read = set(), {}

    def protected_months_for(ids):
        wanted = {int(value) for value in ids}
        if not wanted <= known:
            from learner_api.attendance_otjh import protected_months
            missing = sorted((wanted | set(learner_ids)) - known)
            read.update(protected_months(missing, query, table))
            known.update(missing)
        return {learner: months for learner, months in read.items() if learner in wanted}
    return protected_months_for


def load_records(learner_ids, component_ids, module_id=None):
    # With module_id the same read also returns rows tagged with the module but
    # linked to no current component (an earlier version of its activities).
    if not learner_ids or not (component_ids or module_id):
        return []
    learner_slots = ','.join(['%s'] * len(learner_ids))
    component_slots = ','.join(['%s'] * len(component_ids))
    matches = [f"coalesce(curriculum_component_fk,nullif(trim(curriculum_component_ref),''),nullif(trim(component_ref),'')) IN ({component_slots})"] if component_ids else []
    if module_id:
        matches.append(f'''(module_ref=%s OR (nullif(trim(module_ref),'') IS NULL AND
            (trim(module_title)=%s OR lower(trim(module_title))=(SELECT lower(trim(title))
             FROM {table('modules', 'curriculum')} WHERE module_catalogue_id=%s))))''')
    return query(f'''SELECT * FROM {table('learner_progress_entries')}
        WHERE learner_id IN ({learner_slots}) AND ({' OR '.join(matches)})
          AND deleted_at IS NULL AND coalesce(kind,'') <> 'activity_event'
          ORDER BY id''', [*learner_ids, *component_ids, *([module_id] * 3 if module_id else [])])
