"""Read-only Coach contract checks against the normalized Development schema."""
import os
import re
import unittest
from contextlib import ExitStack

from django.conf import settings
from django.db import connection, transaction

from .models import (
    CoachAbsenceReport,
    CoachAttendanceSourceAdjustment,
    CoachCalendarColorPreference,
    CoachManualAttendance,
    ImportedMeetingOwnership,
    ImportedReviewInstance,
    MigratedReviewSignature,
    ReviewBookingReschedule,
)


RUN_TEST = os.environ.get("RUN_NORMALIZED_SCHEMA_POSTGRES_TESTS", "").strip() == "1"
EXPECTED_ENDPOINT = os.environ.get("COACH_NORMALIZED_SCHEMA_EXPECTED_ENDPOINT", "").strip()
WRITE_SQL = re.compile(
    r"^\s*(?:insert|update|delete|merge|create|alter|drop|truncate|grant|revoke|"
    r"comment|vacuum|reindex|cluster|refresh|call|do)\b",
    re.IGNORECASE,
)
RETIRED_RELATIONS = {
    "coach_dashboard_snapshot",
    "coach_pending_daily_snapshot",
    "coach_performance_snapshot",
    "coaching_completion_digest",
    "coaching_completion_reminder",
    "coaching_completion_session",
    "legacy_review_calendar_backup_20260913",
}


class _ReadOnlyGuard:
    def __call__(self, execute, sql, params, many, context):
        if WRITE_SQL.match(sql or "") or re.search(r"\bfor\s+(?:update|share)\b", sql or "", re.I):
            raise AssertionError(f"Write SQL is forbidden: {(sql or '')[:120]}")
        return execute(sql, params, many, context)


@unittest.skipUnless(
    RUN_TEST and EXPECTED_ENDPOINT,
    "Set RUN_NORMALIZED_SCHEMA_POSTGRES_TESTS=1 and the expected Development endpoint.",
)
class CoachNormalizedSchemaPostgresTests(unittest.TestCase):
    def setUp(self):
        endpoint = str(settings.DATABASES["default"].get("HOST") or "").split(".")[0]
        self.assertIn(endpoint, {EXPECTED_ENDPOINT, f"{EXPECTED_ENDPOINT}-pooler"})
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(transaction.atomic(using="default"))
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL transaction_read_only=on")
            cursor.execute("SHOW transaction_read_only")
            self.assertEqual(cursor.fetchone()[0], "on")
        self.stack.enter_context(connection.execute_wrapper(_ReadOnlyGuard()))

    def test_retired_relations_are_absent_and_link_relation_exists(self):
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT table_name FROM information_schema.tables
                     WHERE table_schema='Coach' AND table_name=ANY(%s)""",
                [sorted(RETIRED_RELATIONS)],
            )
            self.assertEqual(cursor.fetchall(), [])
            cursor.execute(
                """SELECT to_regclass('"Coach".coach_calendar_event_learner_link')
                """
            )
            self.assertIsNotNone(cursor.fetchone()[0])

    def test_changed_model_contracts_compile_and_project_identity(self):
        models = (
            ReviewBookingReschedule,
            ImportedReviewInstance,
            ImportedMeetingOwnership,
            CoachManualAttendance,
            CoachAttendanceSourceAdjustment,
            CoachCalendarColorPreference,
            CoachAbsenceReport,
            MigratedReviewSignature,
        )
        for model in models:
            with self.subTest(model=model.__name__):
                list(model.objects.order_by("pk")[:1])

        imported = ImportedReviewInstance.objects.order_by("pk").first()
        if imported:
            self.assertTrue(ImportedReviewInstance.objects.filter(
                pk=imported.pk, coach_id=imported.coach_id,
                owner_email__iexact=imported.owner_email,
            ).exists())
        manual = CoachManualAttendance.objects.order_by("pk").first()
        if manual:
            self.assertTrue(CoachManualAttendance.objects.filter(
                pk=manual.pk, coach_id=manual.coach_id,
                learner_profile_id=manual.learner_profile_id,
                owner_email__iexact=manual.owner_email,
            ).exists())

    def test_removed_columns_are_absent_from_changed_relations(self):
        forbidden = {
            "coach_imported_review_instance": {"owner_email", "learner_name", "learner_email"},
            "coach_manual_attendance": {"owner_email", "learner_name", "learner_email",
                                        "learner_profile_link_id", "enrolment_id", "enrolment_link_id"},
            "coach_attendance_adjustment": {"owner_email", "learner_name", "learner_email",
                                            "learner_profile_link_id"},
            "coach_review_reschedule": {"owner_email"},
            "coach_imported_meeting_ownership": {"owner_email"},
            "coach_calendar_color_preference": {"owner_email"},
            "coach_meeting_artifacts": {"owner_email"},
            "coach_meeting_attendance_reports": {"owner_email"},
            "coach_meeting_attendance": {"owner_email", "learner_name", "learner_email"},
            "coach_meeting_summaries": {"owner_email", "learner_name", "learner_profile_id"},
        }
        with connection.cursor() as cursor:
            for table, columns in forbidden.items():
                with self.subTest(table=table):
                    cursor.execute(
                        """SELECT column_name FROM information_schema.columns
                             WHERE table_schema='Coach' AND table_name=%s
                               AND column_name=ANY(%s) ORDER BY column_name""",
                        [table, sorted(columns)],
                    )
                    self.assertEqual(cursor.fetchall(), [])

    def test_performance_directory_uses_canonical_coach_join(self):
        from learner_api.models import PlacementCoach
        from .views import coach_performance_metrics_by_coach

        email = PlacementCoach.objects.exclude(email="").values_list("email", flat=True).first()
        self.assertTrue(email)
        result = coach_performance_metrics_by_coach({email.strip().casefold()})
        self.assertIsInstance(result, dict)


if __name__ == "__main__":
    unittest.main()
