"""Disposable PostgreSQL coverage for curriculum migration 0103."""
import os
import unittest

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder


RUN = os.environ.get("RUN_CURRICULUM_0103_MIGRATION_POSTGRES", "").strip() == "1"
TARGET = ("curriculum_api", "0103_retire_replaced_calendar_detail_state")


@unittest.skipUnless(RUN, "Set RUN_CURRICULUM_0103_MIGRATION_POSTGRES=1 on disposable PostgreSQL.")
class RetiredCurriculumStateMigrationPostgresTests(unittest.TestCase):
    def setUp(self):
        self.assertEqual(connection.vendor, "postgresql")
        self.assertIn(connection.settings_dict.get("HOST"), {"127.0.0.1", "localhost"})
        with connection.cursor() as cursor:
            cursor.execute("DROP SCHEMA IF EXISTS curriculum CASCADE")
            cursor.execute("CREATE SCHEMA curriculum")
            cursor.execute("CREATE TABLE curriculum.england_holidays(id text PRIMARY KEY)")
            cursor.execute(
                "CREATE TABLE curriculum.module_authoring_advanced_details(module_catalogue_id text PRIMARY KEY)"
            )
        recorder = MigrationRecorder(connection)
        recorder.ensure_schema()
        recorder.record_unapplied(*TARGET)
        executor = MigrationExecutor(connection)
        for app_label, name in executor.loader.graph.nodes:
            if (app_label, name) != TARGET:
                recorder.record_applied(app_label, name)

    def _apply(self):
        executor = MigrationExecutor(connection)
        migration = executor.loader.graph.nodes[TARGET]
        executor.migrate([TARGET], plan=[(migration, False)])

    def test_empty_replaced_tables_are_retired(self):
        self._apply()
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('curriculum.england_holidays')")
            self.assertIsNone(cursor.fetchone()[0])
            cursor.execute("SELECT to_regclass('curriculum.module_authoring_advanced_details')")
            self.assertIsNone(cursor.fetchone()[0])

    def test_historical_rows_block_retirement_atomically(self):
        with connection.cursor() as cursor:
            cursor.execute("INSERT INTO curriculum.england_holidays VALUES ('2026-12-25')")
        with self.assertRaisesRegex(RuntimeError, "historical row"):
            self._apply()
        with connection.cursor() as cursor:
            cursor.execute("SELECT id FROM curriculum.england_holidays")
            self.assertEqual(cursor.fetchone(), ("2026-12-25",))
            cursor.execute("SELECT to_regclass('curriculum.module_authoring_advanced_details')")
            self.assertIsNotNone(cursor.fetchone()[0])


if __name__ == "__main__":
    unittest.main()
