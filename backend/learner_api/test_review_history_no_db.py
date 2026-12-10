"""Imported review date selection without database or external services."""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from .calendar import _assignment_imported_mcm_month
from .review_history import _serialize_review


class ImportedReviewDateTests(SimpleTestCase):
    def row(self, *, status="Scheduled", current=True, verified=True):
        return {
            "id": 1, "aptem_review_id": "synthetic-1", "review_name": "Progress Review 2",
            "review_type": "Progress Review", "reviewer_name": "Synthetic Coach",
            "learner_name": "Synthetic Learner", "planned_scheduled_date": "2026-11-25 14:00:00",
            "completed_date": None, "status": status, "extraction_status": "partial",
            "review_data": {"live_odata": {"PlannedDate": "2026-11-25T14:00:00Z"}, "aptem_modern": {
                "current": current, "verified": verified,
                "date_semantics": "source_wall_clock",
                "planned_at": "2027-01-12T14:00:00",
            }},
        }

    def test_current_verified_source_time_replaces_stale_legacy_date(self):
        review = _serialize_review(self.row(), {})
        self.assertEqual((review["plannedDate"], review["plannedTime"]),
                         ("2027-01-12", "14:00"))
        self.assertEqual(review["targetDate"], "2026-11-25")
        self.assertEqual(review["status"], "scheduled")

    def test_aptem_target_uses_the_uk_calendar_day_across_summer_time(self):
        row = self.row()
        row["review_data"]["live_odata"]["PlannedDate"] = "2027-06-08T23:00:00Z"
        self.assertEqual(_serialize_review(row, {})["targetDate"], "2027-06-09")

    def test_missing_aptem_target_is_not_invented_from_the_scheduled_date(self):
        row = self.row()
        del row["review_data"]["live_odata"]
        self.assertIsNone(_serialize_review(row, {})["targetDate"])

    def test_unverified_or_noncurrent_capture_does_not_replace_date(self):
        for changes in ({"current": False}, {"verified": False}):
            with self.subTest(changes=changes):
                review = _serialize_review(self.row(**changes), {})
                self.assertEqual(review["plannedDate"], "2026-11-25")

    def test_completed_history_keeps_its_original_source_date(self):
        review = _serialize_review(self.row(status="Completed"), {})
        self.assertEqual(review["plannedDate"], "2026-11-25")

    def test_monthly_coaching_separates_original_target_and_current_aptem_appointment(self):
        row = self.row()
        row["review_type"] = "Monthly Coaching Meeting"
        review = _serialize_review(row, {})
        self.assertEqual((review["targetDate"], review["plannedDate"], review["plannedTime"]),
                         ("2026-11-25", "2027-01-12", "14:00"))
        self.assertIs(review["aptemDateVerified"], True)

    def test_monthly_coaching_without_verified_capture_keeps_legacy_date(self):
        row = self.row(verified=False)
        row["review_type"] = "Monthly Coaching Meeting"
        review = _serialize_review(row, {})
        self.assertEqual((review["targetDate"], review["plannedDate"]),
                         ("2026-11-25", "2026-11-25"))
        self.assertIs(review["aptemDateVerified"], False)

    def test_other_review_families_keep_their_existing_date(self):
        row = self.row()
        row["review_type"] = "Gateway Review"
        review = _serialize_review(row, {})
        self.assertEqual(review["plannedDate"], "2026-11-25")
        self.assertIsNone(review["targetDate"])

    def test_imported_mcm_assignment_keeps_the_target_month_after_rescheduling(self):
        row = self.row()
        row["review_type"] = "Monthly Coaching Meeting"
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.description = [(key,) for key in row]
        cursor.fetchone.return_value = tuple(row.values())
        connection = SimpleNamespace(cursor=lambda: cursor)
        with patch("learner_api.calendar.connection", connection):
            month, error = _assignment_imported_mcm_month(42, 1)
        self.assertEqual((month, error), ("2026-11", None))

    def test_confirmed_absent_mcm_cannot_be_booked_from_assignment_history(self):
        row = self.row()
        row["review_type"] = "Monthly Coaching Meeting"
        row["review_data"]["aptem_learner_id"] = "700"
        row["review_data"]["aptem_modern"].update({
            "aptem_review_id": row["aptem_review_id"],
            "aptem_learner_id": "700", "both_tabs_complete": True,
            "current": False,
        })
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.description = [(key,) for key in row]
        cursor.fetchone.return_value = tuple(row.values())
        with patch("learner_api.calendar.connection", SimpleNamespace(cursor=lambda: cursor)):
            month, error = _assignment_imported_mcm_month(42, 1)
        self.assertIsNone(month)
        self.assertEqual(error[1], 409)
