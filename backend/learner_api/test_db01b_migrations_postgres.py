"""Real targeted executor, protected synthetic data, and restore rehearsals.

Run only through scripts/rehearse_db01b_postgres.py. The baseline combines
existing synthetic credit/chart fixtures with a restored Dev migration-history
snapshot. It is representative of the target prerequisites, not a full Dev clone.
"""
import ast
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from django.db import connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader


HISTORY = None
CLUSTER = None
ARTIFACTS = None
BINARIES = None
TARGET = ('learner_api', '0047_chart_index_recovery_boundary')
CREDIT = ('learner_api', '0044_free_course_credits')
REPORTING = ('learner_api', '0045_free_course_credit_reporting')
LOOKUP = ('learner_api', '0046_component_chart_owner_lookup')
SCHEMAS = ('Coach', 'Learner', 'Audit', 'curriculum', 'enrolment')
ROOT = Path(__file__).resolve().parents[2]


def fixture_literal(path, prefix):
    """Reuse an existing synthetic SQL literal, without invoking its migrations."""
    tree = ast.parse((ROOT / path).read_text(encoding='utf-8'))
    matches = [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)
               and isinstance(node.value, str) and node.value.startswith(prefix)]
    if len(matches) != 1:
        raise AssertionError('Synthetic fixture changed; review the baseline explicitly.')
    return matches[0]


def query(sql, params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall() if cursor.description else None


def snapshots(cursor):
    cursor.execute('''SELECT n.nspname,c.relname FROM pg_class c
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname=ANY(%s) AND c.relkind='r' ORDER BY 1,2''', [list(SCHEMAS)])
    tables = cursor.fetchall()
    data = {}
    for schema, table in tables:
        cursor.execute(f'SELECT to_jsonb(t) FROM "{schema}"."{table}" t ORDER BY to_jsonb(t)::text')
        rows = [json.loads(r[0]) if isinstance(r[0], str) else r[0] for r in cursor.fetchall()]
        data[f'{schema}.{table}'] = (len(rows), hashlib.sha256(
            json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest())
    cursor.execute('''SELECT table_schema,table_name,column_name,data_type,is_nullable,column_default
        FROM information_schema.columns WHERE table_schema=ANY(%s)
        ORDER BY 1,2,ordinal_position''', [list(SCHEMAS)])
    return data, cursor.fetchall()


def schema_objects(cursor):
    objects = {}
    for kind, sql in (
        ('index', 'SELECT schemaname,indexname,indexdef FROM pg_indexes WHERE schemaname=ANY(%s)'),
        ('function', '''SELECT n.nspname,p.proname||'('||pg_get_function_identity_arguments(p.oid)||')',
            pg_get_functiondef(p.oid) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname=ANY(%s) AND p.prokind='f' '''),
        ('trigger', '''SELECT n.nspname,c.relname||'.'||t.tgname,pg_get_triggerdef(t.oid)
            FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname=ANY(%s) AND NOT t.tgisinternal'''),
        ('constraint', '''SELECT n.nspname,c.relname||'.'||k.conname,pg_get_constraintdef(k.oid)
            FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname=ANY(%s)'''),
    ):
        cursor.execute(sql, [list(SCHEMAS)])
        objects.update({f'{kind}:{schema}.{name}': definition for schema, name, definition in cursor.fetchall()})
    return objects


class TargetedMigrationRehearsalTests(unittest.TestCase):
    def setUp(self):
        if HISTORY is None or CLUSTER is None:
            raise RuntimeError('Use the attested disposable runner.')
        identity = query("SELECT host(inet_server_addr()),current_setting('data_directory'),"
                         "current_setting('neon.branch_id',true)")[0]
        self.assertEqual(identity[0], '127.0.0.1')
        self.assertEqual(Path(identity[1]).resolve(), CLUSTER)
        self.assertFalse(identity[2])
        for schema in SCHEMAS:
            query(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        query('DROP TABLE IF EXISTS public.django_migrations')
        base = 'backend/learner_api/test_free_course_credits_postgresql.py'
        query(fixture_literal(base, 'CREATE SCHEMA "Learner";'))
        query(fixture_literal(base, 'INSERT INTO "Learner".learners VALUES'))
        query('''INSERT INTO "Learner".subject_activity_attempts
            (id,learner_id,free_component_ref,answers,completed)
            VALUES ('00000000-0000-0000-0000-000000000111',419,'A1','{"synthetic":"retained"}',true)''')
        query('CREATE TABLE "Audit".mre (id bigint PRIMARY KEY, evidence jsonb)')
        query('INSERT INTO "Audit".mre VALUES (1,\'{"synthetic":"retained audit"}\')')
        query('CREATE SCHEMA "Coach"; CREATE SCHEMA enrolment')
        chart = importlib.import_module('learner_api.migrations.0041_coach_chart_input_cache')
        chart_columns = fixture_literal('backend/coach_api/test_chart_cache_postgres.py', 'id bigint,learner_id bigint,')
        for schema, table, *_ in chart.SPECS:
            if query('SELECT to_regclass(%s)', [f'"{schema}"."{table}"'])[0][0] is None:
                query(f'CREATE TABLE "{schema}"."{table}" ({chart_columns})')
        query('''ALTER TABLE "Learner".learner_progress_entries
            ADD COLUMN component_ref text, ADD COLUMN curriculum_component_ref text;
            ALTER TABLE "Learner".learners ADD COLUMN programme_id text;
            INSERT INTO curriculum.live_session_learner_attendance
                (id,learner_profile_id,module_catalogue_id,value) VALUES(1,419,'M1','verified synthetic attendance');
            INSERT INTO "Learner".learner_training_plan_modules(id,learner_id,value)
                VALUES(1,419,'retained synthetic plan');
            CREATE INDEX chart_owner_curriculum_component_ref_idx
                ON "Learner".learner_progress_entries(curriculum_component_ref)
                INCLUDE(learner_id) WHERE curriculum_component_ref IS NOT NULL;
            COMMENT ON INDEX "Learner".chart_owner_curriculum_component_ref_idx
                IS 'synthetic pre-existing index: preserve ownership';''')
        # Install the already-applied chart baseline in the restored fixture.
        with connection.schema_editor() as editor:
            chart.install(None, editor)
        # A representative pre-existing reporting trigger must survive unchanged.
        from learner_api.monthly_actual_event_contract import INVALIDATOR_SQL, event_definition, direct
        query(INVALIDATOR_SQL)
        query(event_definition(0, direct('learner_id'), ['id', 'learner_id', 'actual_seconds', 'accepted']))
        query('''CREATE TRIGGER monthly_actual_event_0_update AFTER UPDATE
            ON "Learner".learner_progress_entries REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
            FOR EACH STATEMENT EXECUTE FUNCTION "Learner".monthly_actual_event_0()''')
        # Restore actual recorded history metadata, not a fabricated applied list.
        query('''CREATE TABLE public.django_migrations (id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            app varchar(255) NOT NULL,name varchar(255) NOT NULL,applied timestamptz NOT NULL)''')
        with connection.cursor() as cursor:
            cursor.executemany('INSERT INTO django_migrations(app,name,applied) VALUES(%s,%s,%s)', HISTORY)
        loader = MigrationLoader(connection)
        loader.check_consistent_history(connection)
        self.before = self.snapshot()
        with connection.cursor() as cursor:
            self.schema_before = schema_objects(cursor)
        self.reporting_before = self.reporting_objects()
        self.index_before = self.existing_index()
        self.calculations_before = self.calculations()

    def snapshot(self):
        with connection.cursor() as cursor:
            return snapshots(cursor)

    def reporting_objects(self):
        return query('''SELECT tgname,pg_get_triggerdef(oid),pg_get_functiondef(tgfoid)
            FROM pg_trigger WHERE NOT tgisinternal AND tgname LIKE 'monthly_actual_event_%' ORDER BY tgname''')

    def existing_index(self):
        return query('''SELECT c.oid,pg_get_indexdef(c.oid),obj_description(c.oid,'pg_class')
            FROM pg_class c WHERE c.oid=to_regclass('"Learner".chart_owner_curriculum_component_ref_idx')''')

    def calculations(self):
        return query('''SELECT learner_id,reporting_month,
            sum(actual_seconds) FILTER(WHERE accepted),
            sum(actual_seconds) FILTER(WHERE accepted AND free_course_ref IS NULL AND free_component_ref IS NULL)
            FROM "Learner".learner_progress_entries GROUP BY 1,2 ORDER BY 1,2'''), query('''
            SELECT learner_id,report_month,month_status,target_hours,actual_seconds_total,actual_summary
            FROM "Learner".learner_monthly_targets ORDER BY learner_id,report_month''')

    def apply(self):
        executor = MigrationExecutor(connection)
        self.assertEqual([(m.app_label, m.name) for m, back in executor.migration_plan([TARGET]) if not back],
                         [k for k in (CREDIT, REPORTING, LOOKUP, TARGET) if k not in executor.loader.applied_migrations])
        # The owner runbook uses one outer transaction so the safety boundary
        # cannot be left unapplied after a newly committed 0046.
        with transaction.atomic(using='default'):
            executor.migrate([TARGET])

    def assert_protected(self):
        data, columns = self.snapshot()
        for table, fingerprint in self.before[0].items():
            self.assertEqual(data[table], fingerprint, table)
        protected_relations = {(r[0], r[1]) for r in self.before[1]}
        protected_columns = [r for r in columns if (r[0], r[1]) in protected_relations]
        self.assertEqual(protected_columns, self.before[1])
        self.assertEqual(self.reporting_objects(), self.reporting_before)
        self.assertEqual(self.existing_index(), self.index_before)
        self.assertEqual(self.calculations(), self.calculations_before)
        fix = importlib.import_module('learner_api.migrations.0046_component_chart_owner_lookup')
        changed_function = f'function:Coach.{fix.chart.PREFIX}{fix.COMPONENT_EVENT}()'
        with connection.cursor() as cursor:
            current = schema_objects(cursor)
        for name, definition in self.schema_before.items():
            if name != changed_function:
                self.assertEqual(current[name], definition, name)

    def test_targeted_apply_preserves_rows_calculations_and_existing_schema(self):
        self.apply()
        self.assert_protected()
        after = self.snapshot()
        self.assertEqual(set(after[0]) - set(self.before[0]), {
            'curriculum.free_course_credit_policy_versions', 'Learner.free_course_credits',
            'Learner.free_course_credit_sources', 'Learner.free_course_credit_revisions'})
        for table in set(after[0]) - set(self.before[0]):
            self.assertEqual(after[0][table][0], 0)
        self.assertEqual(query("SELECT data_type,is_nullable FROM information_schema.columns "
                               "WHERE table_schema='Learner' AND table_name='free_course_credits' "
                               "AND column_name='reporting_allocations'"), [('jsonb', 'YES')])
        self.assertEqual(set(MigrationLoader(connection).applied_migrations) - {(a,n) for a,n,_ in HISTORY},
                         {CREDIT, REPORTING, LOOKUP, TARGET})
        (ARTIFACTS / 'before-after.json').write_text(json.dumps({
            'protected_table_fingerprints_before': self.before[0], 'after': after[0],
            'protected_columns_unchanged': True, 'calculations_unchanged': True,
            'reporting_triggers_unchanged': True, 'preexisting_index_oid_definition_comment_unchanged': True}, indent=2))
        self.apply()  # A repeat plans/applies nothing.
        self.assert_protected()

    def test_reverse_stops_before_historical_index_deletion(self):
        self.apply()
        after = self.snapshot()
        with self.assertRaises(IrreversibleError):
            MigrationExecutor(connection).migrate([REPORTING])
        self.assertEqual(self.snapshot(), after)
        self.assert_protected()
        self.assertIn(TARGET, MigrationLoader(connection).applied_migrations)

    def test_wrong_existing_index_is_rejected_without_removal(self):
        query('DROP INDEX "Learner".chart_owner_curriculum_component_ref_idx')
        query('''CREATE INDEX chart_owner_curriculum_component_ref_idx
            ON "Learner".learner_progress_entries(component_ref)''')
        wrong = self.existing_index()
        with self.assertRaisesRegex(RuntimeError, 'Unexpected or missing chart index'):
            self.apply()
        self.assertEqual(self.existing_index(), wrong)
        applied = MigrationLoader(connection).applied_migrations
        self.assertFalse({CREDIT, REPORTING, LOOKUP, TARGET}.intersection(applied))
        self.assertEqual(self.calculations(), self.calculations_before)

    def test_interrupted_reporting_migration_rolls_back_and_retries_forward(self):
        executor = MigrationExecutor(connection)
        operation = executor.loader.disk_migrations[REPORTING].operations[0]
        install = operation.code
        def fail_after_ddl(apps, editor):
            install(apps, editor)
            raise RuntimeError('Synthetic interruption after reporting DDL')
        with patch.object(operation, 'code', fail_after_ddl):
            with self.assertRaisesRegex(RuntimeError, 'Synthetic interruption'):
                executor.migrate([TARGET])
        history = MigrationLoader(connection).applied_migrations
        self.assertIn(CREDIT, history)
        self.assertNotIn(REPORTING, history)
        self.assertEqual(query("SELECT column_name FROM information_schema.columns WHERE table_schema='Learner' "
                               "AND table_name='free_course_credits' AND column_name='reporting_allocations'"), [])
        self.assert_protected()
        self.apply()
        self.assert_protected()

    def test_prechange_backup_restores_to_separate_disposable_database(self):
        config = connection.settings_dict
        dump = ARTIFACTS / 'synthetic_prechange.dump'
        flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        common = ['-h', '127.0.0.1', '-p', str(config['PORT']), '-U', 'postgres']
        subprocess.run([BINARIES['pg_dump'], *common, '-Fc', '--no-owner', '--no-privileges',
                        '-f', str(dump), config['NAME']], check=True, capture_output=True,
                       creationflags=flags, timeout=60)
        self.apply()
        restore_name = 'db01b_restore_' + uuid4().hex[:12]
        with psycopg.connect(host='127.0.0.1', port=config['PORT'], user='postgres',
                             dbname='postgres', autocommit=True) as admin:
            admin.execute(f'CREATE DATABASE {restore_name}')
        subprocess.run([BINARIES['pg_restore'], *common, '--exit-on-error', '--no-owner',
                        '--no-privileges', '-d', restore_name, str(dump)], check=True,
                       capture_output=True, creationflags=flags, timeout=60)
        with psycopg.connect(host='127.0.0.1', port=config['PORT'], user='postgres', dbname=restore_name) as restored:
            with restored.cursor() as cursor:
                cursor.execute("SET TIME ZONE 'UTC'")
                self.assertEqual(snapshots(cursor), self.before)
                self.assertEqual(schema_objects(cursor), self.schema_before)
                cursor.execute('SELECT app,name,applied::text FROM django_migrations ORDER BY app,name')
                self.assertEqual([(a,n) for a,n,_ in cursor.fetchall()], [(a,n) for a,n,_ in HISTORY])
                cursor.execute("SELECT to_regclass('\"Learner\".free_course_credits')")
                self.assertIsNone(cursor.fetchone()[0])

    def test_coach_and_audit_state_fixes_preserve_physical_owner_columns(self):
        loader = MigrationLoader(None)
        coach_key = ('coach_api', '0046_owner_coach_model_state')
        migration = loader.disk_migrations[coach_key]
        state = loader.project_state(migration.dependencies)
        for model in ('coachabsencereport', 'coachattendancesourceadjustment', 'coachcalendarcolorpreference',
                      'coachmanualattendance', 'importedmeetingownership', 'importedreviewinstance', 'reviewbookingreschedule'):
            self.assertEqual(state.models[('coach_api', model)].fields['coach'].db_column, 'coach_id')
        query('''ALTER TABLE "Coach".coach_imported_review_instance
            ADD COLUMN coach_id varchar(255), ADD COLUMN event_key varchar(255);
            INSERT INTO "Coach".coach_imported_review_instance(id,coach_id,event_key)
                VALUES(1,'synthetic-coach','synthetic-event');''')
        with connection.schema_editor() as editor:
            after = migration.apply(state, editor)
        for model in ('coachabsencereport', 'coachattendancesourceadjustment', 'coachcalendarcolorpreference',
                      'coachmanualattendance', 'importedmeetingownership', 'importedreviewinstance', 'reviewbookingreschedule'):
            self.assertNotIn('coach', after.models[('coach_api', model)].fields)
            self.assertEqual(after.models[('coach_api', model)].fields['owner_coach'].db_column, 'coach_id')
        self.assertEqual(query('SELECT coach_id,event_key FROM "Coach".coach_imported_review_instance'),
                         [('synthetic-coach', 'synthetic-event')])
        audit = loader.disk_migrations[('audit_api', '0002_retire_obsolete_mre_model_state')]
        with connection.schema_editor(collect_sql=True) as editor:
            audit.apply(loader.project_state(audit.dependencies), editor)
            self.assertEqual(editor.collected_sql, [])
        self.assertEqual(query('SELECT count(*) FROM "Audit".mre'), [(1,)])
