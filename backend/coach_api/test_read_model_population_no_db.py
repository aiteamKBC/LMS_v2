"""Focused guards for Coach Dashboard read-model population."""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from coach_api import read_model
from read_models.registry import registered


class CoachReadModelPopulationTests(SimpleTestCase):
    def test_scope_source_matches_primary_coaches_shown_by_directory(self):
        staff = [
            SimpleNamespace(email=" Coach.One@Example.test ", access="Coach", access_extra=None),
            SimpleNamespace(email="two@example.test", access="Staff", access_extra="Coach, Tutor"),
            SimpleNamespace(email="ignored@example.test", access="Tutor", access_extra=None),
        ]
        manager = MagicMock()
        manager.only.return_value = staff
        with patch("learner_api.models.StaffUser.objects", manager):
            self.assertEqual(
                read_model.coach_dashboard_scope_ids(100),
                ["coach.one@example.test"],
            )

    def test_registration_uses_current_schema(self):
        from coach_api.services.dashboard.service import CoachDashboardService

        spec = registered("coach.dashboard")
        self.assertEqual(spec.scope_type, "coach")
        self.assertEqual(spec.schema_version, CoachDashboardService.SCHEMA_VERSION)
        self.assertEqual(spec.schema_version, 23)

    @patch("coach_api.services.dashboard.service.CoachDashboardService.build_live")
    def test_invalid_payload_is_not_accepted_as_ready(self, build_live):
        build_live.return_value = {"learners": []}
        with self.assertRaisesMessage(ValueError, "missing canonical fields"):
            read_model.build_coach_dashboard("coach@example.test")

    def test_marking_projection_uses_canonical_profile_name(self):
        from coach_api.selectors.dashboard import marking

        profile = SimpleNamespace(
            id=7, enrolment_id=70, learner_type="apprenticeship",
            full_name="Synthetic Learner", programme="Programme", group_name="Group",
        )
        cursor = MagicMock()
        cursor.fetchall.return_value = [(7, 2, None, None)]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch.object(marking, "connections", {"enrolment": connection}):
            payload = marking.dashboard_marking_projection(SimpleNamespace(rows=[profile]))

        sql = cursor.execute.call_args.args[0]
        self.assertNotIn("learner_name", sql)
        self.assertEqual(payload["summary"]["pendingItems"], 2)
        self.assertEqual(payload["items"][0]["learner"], "Synthetic Learner")
