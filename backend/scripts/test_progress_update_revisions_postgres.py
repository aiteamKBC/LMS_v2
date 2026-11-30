"""Automatic revision history on an identity-verified disposable PostgreSQL.

Run: backend/.venv/Scripts/python.exe -B backend/scripts/test_progress_update_revisions_postgres.py
No application startup, configured database connection or external service.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import importlib
import json
from pathlib import Path
import sys
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

import psycopg

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'backend/scripts'))
import test_activity_revision_owner_postgres as cluster
import test_reflection_progress_link_postgres as reflections

owner_migration = importlib.import_module('learner_api.migrations.0037_activity_revision_owner_integrity')
migration = importlib.import_module('learner_api.migrations.0039_progress_update_revisions')

REVISION_DDL = '''CREATE TABLE "Learner".learner_activity_revisions(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    learner_id bigint NOT NULL REFERENCES "Learner".learners(id) ON DELETE CASCADE,
    progress_id bigint REFERENCES "Learner".learner_progress_entries(id) ON DELETE SET NULL,
    report_month varchar(7),source_system text NOT NULL,source_ref text NOT NULL,change_kind text NOT NULL,
    before_snapshot jsonb NOT NULL DEFAULT '{}',after_snapshot jsonb NOT NULL DEFAULT '{}',
    actor text NOT NULL DEFAULT '',changed_at timestamptz NOT NULL DEFAULT now(),
    imported_at timestamptz NOT NULL DEFAULT now(),UNIQUE(source_system,source_ref,change_kind));'''


def run_tests(config, directory):
    class ProgressRevisionTests(unittest.TestCase):
        @classmethod
        def setUpClass(cls):
            cls.db = psycopg.connect(**config, connect_timeout=5)
            cls.addClassCleanup(cls.db.close)
            actual = cls.db.execute('''SELECT host(inet_server_addr()),inet_server_port(),
                current_database(),current_setting('data_directory'),current_setting('neon.branch_id',true)''').fetchone()
            if (actual[:3] != (config['host'], config['port'], config['dbname'])
                    or Path(actual[3]).resolve() != directory or actual[4] is not None
                    or not directory.is_relative_to(ROOT / '.qa-tmp')):
                raise RuntimeError('Only the disposable local test cluster is allowed.')
            cls.db.rollback()
            cls.editor = SimpleNamespace(connection=SimpleNamespace(vendor='postgresql', cursor=cls.db.cursor))

        def setUp(self):
            self.addCleanup(self.db.rollback)
            self.db.execute(reflections.DDL)
            self.db.execute(f'ALTER TABLE {migration.PROGRESS} ALTER COLUMN ssot_updated_at SET NOT NULL')
            self.db.execute(REVISION_DDL)
            owner_migration.install(None, self.editor)
            reflections.migration.install(None, self.editor)
            migration.install(None, self.editor)
            self.db.execute('''INSERT INTO "Learner".learner_progress_entries
                (id,learner_id,entry_order,kind,component_ref,actual_seconds,accepted,reporting_month)
                VALUES(100,10,1,'component','COMP-A',600,true,'2026-10'),
                      (101,10,2,'component','COMP-B',300,true,'2026-10'),
                      (200,20,1,'component','COMP-C',900,true,'2026-10')''')

        def revisions(self):
            return [row[0] for row in self.db.execute(
                f'SELECT to_jsonb(r) FROM {migration.REVISIONS} r ORDER BY id').fetchall()]

        def update(self, sql="actual_seconds=1200", ids=(100,)):
            self.db.execute(f'UPDATE {migration.PROGRESS} SET {sql} WHERE id=ANY(%s)', [list(ids)])

        def test_changed_hours_capture_complete_before_and_after_owned_snapshots(self):
            self.update()
            row, = self.revisions()
            self.assertEqual((row['learner_id'],row['progress_id'],row['report_month']), (10,100,'2026-10'))
            self.assertEqual(row['before_snapshot']['actual_seconds'],600)
            self.assertEqual(row['after_snapshot']['actual_seconds'],1200)
            self.assertEqual(row['before_snapshot']['component_ref'],'COMP-A')
            self.assertEqual(row['source_system'],'progress_update')
            self.assertEqual(row['change_kind'],'progress_entry_updated')

        def test_noop_and_timestamp_only_updates_create_no_revision(self):
            self.update('actual_seconds=actual_seconds')
            self.update("ssot_updated_at=ssot_updated_at+interval '1 second'")
            self.assertEqual(self.revisions(),[])

        def test_real_update_retains_technical_timestamp_in_both_snapshots(self):
            self.update("actual_seconds=1200,ssot_updated_at=ssot_updated_at+interval '1 second'")
            row, = self.revisions()
            self.assertNotEqual(row['before_snapshot']['ssot_updated_at'],row['after_snapshot']['ssot_updated_at'])

        def test_acceptance_title_source_and_link_changes_are_recorded(self):
            for change in ("accepted=false", "component_title='Corrected title'", "component_ref='COMP-D'",
                           "actual_basis='staff:module-progress'", "source_payload='{\"evidence\":\"verified\"}'::jsonb"):
                self.update(change)
            self.assertEqual(len(self.revisions()),5)

        def test_business_date_and_archival_changes_are_recorded(self):
            self.update("submitted_at='2026-10-31T23:30:00+00:00'")
            self.update("reporting_month='2026-11',reporting_started_at='2026-11-01T09:00:00+00:00'")
            self.update('deleted_at=now()')
            rows = self.revisions()
            self.assertEqual(len(rows),3)
            self.assertEqual(rows[1]['before_snapshot']['reporting_month'],'2026-10')
            self.assertEqual(rows[1]['report_month'],'2026-11')
            self.assertIsNotNone(rows[2]['after_snapshot']['deleted_at'])

        def test_null_empty_and_zero_remain_distinct(self):
            self.update('actual_seconds=NULL,component_ref=NULL')
            self.update("actual_seconds=0,component_ref=''")
            first, second = self.revisions()
            self.assertIsNone(first['after_snapshot']['actual_seconds'])
            self.assertIsNone(second['before_snapshot']['component_ref'])
            self.assertEqual(second['after_snapshot']['actual_seconds'],0)
            self.assertEqual(second['after_snapshot']['component_ref'],'')

        def test_equal_json_with_different_key_order_is_not_another_change(self):
            self.update("source_payload='{\"a\":1,\"b\":2}'::jsonb")
            self.update("source_payload='{\"b\":2,\"a\":1}'::jsonb")
            self.assertEqual(len(self.revisions()),1)

        def test_updates_are_independent_per_learner_and_bulk_row(self):
            self.update('actual_seconds=actual_seconds+60', (100,101,200))
            rows = self.revisions()
            self.assertEqual(sorted((r['learner_id'],r['progress_id']) for r in rows),[(10,100),(10,101),(20,200)])
            self.assertEqual(len({r['source_ref'] for r in rows}),3)

        def test_repeated_changes_in_one_transaction_keep_intermediate_history(self):
            self.update();self.update('actual_seconds=600')
            first, second = self.revisions()
            self.assertEqual(first['after_snapshot'],second['before_snapshot'])
            self.assertNotEqual(first['source_ref'],second['source_ref'])

        def test_transaction_rollback_removes_update_and_revision_together(self):
            with self.db.transaction(force_rollback=True):
                self.update();self.assertEqual(len(self.revisions()),1)
            self.assertEqual(self.revisions(),[])
            self.assertEqual(self.db.execute(f'SELECT actual_seconds FROM {migration.PROGRESS} WHERE id=100').fetchone()[0],600)

        def test_failed_audit_write_aborts_all_rows_in_the_update(self):
            self.db.execute(f"ALTER TABLE {migration.REVISIONS} ADD CHECK(progress_id<>200)")
            with self.assertRaises(psycopg.errors.CheckViolation):
                with self.db.transaction():self.update('actual_seconds=1200',(100,200))
            self.assertEqual(self.revisions(),[])
            self.assertEqual(self.db.execute(f'SELECT actual_seconds FROM {migration.PROGRESS} WHERE id IN(100,200) ORDER BY id').fetchall(),[(600,),(900,)])

        def test_database_actor_is_explicit_when_no_human_context_is_supplied(self):
            self.update()
            self.assertEqual(self.revisions()[0]['actor'],f"database:{config['user']}")

        def test_transaction_local_actor_is_recorded_and_does_not_leak_from_savepoint(self):
            with self.db.transaction(force_rollback=True):
                self.db.execute("SELECT set_config('lms.activity_revision_actor','staff:synthetic-42',true)")
                self.update();self.assertEqual(self.revisions()[0]['actor'],'staff:synthetic-42')
            self.update();self.assertEqual(self.revisions()[0]['actor'],f"database:{config['user']}")

        def test_event_timestamps_represent_the_same_instant(self):
            before = datetime.now(timezone.utc)
            self.update()
            row, = self.revisions()
            self.assertEqual(row['changed_at'],row['imported_at'])
            self.assertGreaterEqual(datetime.fromisoformat(row['changed_at']),before)

        def test_unallocated_month_remains_null_in_revision_and_empty_in_snapshot(self):
            self.update("reporting_month=''")
            row, = self.revisions()
            self.assertIsNone(row['report_month'])
            self.assertEqual(row['after_snapshot']['reporting_month'],'')

        def test_select_insert_and_delete_do_not_create_update_events(self):
            self.db.execute(f'SELECT * FROM {migration.PROGRESS}').fetchall()
            self.db.execute(f'DELETE FROM {migration.PROGRESS} WHERE id=101')
            self.assertEqual(self.revisions(),[])

        def test_deleting_progress_retains_recorded_history_and_owner(self):
            self.update();before = self.revisions()[0]
            self.db.execute(f'DELETE FROM {migration.PROGRESS} WHERE id=100')
            self.assertEqual(self.revisions()[0],{**before,'progress_id':None})

        def test_revision_cannot_be_reassigned_to_another_learner(self):
            self.update()
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                with self.db.transaction():
                    self.db.execute(f'UPDATE {migration.REVISIONS} SET learner_id=20')

        def test_primary_key_change_is_captured_using_the_new_valid_link(self):
            self.update('id=999')
            row, = self.revisions()
            self.assertEqual((row['before_snapshot']['id'],row['after_snapshot']['id'],row['progress_id']),(100,999,999))

        def test_detailed_manual_revisions_are_preserved_as_distinct_events(self):
            self.db.execute(f'''INSERT INTO {migration.REVISIONS}
                (learner_id,progress_id,source_system,source_ref,change_kind,before_snapshot,after_snapshot)
                VALUES(10,100,'curriculum','synthetic-ksb-event','ksb_mapping_sync','{{"ksbs":["K1"]}}','{{"ksbs":["K2"]}}')''')
            previous = self.revisions()[0]
            self.update()
            self.assertEqual(self.revisions()[0],previous)
            self.assertEqual(len(self.revisions()),2)

        def test_install_is_idempotent_and_does_not_backfill_history(self):
            migration.install(None,self.editor)
            self.assertEqual(self.revisions(),[])
            self.update();self.assertEqual(len(self.revisions()),1)

        def test_reverse_preserves_history_and_ownership_checks(self):
            self.update();previous = self.revisions()
            migration.uninstall(None,self.editor)
            self.update('actual_seconds=1500')
            self.assertEqual(self.revisions(),previous)
            self.assertTrue(self.db.execute('SELECT convalidated FROM pg_constraint WHERE conname=%s',[migration.OWNER_FK]).fetchone()[0])
            migration.install(None,self.editor)
            self.update('actual_seconds=1600');self.assertEqual(len(self.revisions()),2)

        def test_disabled_trigger_requires_review_instead_of_silent_success(self):
            self.db.execute(f'ALTER TABLE {migration.PROGRESS} DISABLE TRIGGER {migration.TRIGGER}')
            with self.assertRaises(RuntimeError):migration.install(None,self.editor)

        def test_conflicting_function_is_not_overwritten_or_removed(self):
            self.db.execute(f"CREATE OR REPLACE FUNCTION {migration.FUNCTION} RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RETURN NEW; END'")
            with self.assertRaises(RuntimeError):migration.install(None,self.editor)
            with self.assertRaises(RuntimeError):migration.uninstall(None,self.editor)

        def test_missing_validated_owner_constraint_prevents_install(self):
            migration.uninstall(None,self.editor)
            self.db.execute(f'ALTER TABLE {migration.REVISIONS} DROP CONSTRAINT {migration.OWNER_FK}')
            with self.assertRaises(RuntimeError):migration.install(None,self.editor)

        def test_concurrent_updates_capture_the_serialized_previous_value(self):
            self.db.commit()
            try:
                barrier = Barrier(2)
                def increment(_):
                    with psycopg.connect(**config,connect_timeout=5) as db:
                        db.execute("SET LOCAL statement_timeout='5s'")
                        barrier.wait(timeout=5)
                        db.execute(f'UPDATE {migration.PROGRESS} SET actual_seconds=actual_seconds+60 WHERE id=100')
                with ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(increment,range(2)))
                self.assertEqual(sorted((r['before_snapshot']['actual_seconds'],r['after_snapshot']['actual_seconds']) for r in self.revisions()),[(600,660),(660,720)])
            finally:
                self.db.rollback()
                self.db.execute('DROP SCHEMA "Learner" CASCADE; DROP SCHEMA curriculum CASCADE')
                self.db.commit()

    result = unittest.TextTestRunner(stream=sys.stdout,verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(ProgressRevisionTests))
    if not result.wasSuccessful():
        return 1
    # Run every existing reflection-link regression with the audit installed.
    # This exercises updates fired inside the accepted-submission trigger too.
    original_install = reflections.migration.install
    def install_with_audit(apps, editor):
        original_install(apps,editor)
        with editor.connection.cursor() as cursor:
            cursor.execute('SELECT to_regclass(%s)',[migration.REVISIONS])
            if cursor.fetchone()[0] is None:cursor.execute(REVISION_DDL)
            cursor.execute(f'ALTER TABLE {migration.PROGRESS} ALTER COLUMN ssot_updated_at SET NOT NULL')
        owner_migration.install(None,editor)
        migration.install(None,editor)
    with patch.object(reflections.migration,'install',install_with_audit):
        return reflections.run_tests(config,directory)


if __name__ == '__main__':
    cluster.run_tests = run_tests
    raise SystemExit(cluster.main())
