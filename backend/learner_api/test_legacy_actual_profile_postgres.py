"""Current learner ownership on historical hours, in an isolated PostgreSQL DB."""
import importlib
import os
import unittest

import psycopg
from django.db.migrations.exceptions import IrreversibleError

from . import test_legacy_actual_links_postgres as existing


migration = importlib.import_module('learner_api.migrations.0035_source_lms_actual_hours_profile')


@unittest.skipUnless(os.environ.get('RUN_LEGACY_ACTUAL_LINK_TESTS') == '1',
                     'requires a verified disposable local PostgreSQL cluster')
class LegacyActualProfilePostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        existing.LegacyActualLinksPostgresTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        existing.LegacyActualLinksPostgresTests.tearDownClass.__func__(cls)

    def setUp(self):
        existing.LegacyActualLinksPostgresTests.setUp(self)
        migration.install(None, self.editor)

    def tearDown(self):
        self.db.rollback()

    def link(self, old=901, profile=1):
        self.db.execute('''UPDATE "Learner".source_lms_actual_hours
            SET learner_profile_id=%s WHERE learner_id=%s''', [profile, old])

    def test_current_id_is_distinct_from_preserved_legacy_id_and_hours(self):
        self.link()
        self.assertEqual(self.db.execute('''SELECT learner_id,learner_profile_id,aptem_id,actual_hours
            FROM "Learner".source_lms_actual_hours WHERE learner_id=901''').fetchone(), (901, 1, 70001, 2))

    def test_other_learner_is_rejected(self):
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            with self.db.transaction():
                self.link(profile=2)

    def test_null_external_identity_cannot_bypass_profile_check(self):
        with self.assertRaises(psycopg.errors.CheckViolation):
            with self.db.transaction():
                self.link(old=904, profile=3)

    def test_archived_unmatched_history_remains_unlinked(self):
        self.link()
        self.assertEqual(self.db.execute('''SELECT count(*) FROM "Learner".source_lms_actual_hours
            WHERE learner_profile_id IS NULL''').fetchone()[0], 3)

    def test_linked_profile_cannot_be_deleted(self):
        self.link()
        self.db.execute('DELETE FROM "Learner".learner_activity_sources WHERE learner_id=1')
        with self.assertRaises((psycopg.errors.ForeignKeyViolation, psycopg.errors.RestrictViolation)):
            with self.db.transaction():
                self.db.execute('DELETE FROM "Learner".learners WHERE id=1')

    def test_schema_reinstallation_preserves_existing_link(self):
        self.link()
        migration.install(None, self.editor)
        self.assertEqual(self.db.execute('''SELECT learner_profile_id FROM "Learner".source_lms_actual_hours
            WHERE learner_id=901''').fetchone()[0], 1)

    def test_populated_rollback_is_rejected(self):
        self.link()
        with self.assertRaises(IrreversibleError):
            migration.uninstall(None, self.editor)

    def test_empty_rollback_preserves_original_hours(self):
        migration.uninstall(None, self.editor)
        self.assertEqual(self.db.execute('SELECT sum(actual_hours) FROM "Learner".source_lms_actual_hours').fetchone()[0], 10)
