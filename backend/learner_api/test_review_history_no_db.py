"""Imported review date selection without database or external services."""
from django.test import SimpleTestCase

from .review_history import _serialize_review


class ImportedReviewDateTests(SimpleTestCase):
    def row(self, *, status="Scheduled", current=True, verified=True):
        return {
            "id": 1, "aptem_review_id": "synthetic-1", "review_name": "Progress Review 2",
            "review_type": "Progress Review", "reviewer_name": "Synthetic Coach",
            "learner_name": "Synthetic Learner", "planned_scheduled_date": "2026-11-25 14:00:00",
            "completed_date": None, "status": status, "extraction_status": "partial",
            "review_data": {"aptem_modern": {
                "current": current, "verified": verified,
                "date_semantics": "source_wall_clock",
                "planned_at": "2027-01-12T14:00:00",
            }},
        }

    def test_current_verified_source_time_replaces_stale_legacy_date(self):
        review = _serialize_review(self.row(), {})
        self.assertEqual((review["plannedDate"], review["plannedTime"]),
                         ("2027-01-12", "14:00"))
        self.assertEqual(review["status"], "scheduled")

    def test_unverified_or_noncurrent_capture_does_not_replace_date(self):
        for changes in ({"current": False}, {"verified": False}):
            with self.subTest(changes=changes):
                review = _serialize_review(self.row(**changes), {})
                self.assertEqual(review["plannedDate"], "2026-11-25")

    def test_completed_history_keeps_its_original_source_date(self):
        review = _serialize_review(self.row(status="Completed"), {})
        self.assertEqual(review["plannedDate"], "2026-11-25")

    def test_other_review_families_keep_their_existing_date(self):
        row = self.row()
        row["review_type"] = "Monthly Coaching Meeting"
        review = _serialize_review(row, {})
        self.assertEqual(review["plannedDate"], "2026-11-25")
