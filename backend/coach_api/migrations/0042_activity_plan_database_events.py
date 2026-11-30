"""Committed, owner-scoped activity changes. No backfill or discovery worker.

Transition tables cover SQL imports as well as ORM/bulk writes. Old AND new
owners are invalidated. The stored dirty marker survives disconnected viewers.
Only the derived Activities projection is written, never hours or progress.
"""
from django.db import migrations

PREFIX = 'coach_activity_event_'
CHANNEL = 'lms_coach_activity_changed'
STORE = 'public.platform_read_models'


def direct(field='learner_id'):
    return f"SELECT (c.row->>'{field}')::bigint learner_id FROM changed c"


def modules(module_sql):
    return f'''WITH RECURSIVE module_ids(module_id) AS (
        {module_sql}
        UNION SELECT child.module_catalogue_id FROM curriculum.modules child
          JOIN module_ids parent ON child.source_id=parent.module_id
    ) SELECT p.learner_id FROM module_ids m
        JOIN "Learner".learner_training_plan_modules p ON p.curriculum_module_id=m.module_id
        UNION SELECT r.scope_id::bigint FROM module_ids m JOIN public.platform_read_models r
          ON r.payload->'activityModuleIds' @> jsonb_build_array(m.module_id)
          AND r.model_key='coach.activity-plan' AND r.scope_type='learner-profile' '''


def courses(course_sql):
    return f'''SELECT m.learner_id FROM ({course_sql}) c
        JOIN "Learner".learner_source_course_memberships m ON m.source_course_id=c.course_id'''


MODULE_ROWS = "SELECT c.row->>'module_catalogue_id' module_id FROM changed c"
PROGRESS = '''SELECT p.learner_id FROM changed c JOIN "Learner".learner_progress_entries p
    ON p.id=(c.row->>'progress_id')::bigint'''
# Fields contributing to catalogue/count identity. Administrative timestamp
# touches don't trigger computation. Every specification includes its identity.
SPECS = [
    ('Learner', 'learner_progress_entries', direct(), None),
    ('Learner', 'learner_activity_sources', direct(), '''id learner_id canonical_progress_id source_system
        source_activity_id source_catalog_activity_id curriculum_component_ref completed activity_status deleted_at'''.split()),
    ('Learner', 'learner_journal_rows', direct(),
        'id learner_id progress_id source_id group_id activity_id activity_date deleted_at'.split()),
    ('Learner', 'learner_source_course_memberships', direct(),
        'id learner_id source_course_id source_relationship source_payload deleted_at'.split()),
    ('Learner', 'learners', direct('id'),
        'id enrolment_id aptem_id learner_type programme_id group_id cohort_id coach_id start_date end_date'.split()),
    ('enrolment', 'Created_users', '''SELECT l.id learner_id FROM changed c
        JOIN "Learner".learners l ON l.enrolment_id=(c.row->>'id')::bigint''',
        'id Learning_plan Training_plan Learner_type aptem_id programme_id group_id cohort_id'.split()),
    ('Learner', 'learner_training_plan_modules', direct(),
        'id learner_id curriculum_module_id position'.split()),
    ('Learner', 'learner_training_plan_weeks', '''SELECT m.learner_id FROM changed c
        JOIN "Learner".learner_training_plan_modules m ON m.id=(c.row->>'plan_module_id')::bigint''', None),
    ('Learner', 'learner_training_plan_components', '''SELECT m.learner_id FROM changed c
        JOIN "Learner".learner_training_plan_weeks w ON w.id=(c.row->>'plan_week_id')::bigint
        JOIN "Learner".learner_training_plan_modules m ON m.id=w.plan_module_id''', None),
    ('Learner', 'learner_progress_historical_components', PROGRESS, None),
    ('Learner', 'learner_activity_reporting_segments', direct(), None),
    ('curriculum', 'source_courses', courses("SELECT (row->>'id')::bigint course_id FROM changed"),
        'id source_system source_course_ref source_course_title curriculum_module_ref deleted_at'.split()),
    ('curriculum', 'source_activities', courses("SELECT (row->>'source_course_id')::bigint course_id FROM changed"),
        '''id source_course_id source_system source_activity_id source_activity_kind source_activity_type
        source_activity_title source_section_ref source_section_title curriculum_component_ref source_position
        source_material_id source_payload deleted_at'''.split()),
    ('curriculum', 'source_materials', courses('''SELECT a.source_course_id course_id FROM changed c
        JOIN curriculum.source_activities a ON a.source_material_id=(c.row->>'material_id')::bigint
          AND a.source_system=c.row->>'source_system' '''), 'id material_id source_system deleted_at'.split()),
    ('curriculum', 'historical_components', '''SELECT p.learner_id FROM changed c
        JOIN "Learner".learner_progress_historical_components h ON h.historical_component_ref=c.row->>'id'
        JOIN "Learner".learner_progress_entries p ON p.id=h.progress_id''', None),
    ('curriculum', 'modules', '(' + modules(MODULE_ROWS) + ''')
        UNION SELECT r.scope_id::bigint FROM changed c JOIN public.platform_read_models r
          ON r.payload->>'activityInheritedGroupId'=c.row->>'group_id'
          AND r.model_key='coach.activity-plan' AND r.scope_type='learner-profile' ''',
        'module_catalogue_id title source_id source_type status group_id programme_id'.split()),
    ('curriculum', 'weeks', modules(MODULE_ROWS), 'id module_catalogue_id status week_number'.split()),
    ('curriculum', 'components', modules(MODULE_ROWS),
        'id module_catalogue_id week_id type title status settings_json copied_from_id'.split()),
    ('curriculum', 'quiz_course_links', modules(MODULE_ROWS), None),
    ('curriculum', 'quiz_component_links', modules('''SELECT a.module_catalogue_id module_id FROM changed c
        JOIN curriculum.components a ON a.id=c.row->>'component_id' '''), None),
    ('curriculum', 'quizzes', '(' + modules('''SELECT w.module_catalogue_id module_id FROM changed c
        JOIN curriculum.weeks w ON w.id=c.row->>'week_id'
        UNION SELECT q.module_catalogue_id FROM changed c JOIN curriculum.quiz_course_links q
          ON q.quiz_id=(c.row->>'id')::bigint
        UNION SELECT a.module_catalogue_id FROM changed c JOIN curriculum.quiz_component_links q
          ON q.quiz_id=(c.row->>'id')::bigint JOIN curriculum.components a ON a.id=q.component_id
        UNION SELECT m.module_catalogue_id FROM changed c JOIN curriculum.modules m
          ON lower(trim(m.title))=lower(trim(c.row->>'module'))''') + ''')
        UNION SELECT p.learner_id FROM changed c JOIN "Learner".learner_progress_entries p
          ON p.quiz_ref=c.row->>'id' ''',
        'id week_id title module programme programme_id status questions'.split()),
    ('MBA', 'course_curriculum', courses('''SELECT s.id course_id FROM changed c
        JOIN curriculum.source_courses s ON s.source_course_ref=c.row->>'course_id'
          AND s.source_system='old_lms' '''), 'course_id curriculum'.split()),
]


def definition(index, owner_sql, fields):
    payload = ('jsonb_build_object(' + ','.join(f"'{f}',r.\"{f}\"" for f in fields) + ')'
               if fields else "to_jsonb(r)-ARRAY['updated_at','ssot_updated_at','last_seen_at','first_seen_at','imported_at']")
    new = f'SELECT {payload} AS row FROM new_rows r'
    old = f'SELECT {payload} AS row FROM old_rows r'
    branches = []
    for op, change in [('INSERT', new), ('DELETE', old), ('UPDATE', f'({new} EXCEPT {old}) UNION ({old} EXCEPT {new})')]:
        branches.append(f"""{'IF' if op == 'INSERT' else 'ELSIF'} TG_OP='{op}' THEN
            WITH changed AS ({change}), owners AS ({owner_sql})
            SELECT array_agg(DISTINCT learner_id ORDER BY learner_id) INTO owner_ids
            FROM owners WHERE learner_id IS NOT NULL;""")
    return f'''CREATE OR REPLACE FUNCTION "Learner".{PREFIX}{index}() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $body$
        DECLARE owner_ids bigint[];
        BEGIN {' '.join(branches)} END IF;
            PERFORM "Learner".invalidate_coach_activity(owner_ids);
            RETURN NULL;
        END $body$'''


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute("SET LOCAL statement_timeout='90s'")
        cursor.execute(f'''CREATE INDEX IF NOT EXISTS coach_activity_module_dependencies_idx
            ON {STORE} USING gin ((payload->'activityModuleIds'))
            WHERE model_key='coach.activity-plan' AND scope_type='learner-profile' ''')
        cursor.execute(f'''CREATE INDEX IF NOT EXISTS coach_activity_group_dependency_idx
            ON {STORE} ((payload->>'activityInheritedGroupId'))
            WHERE model_key='coach.activity-plan' AND scope_type='learner-profile' ''')
        for schema, table, _, fields in SPECS:
            relation = f'"{schema}"."{table}"'
            cursor.execute('SELECT attname FROM pg_attribute WHERE attrelid=to_regclass(%s) AND attnum>0 AND NOT attisdropped', [relation])
            found = {r[0] for r in cursor.fetchall()}
            if not found or set(fields or ()) - found:
                raise RuntimeError(f'Activity events require verified {schema}.{table} schema')
        cursor.execute(f'''CREATE OR REPLACE FUNCTION "Learner".invalidate_coach_activity(owner_ids bigint[])
            RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $body$
            DECLARE offset_index integer;
            BEGIN
                IF coalesce(cardinality(owner_ids),0)=0 THEN RETURN; END IF;
                UPDATE {STORE} SET expires_at=clock_timestamp()
                  WHERE model_key='coach.activity-plan' AND scope_type='learner-profile'
                    AND scope_id=ANY(ARRAY(SELECT id::text FROM unnest(owner_ids) id));
                FOR offset_index IN 1..cardinality(owner_ids) BY 100 LOOP
                    PERFORM pg_notify('{CHANNEL}', json_build_object('kind','source',
                        'ids',owner_ids[offset_index:offset_index+99])::text);
                END LOOP;
            END $body$''')
        for index, (schema, table, owner, fields) in enumerate(SPECS):
            cursor.execute(definition(index, owner, fields))
            for op in ('INSERT', 'UPDATE', 'DELETE'):
                name = f'{PREFIX}{index}_{op.lower()}'
                relation = f'"{schema}"."{table}"'
                cursor.execute(f'DROP TRIGGER IF EXISTS {name} ON {relation}')
                refs = ('OLD TABLE AS old_rows ' if op != 'INSERT' else '') + ('NEW TABLE AS new_rows' if op != 'DELETE' else '')
                cursor.execute(f'''CREATE TRIGGER {name} AFTER {op} ON {relation}
                    REFERENCING {refs} FOR EACH STATEMENT EXECUTE FUNCTION "Learner".{PREFIX}{index}()''')
        cursor.execute(f'''CREATE OR REPLACE FUNCTION "Learner".publish_coach_activity() RETURNS trigger
            LANGUAGE plpgsql SET search_path=pg_catalog AS $body$
            BEGIN
                IF NEW.model_key='coach.activity-plan' AND NEW.scope_type='learner-profile'
                    AND (NEW.payload IS DISTINCT FROM OLD.payload
                         OR NEW.source_revision->'error' IS DISTINCT FROM OLD.source_revision->'error') THEN
                    PERFORM pg_notify('{CHANNEL}',json_build_object('kind','snapshot','ids',
                        ARRAY[NEW.scope_id::bigint])::text);
                ELSIF NEW.model_key='coach.activity-plan' AND NEW.scope_type='learner-profile'
                    AND OLD.source_revision ? 'token' AND NEW.source_revision='{{}}'::jsonb
                    AND NEW.expires_at<=clock_timestamp() THEN
                    -- A source write superseded an in-flight calculation. A
                    -- viewer on another process may have observed its lease;
                    -- hand that exact pending owner back after releasing it.
                    PERFORM pg_notify('{CHANNEL}',json_build_object('kind','source','ids',
                        ARRAY[NEW.scope_id::bigint])::text);
                END IF;
                RETURN NULL;
            END $body$''')
        cursor.execute(f'DROP TRIGGER IF EXISTS coach_activity_snapshot_ready ON {STORE}')
        cursor.execute(f'''CREATE TRIGGER coach_activity_snapshot_ready AFTER UPDATE ON {STORE}
            FOR EACH ROW EXECUTE FUNCTION "Learner".publish_coach_activity()''')


def uninstall(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        for index, (schema, table, _, _) in enumerate(SPECS):
            for op in ('insert', 'update', 'delete'):
                cursor.execute(f'DROP TRIGGER IF EXISTS {PREFIX}{index}_{op} ON "{schema}"."{table}"')
            cursor.execute(f'DROP FUNCTION IF EXISTS "Learner".{PREFIX}{index}()')
        cursor.execute(f'DROP TRIGGER IF EXISTS coach_activity_snapshot_ready ON {STORE}')
        cursor.execute('DROP FUNCTION IF EXISTS "Learner".publish_coach_activity()')
        cursor.execute('DROP FUNCTION IF EXISTS "Learner".invalidate_coach_activity(bigint[])')
        cursor.execute('DROP INDEX IF EXISTS public.coach_activity_module_dependencies_idx')
        cursor.execute('DROP INDEX IF EXISTS public.coach_activity_group_dependency_idx')


class Migration(migrations.Migration):
    dependencies = [('coach_api', '0041_calendar_canonical_owner'), ('read_models', '0002_optimize_outbox_claim_index')]
    operations = [migrations.RunPython(install, uninstall, hints={'learner_schema_migration': True})]
