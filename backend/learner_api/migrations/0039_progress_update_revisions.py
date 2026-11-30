"""Record real Progress row updates in the existing revision history.

Runs only on the affected row's UPDATE, in that same transaction. No backfill,
startup work or recurring reads. Detailed KSB/source revisions remain separate
events: updating a child table is not a Progress row update.
"""
from django.db import migrations


PROGRESS = '"Learner".learner_progress_entries'
REVISIONS = '"Learner".learner_activity_revisions'
FUNCTION = '"Learner".record_progress_update_revision()'
TRIGGER = 'progress_update_revision'
OWNER_FK = 'learner_activity_revisions_progress_owner_fk'
OWNER_DEFINITION = (
    f'FOREIGN KEY (progress_id, learner_id) REFERENCES {PROGRESS} '
    '(id, learner_id) ON UPDATE RESTRICT ON DELETE SET NULL (progress_id)'
)
TRIGGER_SQL = f'''CREATE TRIGGER {TRIGGER} AFTER UPDATE ON {PROGRESS}
    FOR EACH ROW EXECUTE FUNCTION {FUNCTION}'''
BODY = r"""
DECLARE
    previous_row jsonb := to_jsonb(OLD);
    current_row jsonb := to_jsonb(NEW);
    occurred_at timestamptz;
    revision_actor text;
BEGIN
    -- Keep complete snapshots when data changes. Ignore only a bookkeeping
    -- timestamp touch; completion/reporting/archival dates are real data.
    IF (previous_row - 'ssot_updated_at') = (current_row - 'ssot_updated_at') THEN
        RETURN NEW;
    END IF;
    occurred_at := clock_timestamp();
    -- A trusted writer may supply transaction-local actor context. A shared
    -- connection's database role is not evidence of a human user's identity.
    revision_actor := coalesce(
        nullif(btrim(current_setting('lms.activity_revision_actor', true)), ''),
        'database:' || session_user::text);
    INSERT INTO "Learner".learner_activity_revisions
        (learner_id,progress_id,report_month,source_system,source_ref,change_kind,
         before_snapshot,after_snapshot,actor,changed_at,imported_at)
    VALUES (NEW.learner_id,NEW.id,nullif(NEW.reporting_month,''),
        'progress_update','progress:' || NEW.id::text || ':update:' || gen_random_uuid()::text,
        'progress_entry_updated',previous_row,current_row,revision_actor,occurred_at,occurred_at);
    RETURN NEW;
END
"""


def normalise(value):
    return ' '.join(value.replace('"', '').replace('(', ' ( ').replace(')', ' ) ')
                    .replace(',', ' , ').split())


def existing_function(cursor):
    cursor.execute('''SELECT p.prosrc,p.prosecdef,l.lanname,p.proconfig
        FROM pg_proc p JOIN pg_language l ON l.oid=p.prolang
        WHERE p.oid=to_regprocedure(%s)''', [FUNCTION])
    row = cursor.fetchone()
    if row and (row[0].strip() != BODY.strip() or row[1:3] != (False, 'plpgsql')
                or row[3] != ['search_path=pg_catalog']):
        raise RuntimeError('Progress revision function differs; preserve it for review.')
    return row


def existing_trigger(cursor):
    cursor.execute('''SELECT pg_get_triggerdef(oid),tgenabled FROM pg_trigger
        WHERE tgrelid=to_regclass(%s) AND tgname=%s''', [PROGRESS, TRIGGER])
    row = cursor.fetchone()
    if row and (normalise(row[0]) != normalise(TRIGGER_SQL) or row[1] != 'O'):
        raise RuntimeError('Progress revision trigger differs or is disabled; preserve it for review.')
    return row


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute("SET LOCAL statement_timeout='60s'")
        cursor.execute('SELECT to_regclass(%s),to_regclass(%s)', [PROGRESS, REVISIONS])
        present = cursor.fetchone()
        if not any(present):
            return
        if not all(present):
            raise RuntimeError('Progress and its revision history must both exist.')
        for relation, expected in (
            (PROGRESS, {'id': ('bigint', True), 'learner_id': ('bigint', True),
                        'ssot_updated_at': ('timestamp with time zone', True)}),
            (REVISIONS, {'learner_id': ('bigint', True), 'progress_id': ('bigint', False),
                         'before_snapshot': ('jsonb', True), 'after_snapshot': ('jsonb', True)}),
        ):
            cursor.execute('''SELECT attname,format_type(atttypid,atttypmod),attnotnull
                FROM pg_attribute WHERE attrelid=to_regclass(%s) AND attname=ANY(%s)
                  AND attnum>0 AND NOT attisdropped''', [relation, list(expected)])
            if {name: (kind, required) for name, kind, required in cursor.fetchall()} != expected:
                raise RuntimeError('Unexpected Progress/revision identity or snapshot columns.')
        cursor.execute('''SELECT pg_get_constraintdef(oid),convalidated FROM pg_constraint
            WHERE conrelid=to_regclass(%s) AND conname=%s''', [REVISIONS, OWNER_FK])
        owner = cursor.fetchone()
        if not owner or not owner[1] or normalise(owner[0]) != normalise(OWNER_DEFINITION):
            raise RuntimeError('Validated revision ownership migration 0037 is required first.')
        function = existing_function(cursor)
        trigger = existing_trigger(cursor)
        if not function:
            cursor.execute(f'''CREATE FUNCTION {FUNCTION} RETURNS trigger
                LANGUAGE plpgsql SET search_path=pg_catalog AS $revision$
{BODY}
$revision$''')
        if not trigger:
            cursor.execute(TRIGGER_SQL)


def uninstall(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        function = existing_function(cursor)
        trigger = existing_trigger(cursor)
        if trigger:
            cursor.execute(f'DROP TRIGGER {TRIGGER} ON {PROGRESS}')
        if function:
            cursor.execute(f'DROP FUNCTION {FUNCTION}')
        # Existing revisions and all ownership constraints are retained.


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0038_reflection_progress_link')]
    operations = [migrations.RunPython(install, uninstall, hints={'learner_schema_migration': True})]
