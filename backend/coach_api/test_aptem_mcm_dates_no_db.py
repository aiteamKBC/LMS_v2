"""Aptem MCM date separation without a database or external calendar calls."""

from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from . import views


class _ReviewCursor:
    def __init__(self, row):
        self.row = row
        self.description = [(key,) for key in row]
        self.sql = ""
        self.params = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql, params):
        self.sql = sql
        self.params = params

    def fetchall(self):
        return [tuple(self.row.values())]


class AptemMcmDateTests(SimpleTestCase):
    def test_original_target_stays_ordering_anchor_and_current_appointment_is_separate(self):
        cursor = _ReviewCursor({
            "learner_id": 42, "id": 7, "aptem_review_id": "source-7",
            "review_name": "Monthly Coaching Meeting 2", "review_type": "Monthly Coaching Meeting",
            "reviewer_name": "Synthetic Coach", "learner_name": "Synthetic Learner",
            "planned_scheduled_date": "2026-11-25 09:00:00", "completed_date": None,
            "status": "Scheduled", "review_data": {
                "aptem_learner_id": "700", "live_odata": {"PlannedDate": "2026-11-25T09:00:00Z"},
                "aptem_modern": {"current": True, "verified": True,
                                 "date_semantics": "source_wall_clock",
                                 "planned_at": "2027-01-12T14:00:00"},
            }, "extraction_status": "partial", "last_error": None,
            "has_review_sections": False, "source_learner_id": "700",
        })
        profile = SimpleNamespace(id=42, username="Synthetic Learner", email="learner@example.test")
        with patch.object(views, "connections", {"default": SimpleNamespace(cursor=lambda: cursor)}), \
                patch.object(views, "get_learner_db_alias", return_value="default"), \
                patch("coach_api.review_sources.imported_learner_identity", return_value={}):
            events, profiles = views.fetch_aptem_review_events(
                [profile], {42: 700}, owner_email="coach@example.test",
                owner_name="Synthetic Coach", projection_month="2027-01",
            )
            projected_sql, projected_params = cursor.sql, cursor.params
            cursor.row["status"] = "Not Scheduled"
            unbooked, _ = views.fetch_aptem_review_events(
                [profile], {42: 700}, owner_email="coach@example.test",
                owner_name="Synthetic Coach",
            )
            cursor.row["status"] = "Scheduled"
            cursor.row["review_data"]["aptem_modern"]["verified"] = False
            unverified, _ = views.fetch_aptem_review_events(
                [profile], {42: 700}, owner_email="coach@example.test",
                owner_name="Synthetic Coach",
            )

        self.assertEqual(profiles, {42})
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["reviewSource"], "aptem")
        self.assertEqual(event["targetDate"], "2026-11-25")
        self.assertEqual(event["sourcePlannedDate"], "2026-11-25")
        self.assertEqual(event["scheduledDate"], "2027-01-12")
        self.assertEqual(event["scheduledTime"], "14:00")
        self.assertEqual(event["date"], "2027-01-12")
        self.assertEqual(views.overlay_calendar_record(event, None)["date"], "2027-01-12")
        self.assertIn("live_odata", projected_sql)
        self.assertIn("aptem_modern,planned_at", projected_sql)
        self.assertIn("live_odata,PlannedDate", projected_sql)
        self.assertIn("2027-01", projected_params)
        self.assertEqual(unbooked[0]["targetDate"], "2026-11-25")
        self.assertIsNone(unbooked[0]["scheduledDate"])
        self.assertEqual(unbooked[0]["date"], "2026-11-25")
        self.assertIsNone(unverified[0]["scheduledDate"])
        self.assertEqual(unverified[0]["targetDate"], "2026-11-25")
        self.assertEqual(unverified[0]["date"], "2026-11-25")
