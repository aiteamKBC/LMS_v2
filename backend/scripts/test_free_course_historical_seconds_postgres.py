"""Migration regression tests in a freshly verified disposable local cluster."""
import importlib
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import test_source_activity_ksbs_postgres as isolated


def run(config):
    migration = importlib.import_module('learner_api.migrations.0053_free_course_historical_actual_seconds')

    class MigrationTests(unittest.TestCase):
        def setUp(self):
            self.db = psycopg.connect(**config, autocommit=True)
            self.addCleanup(self.db.close)
            self.db.execute('''DROP SCHEMA IF EXISTS "Learner" CASCADE;
                CREATE SCHEMA "Learner";
                CREATE TABLE "Learner".learner_free_course_progress (
                    id integer PRIMARY KEY, is_completed boolean, status text,
                    grade integer, ksb_snapshot jsonb);
                INSERT INTO "Learner".learner_free_course_progress
                    VALUES (1,true,'active',80,'["K1"]'),(2,false,'inactive',40,'["K2"]');''')
            self.editor = SimpleNamespace(
                connection=SimpleNamespace(vendor='postgresql', alias='default'),
                execute=self.db.execute,
            )

        def apply(self):
            with self.db.transaction():
                migration.forward(None, self.editor)

        def rows(self):
            return self.db.execute('SELECT to_jsonb(p) FROM "Learner".learner_free_course_progress p ORDER BY id').fetchall()

        def test_fresh_schema_preserves_existing_data_and_defaults_to_null(self):
            before = self.rows()
            self.apply()
            after = self.rows()
            self.assertEqual(after, [({**row, 'historical_actual_seconds': None},) for row, in before])
            self.apply()
            self.assertEqual(self.rows(), after)

        def test_already_repaired_schema_keeps_history_and_archived_rows(self):
            self.db.execute('''ALTER TABLE "Learner".learner_free_course_progress
                ADD COLUMN historical_actual_seconds integer,
                ADD CONSTRAINT free_progress_historical_actual_seconds_nonnegative
                    CHECK(historical_actual_seconds >= 0);
                UPDATE "Learner".learner_free_course_progress
                    SET historical_actual_seconds=CASE WHEN id=1 THEN 17590 ELSE 0 END;''')
            before = self.rows()
            self.apply()
            self.apply()
            self.assertEqual(self.rows(), before)

        def test_missing_constraint_is_installed_and_rejects_negative_seconds(self):
            self.db.execute('ALTER TABLE "Learner".learner_free_course_progress ADD COLUMN historical_actual_seconds integer')
            self.apply()
            with self.assertRaises(psycopg.errors.CheckViolation):
                self.db.execute('UPDATE "Learner".learner_free_course_progress SET historical_actual_seconds=-1 WHERE id=1')
            for value in (None, 0, 17590):
                self.db.execute('UPDATE "Learner".learner_free_course_progress SET historical_actual_seconds=%s WHERE id=1', [value])
            self.apply()
            self.assertEqual(self.rows()[0][0]['historical_actual_seconds'], 17590)

        def test_incompatible_existing_column_is_rejected_without_repair(self):
            self.db.execute('ALTER TABLE "Learner".learner_free_course_progress ADD COLUMN historical_actual_seconds bigint')
            before = self.rows()
            with self.assertRaises(psycopg.errors.RaiseException):
                self.apply()
            self.assertEqual(self.rows(), before)

        def test_weaker_existing_constraint_is_rejected_without_replacement(self):
            self.db.execute('''ALTER TABLE "Learner".learner_free_course_progress
                ADD COLUMN historical_actual_seconds integer,
                ADD CONSTRAINT free_progress_historical_actual_seconds_nonnegative
                    CHECK(historical_actual_seconds >= -1)''')
            before = self.rows()
            with self.assertRaises(psycopg.errors.RaiseException):
                self.apply()
            self.assertEqual(self.rows(), before)

        def test_irreversibility_is_visible_to_django_preflight(self):
            self.assertFalse(migration.Migration.operations[0].reversible)

    return unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(MigrationTests)).wasSuccessful()


if __name__ == '__main__':
    isolated.run = run
    raise SystemExit(isolated.main())
