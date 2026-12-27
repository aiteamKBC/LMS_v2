"""Read-only coach visibility rules; no Django setup or database required."""

from types import SimpleNamespace
import unittest

from coach_api.withdrawn_visibility import (
    is_withdrawn_programme_status,
    visible_coach_events,
    visible_coach_profiles,
)


class WithdrawnCoachVisibilityTests(unittest.TestCase):
    def test_only_withdrawn_profiles_are_hidden(self):
        profiles = [
            SimpleNamespace(id=1, programme_status="Withdrawn"),
            SimpleNamespace(id=2, programme_status="Active"),
            SimpleNamespace(id=3, programme_status="On break"),
            SimpleNamespace(id=4, programme_status=" withdrawn "),
        ]
        self.assertTrue(is_withdrawn_programme_status("WITHDRAWN"))
        self.assertEqual([row.id for row in visible_coach_profiles(profiles)], [2, 3])

    def test_all_review_states_for_withdrawn_learner_are_hidden(self):
        events = [
            {"learnerId": "1", "source": "mcr", "status": "completed"},
            {"learnerId": 1, "source": "progress-review", "status": "not-scheduled"},
            {"learnerId": "2", "source": "mcr", "status": "scheduled"},
            {"source": "live-session", "status": "scheduled"},
        ]
        self.assertEqual(visible_coach_events(events, {1}), events[2:])


if __name__ == "__main__":
    unittest.main()
