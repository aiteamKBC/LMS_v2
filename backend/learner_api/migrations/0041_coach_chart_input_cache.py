"""Owner-scoped chart inputs, invalidated by writes, never by a scanning worker."""
import importlib
from django.db import migrations

monthly = importlib.import_module('learner_api.migrations.0030_monthly_actual_summary_events')
PREFIX = 'coach_chart_event_'

# The hours-only OTJ reader uses these ledger/attendance dependencies from Monthly Logs.
# Full transition rows also cover programme/free-course flags and status fields
# not needed by the older monthly-summary invalidation contract.
HOUR_TABLES = {
    'learner_progress_entries','learner_monthly_targets','learners','learning_reflection_submissions',
    'learner_activity_sources','learner_activity_reporting_segments','learner_progress_historical_components',
    'subject_activity_attempts','progress_transfer_requests','learner_monthly_signatures',
    'manual_month_finalization_events','source_lms_attendance','live_session_learner_attendance',
    'live_session_occurrences','live_sessions','modules','components','source_activities',
    'source_courses','historical_components',
}
SPECS = [(schema, table, owners, None) for schema, table, owners, _ in monthly.SPECS if table in HOUR_TABLES]
SPECS = [(schema,table,
          (owners+' UNION '+monthly.direct('learner_id') if table in {'manual_month_finalization_events','source_lms_attendance'} else owners),fields)
         for schema,table,owners,fields in SPECS]
SPECS += [
    ('Audit', 'monthly_audit_signoffs', '''SELECT l.id learner_id FROM changed c
        JOIN "Learner".learners l ON l.aptem_id::text=c.row->>'learner_id' ''', None),
    ('enrolment', 'Created_users', '''SELECT l.id learner_id FROM changed c
        JOIN "Learner".learners l ON l.enrolment_id::text=c.row->>'id' ''', None),
    ('Learner', 'learner_training_plan_modules', monthly.direct('learner_id'), None),
    ('Learner', 'reviews', monthly.direct('learner_id'), None),
    ('Coach', 'coach_imported_review_instance', monthly.direct('learner_profile_id'), None),
    ('curriculum', 'programmes', '''SELECT l.id learner_id FROM changed c
        JOIN "Learner".learners l ON l.programme_id=c.row->>'programme_id' ''', None),
    ('Coach', 'coach_migrated_review_template', '''SELECT -1::bigint learner_id FROM changed c
        WHERE coalesce(c.row->>'programme_key','')=''
        UNION SELECT l.id learner_id FROM changed c
        JOIN "Learner".learners l ON c.row->>'programme_key'='id:' || btrim(l.programme_id)
          OR nullif(btrim(l.programme_id),'') IS NULL
        LEFT JOIN curriculum.programmes p ON p.programme_id=l.programme_id
        WHERE c.row->>'programme_key'='id:' || btrim(l.programme_id)
          OR (nullif(btrim(l.programme_id),'') IS NULL
            AND c.row->>'programme_key'='name:' || lower(regexp_replace(btrim(p.name),'\\s+',' ','g')))''', None),
]

STORAGE = '''
CREATE TABLE IF NOT EXISTS "Coach".chart_input_revision (
    learner_id bigint PRIMARY KEY, revision bigint NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS "Coach".chart_input_cache (
    learner_id bigint NOT NULL, kind text NOT NULL, revision bigint NOT NULL,
    version integer NOT NULL, payload jsonb NOT NULL, fingerprint text NOT NULL DEFAULT '',
    computed_at timestamptz NOT NULL, valid_until timestamptz NOT NULL,
    PRIMARY KEY (learner_id,kind)
);
CREATE OR REPLACE FUNCTION "Coach".invalidate_chart_inputs(owner_ids bigint[])
RETURNS void LANGUAGE plpgsql SET search_path TO pg_catalog AS $body$
BEGIN
    INSERT INTO "Coach".chart_input_revision(learner_id,revision)
    SELECT DISTINCT ident,1 FROM unnest(owner_ids) ident WHERE ident IS NOT NULL ORDER BY ident
    ON CONFLICT (learner_id) DO UPDATE SET revision="Coach".chart_input_revision.revision+1;
END $body$;
'''


def definition(index, owner_sql):
    changes = {'INSERT': 'SELECT to_jsonb(r) row FROM new_rows r',
               'DELETE': 'SELECT to_jsonb(r) row FROM old_rows r',
               'UPDATE': '''(SELECT to_jsonb(r) row FROM new_rows r EXCEPT SELECT to_jsonb(r) FROM old_rows r)
                    UNION (SELECT to_jsonb(r) row FROM old_rows r EXCEPT SELECT to_jsonb(r) FROM new_rows r)'''}
    branches=[]
    for op, changes_sql in changes.items():
        branches.append(f"""{'IF' if op=='INSERT' else 'ELSIF'} TG_OP='{op}' THEN
            WITH changed AS ({changes_sql}), owners AS ({owner_sql})
            SELECT array_agg(DISTINCT learner_id ORDER BY learner_id) INTO ids
            FROM owners WHERE learner_id IS NOT NULL;""")
    return f'''CREATE OR REPLACE FUNCTION "Coach".{PREFIX}{index}() RETURNS trigger
        LANGUAGE plpgsql SET search_path TO pg_catalog AS $body$
        DECLARE ids bigint[];
        BEGIN {' '.join(branches)} END IF;
          PERFORM "Coach".invalidate_chart_inputs(ids); RETURN NULL;
        END $body$'''


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute("SET LOCAL statement_timeout='60s'")
        cursor.execute('SELECT to_regclass(%s)', ['"Learner".learners'])
        if cursor.fetchone()[0] is None:
            return
        for schema,table,_,_ in SPECS:
            cursor.execute('SELECT relkind FROM pg_class WHERE oid=to_regclass(%s)', [f'"{schema}"."{table}"'])
            if cursor.fetchone() not in [('r',),('p',)]:
                raise RuntimeError(f'Chart cache requires physical {schema}.{table}.')
        cursor.execute(STORAGE)
        for index,(schema,table,owners,_) in enumerate(SPECS):
            cursor.execute(definition(index,owners))
            for op in ('INSERT','UPDATE','DELETE'):
                references=('OLD TABLE AS old_rows ' if op!='INSERT' else '')+('NEW TABLE AS new_rows' if op!='DELETE' else '')
                cursor.execute(f'''CREATE OR REPLACE TRIGGER {PREFIX}{index}_{op.lower()}
                    AFTER {op} ON "{schema}"."{table}" REFERENCING {references}
                    FOR EACH STATEMENT EXECUTE FUNCTION "Coach".{PREFIX}{index}()''')


class Migration(migrations.Migration):
    dependencies=[('learner_api','0040_monthly_signature_programme_scope')]
    operations=[migrations.RunPython(install, hints={'learner_schema_migration':True})]
