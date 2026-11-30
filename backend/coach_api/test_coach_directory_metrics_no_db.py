"""Focused regressions for the admin All Coaches performance aggregation."""
from datetime import date
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from . import views


OWNER = "coach@example.test"


class CoachDirectoryMetricsTests(SimpleTestCase):
    def test_caseload_counts_follow_the_canonical_coach_relationship(self):
        manager = MagicMock()
        query = manager.annotate.return_value.filter.return_value
        query.values_list.return_value = [
            (OWNER, "Active", "Learner One"),
            (OWNER, "Withdrawn", "Learner Two"),
        ]

        with patch.object(views.LearnerProfile, "objects", manager):
            result = views.caseload_counts_by_coach({OWNER})

        self.assertEqual(result, {OWNER: {"total": 2, "active": 1}})
        coach_key = manager.annotate.call_args.kwargs["coach_email_key"]
        self.assertIn("coach_record__email", str(coach_key))

    def test_performance_uses_shared_read_model_and_one_bulk_query(self):
        cursor = MagicMock()
        cursor.fetchall.return_value = [(
            OWNER, 86, 3, 4, 2, 1, 7,
            5, 4, 1, 3, 2, 1,
        )]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor

        with patch.object(views, "connections", {"default": connection}), \
             patch.object(views.router, "db_for_read", return_value="default"):
            result = views.coach_performance_metrics_by_coach(
                {OWNER}, today=date(2026, 11, 30),
            )

        self.assertEqual(result[OWNER]["attendanceRate"], 86)
        self.assertEqual(result[OWNER]["progressReviewRate"], 80)
        self.assertEqual(result[OWNER]["pendingMarking"], 3)
        self.assertEqual(result[OWNER]["otjh"], {
            "onTrack": 4, "needAttention": 2, "atRisk": 1,
        })
        sql, params = cursor.execute.call_args.args
        self.assertIn('FROM "platform_read_models"', sql)
        self.assertIn("JOIN curriculum.coaches AS coaches", sql)
        self.assertNotIn("coach_dashboard_snapshots", sql)
        self.assertEqual(params[3], [OWNER])
