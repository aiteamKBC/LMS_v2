"""Current-owner migration and maintenance readers on disposable PostgreSQL only."""
import importlib
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row

from . import test_legacy_actual_links_postgres as existing


profile = importlib.import_module('learner_api.migrations.0035_source_lms_actual_hours_profile')
migration = importlib.import_module('learner_api.migrations.0036_legacy_hours_current_learner_identity')


@unittest.skipUnless(os.environ.get('RUN_LEGACY_ACTUAL_LINK_TESTS') == '1',
                     'requires a verified disposable local PostgreSQL cluster')
class LegacyCurrentIdentityPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        existing.LegacyActualLinksPostgresTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        existing.LegacyActualLinksPostgresTests.tearDownClass.__func__(cls)

    def setUp(self):
        existing.LegacyActualLinksPostgresTests.setUp(self)
        existing.migration.install(None, self.editor)
        profile.install(None, self.editor)
        self.db.execute('''ALTER TABLE "Learner".source_lms_actual_hours
            ADD COLUMN activity_date date, ADD COLUMN start_time time, ADD COLUMN reporting_method text''')
        self.db.execute('''UPDATE "Learner".source_lms_actual_hours SET learner_profile_id=
            CASE learner_id WHEN 901 THEN 1 WHEN 902 THEN 2 END''')
        existing.LegacyActualLinksPostgresTests.link(self)
        self.db.execute('''ALTER TABLE "Learner".learner_activity_sources
            ADD COLUMN canonical_progress_id bigint, ADD COLUMN deleted_at timestamptz''')
        self.db.execute('''UPDATE "Learner".learner_activity_sources SET canonical_progress_id=101 WHERE id=11''')
        self.db.execute('''CREATE TABLE "Learner".learner_progress_entries
            (id bigint PRIMARY KEY, learner_id bigint, actual_seconds bigint, deleted_at timestamptz)''')
        self.db.execute('''INSERT INTO "Learner".learner_progress_entries VALUES(101,1,7200,NULL)''')
        self.db.execute('''CREATE TABLE "Learner".learner_monthly_targets
            (id bigint PRIMARY KEY,learner_id bigint,actual_seconds bigint)''')
        self.db.execute('''INSERT INTO "Learner".learner_monthly_targets VALUES(1,1,7200)''')

    def tearDown(self):
        self.db.rollback()

    def install(self):
        migration.install(None, self.editor)

    def error(self, operation, error_type=psycopg.errors.ForeignKeyViolation):
        with self.assertRaises(error_type):
            with self.db.transaction():
                operation()

    def link(self, source_id=11, old=901, kind='reading', ref='ref-a'):
        self.db.execute('''UPDATE "Learner".learner_activity_sources SET
            legacy_actual_learner_id=%s,legacy_actual_kind=%s,legacy_actual_ref=%s WHERE id=%s''',
                        [old, kind, ref, source_id])

    def test_current_id_replaces_name_without_overwriting_legacy_identity(self):
        self.install()
        self.assertEqual(self.db.execute('''SELECT legacy_learner_id,learner_id,actual_hours
            FROM "Learner".source_lms_actual_hours ORDER BY legacy_learner_id''').fetchall(),
                         [(901, 1, 2), (902, 2, 1), (903, None, 3), (904, None, 4)])
        self.assertEqual(self.db.execute('''SELECT count(*) FROM information_schema.columns
            WHERE table_schema='Learner' AND table_name IN ('source_lms_actual_hours','learner_activity_sources')
              AND column_name IN ('aptem_id','legacy_actual_aptem_id','learner_profile_id')''').fetchone()[0], 0)

    def test_owner_and_legacy_row_are_both_enforced(self):
        self.install()
        self.error(lambda: self.link(source_id=22))
        self.error(lambda: self.link(old=902, kind='video', ref='ref-b'))
        self.error(lambda: self.link(ref='unknown'))
        self.link(source_id=22, old=902, kind='video', ref='ref-b')

    def test_unmatched_archive_cannot_be_attached_to_an_arbitrary_learner(self):
        self.install()
        self.error(lambda: self.link(source_id=33, old=903, kind='reading', ref='ref-c'))

    def test_partial_keys_cannot_bypass_owner_foreign_key(self):
        self.install()
        for patch_values in ({'old': None}, {'kind': None}, {'ref': None}, {'old': None, 'kind': None}):
            with self.subTest(patch_values=patch_values):
                self.error(lambda: self.link(**patch_values), psycopg.errors.CheckViolation)
        self.link(old=None, kind=None, ref=None)

    def test_current_learner_external_id_can_change_independently(self):
        self.install()
        self.db.execute('UPDATE "Learner".learners SET aptem_id=NULL WHERE id=1')
        self.assertEqual(self.db.execute('''SELECT h.learner_id,s.learner_id FROM
            "Learner".source_lms_actual_hours h JOIN "Learner".learner_activity_sources s
            ON h.legacy_learner_id=s.legacy_actual_learner_id WHERE s.id=11''').fetchone(), (1, 1))

    def test_missing_current_learner_is_rejected(self):
        self.install()
        self.error(lambda: self.db.execute('''UPDATE "Learner".source_lms_actual_hours
            SET learner_id=999 WHERE legacy_learner_id=903'''))

    def test_linked_owners_and_history_cannot_be_changed_or_deleted(self):
        self.install()
        for statement in (
            'UPDATE "Learner".learner_activity_sources SET learner_id=2 WHERE id=11',
            'UPDATE "Learner".source_lms_actual_hours SET learner_id=2 WHERE legacy_learner_id=901',
            'DELETE FROM "Learner".source_lms_actual_hours WHERE legacy_learner_id=901',
            'DELETE FROM "Learner".learners WHERE id=1',
        ):
            with self.subTest(statement=statement):
                self.error(lambda: self.db.execute(statement),
                           (psycopg.errors.ForeignKeyViolation, psycopg.errors.RestrictViolation))

    def test_upgrade_and_reinstall_preserve_hours_progress_payload_and_monthly(self):
        sources_before = self.db.execute('''SELECT to_jsonb(s)-'legacy_actual_aptem_id'
            FROM "Learner".learner_activity_sources s ORDER BY id''').fetchall()
        progress_before = self.db.execute('SELECT * FROM "Learner".learner_progress_entries').fetchall()
        monthly_before = self.db.execute('SELECT * FROM "Learner".learner_monthly_targets').fetchall()
        # Any source data rewrite would invoke this existing event trigger.
        self.db.execute('''CREATE FUNCTION "Learner".guard_source_write() RETURNS trigger LANGUAGE plpgsql AS
            $$BEGIN RAISE EXCEPTION 'Unexpected data write'; END$$''')
        self.db.execute('''CREATE TRIGGER guard_source_write AFTER UPDATE ON "Learner".learner_activity_sources
            FOR EACH STATEMENT EXECUTE FUNCTION "Learner".guard_source_write()''')
        self.install()
        self.install()
        self.assertEqual(self.db.execute('''SELECT to_jsonb(s) FROM "Learner".learner_activity_sources s ORDER BY id''').fetchall(), sources_before)
        self.assertEqual(self.db.execute('SELECT * FROM "Learner".learner_progress_entries').fetchall(), progress_before)
        self.assertEqual(self.db.execute('SELECT * FROM "Learner".learner_monthly_targets').fetchall(), monthly_before)
        self.assertEqual(self.db.execute('SELECT sum(actual_hours) FROM "Learner".source_lms_actual_hours').fetchone()[0], 10)

    def test_unresolved_profile_link_blocks_removal(self):
        self.db.execute('''UPDATE "Learner".source_lms_actual_hours SET learner_profile_id=NULL WHERE learner_id=901''')
        self.error(self.install, RuntimeError)
        self.assertIsNotNone(existing.migration._columns(self.db.cursor(), migration.OLD).get('aptem_id'))

    def test_dependent_view_aborts_transaction_instead_of_being_dropped(self):
        self.db.execute('''CREATE VIEW "Learner".external_identity_report AS
            SELECT aptem_id FROM "Learner".source_lms_actual_hours''')
        self.error(self.install, psycopg.errors.DependentObjectsStillExist)
        self.assertEqual(self.db.execute('SELECT count(*) FROM "Learner".external_identity_report').fetchone()[0], 4)

    def test_identity_trigger_requires_review_before_removal(self):
        self.db.execute('''CREATE FUNCTION "Learner".external_identity_guard() RETURNS trigger LANGUAGE plpgsql AS
            $$BEGIN PERFORM NEW.legacy_actual_aptem_id; RETURN NEW; END$$''')
        self.db.execute('''CREATE TRIGGER external_identity_guard BEFORE UPDATE ON "Learner".learner_activity_sources
            FOR EACH ROW EXECUTE FUNCTION "Learner".external_identity_guard()''')
        self.error(self.install, RuntimeError)

    def test_maintenance_readers_scope_by_current_id_and_keep_external_report_labels(self):
        self.install()
        for module_name, function_name in (
            ('scripts.reconcile_old_lms_missing_ssot', 'read_state'),
            ('scripts.reconcile_current_20_evidence', 'fetch_state'),
        ):
            module = importlib.import_module(module_name)
            db = self.db

            class ScopedReader:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    pass

                def execute(self, statement, params=()):
                    if 'source_lms_actual_hours' in statement:
                        with db.cursor(row_factory=dict_row) as cursor:
                            self.rows = cursor.execute(statement, params).fetchall()
                    elif 'SELECT id,enrolment_id,programme_id,aptem_id,full_name' in statement:
                        self.rows = [{'id': 1, 'aptem_id': 70001}]
                    elif 'current_database()' in statement:
                        self.rows = [{'name': 'synthetic'}]
                    else:
                        self.rows = []
                    return self

                def fetchall(self):
                    return self.rows

                def fetchone(self):
                    return self.rows[0]

            with self.subTest(module=module_name), patch.object(module, 'ROSTER', [70001]):
                reader = ScopedReader()
                arg = SimpleNamespace(cursor=lambda: reader) if function_name == 'read_state' else reader
                rows = getattr(module, function_name)(arg)['old']
                self.assertEqual(len(rows), 1)
                self.assertEqual((rows[0]['learner_id'], rows[0]['legacy_learner_id'], rows[0]['aptem_id']), (1, 901, 70001))
