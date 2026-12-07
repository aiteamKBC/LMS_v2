"""MigrationExecutor coverage for 0045 on disposable PostgreSQL only."""
import os
import unittest

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder


RUN = os.environ.get("RUN_COACH_0045_MIGRATION_POSTGRES", "").strip() == "1"
TARGET = ("coach_api", "0045_normalize_remaining_coach_state")


@unittest.skipUnless(RUN, "Set RUN_COACH_0045_MIGRATION_POSTGRES=1 on disposable PostgreSQL.")
class RemainingCoachStateMigrationPostgresTests(unittest.TestCase):
    def setUp(self):
        self.assertEqual(connection.vendor, "postgresql")
        self.assertIn(connection.settings_dict.get("HOST"), {"127.0.0.1", "localhost"})
        with connection.cursor() as cursor:
            for schema in ('"Coach"', '"Learner"', "curriculum", "login"):
                cursor.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
                cursor.execute(f"CREATE SCHEMA {schema}")
            cursor.execute("CREATE TABLE curriculum.coaches(id varchar(255) PRIMARY KEY,email text NOT NULL)")
            cursor.execute('CREATE TABLE "Learner".learners(id bigint PRIMARY KEY)')
            cursor.execute('CREATE TABLE login."Login_accounts"(id bigint PRIMARY KEY)')
            cursor.execute(
                "INSERT INTO curriculum.coaches VALUES ('coach-a','a@example.test'),('coach-b','b@example.test')"
            )
            cursor.execute('INSERT INTO "Learner".learners VALUES (407),(408)')
            cursor.execute('INSERT INTO login."Login_accounts" VALUES (11)')

            cursor.execute('''CREATE TABLE "Coach".coach_attendance_adjustment(
                id bigint PRIMARY KEY,owner_email text NOT NULL,learner_id bigint NOT NULL,
                learner_profile_link_id bigint)''')
            cursor.execute('''CREATE TABLE "Coach".coach_calendar_color_preference(
                id bigint PRIMARY KEY,owner_email text NOT NULL,scope text NOT NULL,scope_key text NOT NULL)''')
            cursor.execute('''ALTER TABLE "Coach".coach_calendar_color_preference
                ADD CONSTRAINT coach_color_pref_owner_scope_key_uniq UNIQUE(owner_email,scope,scope_key)''')
            cursor.execute('''CREATE INDEX coach_color_owner_scope_idx
                ON "Coach".coach_calendar_color_preference(owner_email,scope)''')
            cursor.execute('''CREATE TABLE "Coach".coach_manual_attendance(
                id bigint PRIMARY KEY,owner_email text NOT NULL,learner_id bigint NOT NULL,
                session_date date NOT NULL,enrolment_id bigint,enrolment_link_id bigint,
                learner_email text,learner_name text,learner_profile_link_id bigint)''')
            cursor.execute('''CREATE INDEX coach_manual_att_owner_idx
                ON "Coach".coach_manual_attendance(owner_email,learner_id,session_date DESC)''')
            cursor.execute('''CREATE TABLE "Coach".coach_imported_meeting_ownership(
                id bigint PRIMARY KEY,owner_email text NOT NULL,learner_id bigint NOT NULL)''')
            cursor.execute('''CREATE TABLE "Coach".coach_imported_review_instance(
                id bigint PRIMARY KEY,owner_email text NOT NULL,learner_id bigint NOT NULL,event_key text NOT NULL)''')
            cursor.execute('''ALTER TABLE "Coach".coach_imported_review_instance
                ADD CONSTRAINT coach_imported_review_owner_event_unique UNIQUE(owner_email,event_key)''')
            cursor.execute('''CREATE UNIQUE INDEX coach_imported_review_owner_event_ci_unique
                ON "Coach".coach_imported_review_instance(lower(owner_email),event_key)''')
            cursor.execute('''CREATE TABLE "Coach".coach_review_reschedule(
                id bigint PRIMARY KEY,owner_email text NOT NULL,learner_id bigint NOT NULL)''')
            cursor.execute('''CREATE TABLE "Coach".coach_migrated_review_signature(
                id bigint PRIMARY KEY,signer_account_id bigint NOT NULL)''')
            for table in (
                "coaching_completion_reminder", "coaching_completion_digest",
                "coaching_completion_session", "coach_dashboard_snapshot",
            ):
                cursor.execute(f'CREATE TABLE "Coach".{table}(id bigint PRIMARY KEY)')

            for table, owner, learner in (
                ("coach_attendance_adjustment", "A@example.test", 407),
                ("coach_manual_attendance", "a@example.test", 407),
                ("coach_imported_meeting_ownership", "b@example.test", 408),
                ("coach_review_reschedule", "B@example.test", 408),
            ):
                if table == "coach_manual_attendance":
                    cursor.execute(
                        f'''INSERT INTO "Coach".{table}
                            (id,owner_email,learner_id,session_date) VALUES (1,%s,%s,'2026-12-01')''',
                        [owner, learner],
                    )
                else:
                    cursor.execute(
                        f'INSERT INTO "Coach".{table}(id,owner_email,learner_id) VALUES (1,%s,%s)',
                        [owner, learner],
                    )
            cursor.execute('''INSERT INTO "Coach".coach_calendar_color_preference
                VALUES (1,'a@example.test','event','review')''')
            cursor.execute('''INSERT INTO "Coach".coach_imported_review_instance
                VALUES (1,'b@example.test',408,'review-1')''')
            cursor.execute('''INSERT INTO "Coach".coach_migrated_review_signature VALUES (1,11),(2,12)''')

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

    def test_legacy_rows_become_canonical_and_reapplication_is_idempotent(self):
        self._apply()
        with connection.cursor() as cursor:
            for table, expected in (
                ("coach_attendance_adjustment", ("coach-a", 407)),
                ("coach_manual_attendance", ("coach-a", 407)),
                ("coach_imported_meeting_ownership", ("coach-b", 408)),
                ("coach_imported_review_instance", ("coach-b", 408)),
                ("coach_review_reschedule", ("coach-b", 408)),
            ):
                cursor.execute(f'SELECT coach_id,learner_id FROM "Coach".{table} WHERE id=1')
                self.assertEqual(cursor.fetchone(), expected)
            cursor.execute('''SELECT signer_account_id,signer_account_link_id
                FROM "Coach".coach_migrated_review_signature ORDER BY id''')
            self.assertEqual(cursor.fetchall(), [(11, 11), (12, None)])
            cursor.execute("""SELECT table_name FROM information_schema.tables
                WHERE table_schema='Coach' AND table_name=ANY(%s)""", [[
                    "coaching_completion_reminder", "coaching_completion_digest",
                    "coaching_completion_session", "coach_dashboard_snapshot",
                ]])
            self.assertEqual(cursor.fetchall(), [])
            cursor.execute("""SELECT column_name FROM information_schema.columns
                WHERE table_schema='Coach' AND column_name='owner_email'
                  AND table_name=ANY(%s)""", [list((
                    "coach_attendance_adjustment", "coach_calendar_color_preference",
                    "coach_manual_attendance", "coach_imported_meeting_ownership",
                    "coach_imported_review_instance", "coach_review_reschedule",
                ))])
            self.assertEqual(cursor.fetchall(), [])

        MigrationRecorder(connection).record_unapplied(*TARGET)
        self._apply()
        with connection.cursor() as cursor:
            cursor.execute('SELECT coach_id FROM "Coach".coach_imported_review_instance WHERE id=1')
            self.assertEqual(cursor.fetchone(), ("coach-b",))

    def test_unresolved_owner_rolls_back_without_dropping_identity(self):
        with connection.cursor() as cursor:
            cursor.execute("UPDATE \"Coach\".coach_manual_attendance SET owner_email='missing@example.test'")
        with self.assertRaisesRegex(RuntimeError, "exactly one canonical coach"):
            self._apply()
        with connection.cursor() as cursor:
            cursor.execute('SELECT owner_email FROM "Coach".coach_manual_attendance')
            self.assertEqual(cursor.fetchone(), ("missing@example.test",))
            cursor.execute("""SELECT column_name FROM information_schema.columns
                WHERE table_schema='Coach' AND table_name='coach_manual_attendance'
                  AND column_name='coach_id'""")
            self.assertEqual(cursor.fetchall(), [])

    def test_nonempty_obsolete_table_blocks_retirement_atomically(self):
        with connection.cursor() as cursor:
            cursor.execute('INSERT INTO "Coach".coach_dashboard_snapshot VALUES (1)')
        with self.assertRaisesRegex(RuntimeError, "historical row"):
            self._apply()
        with connection.cursor() as cursor:
            cursor.execute('SELECT count(*) FROM "Coach".coach_dashboard_snapshot')
            self.assertEqual(cursor.fetchone(), (1,))
            cursor.execute("""SELECT column_name FROM information_schema.columns
                WHERE table_schema='Coach' AND table_name='coach_imported_review_instance'
                  AND column_name='owner_email'""")
            self.assertEqual(cursor.fetchall(), [("owner_email",)])

    def test_conflicting_canonical_learner_link_blocks_retirement(self):
        with connection.cursor() as cursor:
            cursor.execute(
                'UPDATE "Coach".coach_attendance_adjustment '
                'SET learner_profile_link_id=408 WHERE id=1'
            )
        with self.assertRaisesRegex(RuntimeError, "conflicting canonical learner link"):
            self._apply()
        with connection.cursor() as cursor:
            cursor.execute(
                'SELECT owner_email,learner_id,learner_profile_link_id '
                'FROM "Coach".coach_attendance_adjustment WHERE id=1'
            )
            self.assertEqual(cursor.fetchone(), ("A@example.test", 407, 408))


if __name__ == "__main__":
    unittest.main()
