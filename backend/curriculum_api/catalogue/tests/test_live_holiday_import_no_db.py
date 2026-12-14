"""Exercise the real save-time holiday policy without Django or external I/O."""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import curriculum_api
from curriculum_api.catalogue.application import live_holiday_policy as policy


class LiveHolidaySaveTests(unittest.TestCase):
    def apply_policy(self, weeks, stored):
        views = SimpleNamespace(
            frontend_component_type=lambda value: value.replace('_', '-'),
            stored_component_type=lambda value: value.replace('-', '_'),
            ModuleAuthoringValidationError=ValueError,
        )
        with patch.object(curriculum_api, 'views', views, create=True), \
                patch.object(policy, 'module_closure_plan', return_value={'closedWeeks': []}), \
                patch.object(policy, 'closed_week_ids', return_value={'closed'}), \
                patch('socket.socket.connect', side_effect=AssertionError('Network forbidden')):
            return policy.without_new_closed_live({}, weeks, stored)

    def test_save_keeps_existing_live_session_and_settings(self):
        weeks = [{'id': 'closed', 'components': [{'id': 'live', 'type': 'live-session',
                  'settings': {'sessionDate': '2026-12-16', 'teamsOccurrenceId': 'synthetic'}}]}]
        original = copy.deepcopy(weeks)
        stored = [{'id': 'live', 'week_id': 'closed', 'type': 'live_session',
                   'settings_json': '{"sessionDate":"2026-12-16"}'}]
        self.assertEqual(self.apply_policy(weeks, stored), original)
        self.assertEqual(weeks, original)

    def test_save_removes_new_live_session_in_closed_week_only(self):
        reading = {'id': 'reading', 'type': 'reading', 'settings': {}}
        live = {'id': 'new-live', 'type': 'live-session', 'settings': {}}
        weeks = [{'id': 'closed', 'components': [live, reading]},
                 {'id': 'open', 'components': [live]}]
        result = self.apply_policy(weeks, [])
        self.assertEqual(result[0]['components'], [reading])
        self.assertEqual(result[1]['components'], [live])

    def test_save_rejects_moving_existing_booking_into_closed_week(self):
        weeks = [{'id': 'closed', 'components': [{'id': 'live', 'type': 'live-session',
                  'settings': {'sessionDate': '2026-12-16'}}]}]
        stored = [{'id': 'live', 'week_id': 'open', 'type': 'live_session', 'settings_json': {}}]
        with self.assertRaisesRegex(ValueError, 'cannot be moved into a holiday week'):
            self.apply_policy(weeks, stored)
