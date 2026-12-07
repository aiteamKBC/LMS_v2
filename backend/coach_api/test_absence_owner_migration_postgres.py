"""Real MigrationExecutor coverage for 0044 on disposable PostgreSQL only."""
import os
import unittest

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder


RUN = os.environ.get("RUN_COACH_ABSENCE_MIGRATION_POSTGRES", "").strip() == "1"
TARGET = ("coach_api", "0044_coach_absence_canonical_owner")


@unittest.skipUnless(RUN, "Set RUN_COACH_ABSENCE_MIGRATION_POSTGRES=1 on disposable PostgreSQL.")
class CoachAbsenceOwnerMigrationPostgresTests(unittest.TestCase):
    def setUp(self):
        self.assertEqual(connection.vendor, "postgresql")
        self.assertIn(connection.settings_dict.get("HOST"), {"127.0.0.1", "localhost"})
        with connection.cursor() as cursor:
            cursor.execute('DROP SCHEMA IF EXISTS "Coach" CASCADE')
            cursor.execute('DROP SCHEMA IF EXISTS "Learner" CASCADE')
            cursor.execute('DROP SCHEMA IF EXISTS curriculum CASCADE')
            cursor.execute('CREATE SCHEMA "Coach"')
            cursor.execute('CREATE SCHEMA "Learner"')
            cursor.execute('CREATE SCHEMA curriculum')
            cursor.execute('''CREATE TABLE curriculum.coaches (
                id varchar(255) PRIMARY KEY, email text NOT NULL
            )''')
            cursor.execute('''CREATE TABLE "Learner".learners (
                id bigint PRIMARY KEY, enrolment_id bigint NOT NULL UNIQUE
            )''')
            cursor.execute('''CREATE TABLE "Coach".coach_absence_report (
                id bigint PRIMARY KEY,
                attendance_id bigint NOT NULL UNIQUE,
                owner_email varchar(255) NOT NULL,
                owner_name varchar(255) NOT NULL DEFAULT '',
                learner_id bigint NOT NULL,
                learner_name varchar(255) NOT NULL,
                learner_email varchar(255) NOT NULL DEFAULT '',
                status varchar(20) NOT NULL DEFAULT 'pending',
                session_date date NOT NULL
            )''')
            cursor.execute('''CREATE INDEX coach_abs_owner_status_idx
                ON "Coach".coach_absence_report(owner_email,status,session_date DESC)''')
            cursor.execute('''CREATE INDEX coach_abs_learner_date_idx
                ON "Coach".coach_absence_report(learner_id,session_date DESC)''')
            cursor.execute(
                "INSERT INTO curriculum.coaches(id,email) VALUES (%s,%s),(%s,%s)",
                ["coach-a", "a@example.test", "coach-b", "b@example.test"],
            )
            cursor.execute(
                'INSERT INTO "Learner".learners(id,enrolment_id) VALUES (%s,%s),(%s,%s)',
                [407, 285, 408, 286],
            )
            cursor.execute(
                '''INSERT INTO "Coach".coach_absence_report
                   (id,attendance_id,owner_email,owner_name,learner_id,learner_name,
                    learner_email,status,session_date)
                   VALUES (1,101,%s,'Coach A',285,'Learner A','la@example.test','pending','2026-12-01'),
                          (2,102,%s,'Coach B',286,'Learner B','lb@example.test','approved','2026-12-02')''',
                ["A@example.test", "b@example.test"],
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
        # Replacement baselines deliberately remain unapplied in this synthetic
        # fixture: their catalog validators need the whole production schema.
        # Execute exactly 0044 while retaining MigrationExecutor's real state,
        # schema-editor, transaction and migration-recorder behaviour.
        migration = executor.loader.graph.nodes[TARGET]
        executor.migrate([TARGET], plan=[(migration, False)])

    def test_legacy_conversion_and_normalized_reapplication_preserve_owners(self):
        self._apply()
        with connection.cursor() as cursor:
            cursor.execute(
                '''SELECT id,coach_id,learner_id FROM "Coach".coach_absence_report ORDER BY id'''
            )
            self.assertEqual(cursor.fetchall(), [(1, "coach-a", 407), (2, "coach-b", 408)])
            cursor.execute(
                """SELECT column_name FROM information_schema.columns
                     WHERE table_schema='Coach' AND table_name='coach_absence_report'
                       AND column_name=ANY(%s)""",
                [["owner_email", "owner_name", "learner_email", "learner_name"]],
            )
            self.assertEqual(cursor.fetchall(), [])
            cursor.execute(
                """SELECT conname,pg_get_constraintdef(oid)
                     FROM pg_constraint
                    WHERE conrelid=to_regclass('"Coach".coach_absence_report')
                      AND conname IN ('coach_absence_report_coach_fk','coach_absence_report_learner_fk')
                    ORDER BY conname"""
            )
            constraints = cursor.fetchall()
        self.assertEqual(len(constraints), 2)
        self.assertTrue(all("ON DELETE RESTRICT" in definition for _name, definition in constraints))

        # An existing normalized installation may not have recorded 0044 yet.
        # Re-applying after deleting only that disposable history row must adopt
        # the canonical table without changing its ownership.
        MigrationRecorder(connection).record_unapplied(*TARGET)
        self._apply()
        with connection.cursor() as cursor:
            cursor.execute(
                '''SELECT id,coach_id,learner_id FROM "Coach".coach_absence_report ORDER BY id'''
            )
            self.assertEqual(cursor.fetchall(), [(1, "coach-a", 407), (2, "coach-b", 408)])

    def test_unresolved_owner_fails_before_identity_data_is_removed(self):
        with connection.cursor() as cursor:
            cursor.execute(
                '''UPDATE "Coach".coach_absence_report SET owner_email=%s WHERE id=1''',
                ["missing@example.test"],
            )
        with self.assertRaisesRegex(RuntimeError, "exactly one canonical coach"):
            self._apply()
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT column_name FROM information_schema.columns
                     WHERE table_schema='Coach' AND table_name='coach_absence_report'
                       AND column_name IN ('owner_email','owner_name','learner_email','learner_name','coach_id')
                     ORDER BY column_name"""
            )
            self.assertEqual(
                cursor.fetchall(),
                [("learner_email",), ("learner_name",), ("owner_email",), ("owner_name",)],
            )
            cursor.execute('SELECT owner_email,learner_id FROM "Coach".coach_absence_report WHERE id=1')
            self.assertEqual(cursor.fetchone(), ("missing@example.test", 285))


if __name__ == "__main__":
    unittest.main()
