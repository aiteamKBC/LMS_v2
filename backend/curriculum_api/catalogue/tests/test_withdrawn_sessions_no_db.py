"""Withdrawal preserves retained bookings and scopes retirement to unused future rows."""
from unittest.mock import patch

from django.test import SimpleTestCase

from curriculum_api.catalogue.infrastructure import withdrawn_sessions as subject


def component(identifier='component', occurrence='occurrence', **changes):
    return {'id': identifier, 'type': 'live_session', 'settings_json': {
        'teamsLiveSessionId': 'series', 'teamsOccurrenceId': occurrence,
        'teamsSessionNumber': 1,
    }, **changes}


class WithdrawnSessionsTests(SimpleTestCase):
    def setUp(self):
        self.write = self.enterContext(patch.object(subject, 'update_authoring_rows'))
        self.enterContext(patch.object(subject, 'authoring_table_name', side_effect=lambda table: table))

    def test_kept_component_and_replacement_owner_preserve_booking(self):
        for saved in ([component()], [component(identifier='replacement')]):
            subject.supersede_withdrawn_sessions('module', [component()], saved)
        self.write.assert_not_called()

    def test_archived_detached_and_unverified_components_do_not_retire_bookings(self):
        rows = [component(status='inactive'), component(library_state='detached'),
                component(settings_json={'teamsLiveSessionId': 'series',
                                         'teamsOccurrenceId': 'occurrence',
                                         'teamsCalendarBinding': 'unverified'})]
        subject.supersede_withdrawn_sessions('module', rows, [])
        self.write.assert_not_called()

    def test_removed_component_retirement_requires_future_unused_owned_occurrence(self):
        subject.supersede_withdrawn_sessions('module', [component()], [])
        self.write.assert_called_once()
        table, clause, values, payload = self.write.call_args.args
        self.assertEqual(table, subject.LIVE_SESSION_OCCURRENCES_TABLE)
        self.assertEqual(payload['status'], 'superseded')
        self.assertIn("status = 'scheduled' AND scheduled_start > %s", clause)
        self.assertIn('actual_start IS NULL AND actual_end IS NULL', clause)
        self.assertIn('participant_count = 0', clause)
        self.assertIn(subject.LIVE_SESSION_ATTENDANCE_TABLE, clause)
        self.assertIn(subject.LIVE_SESSION_ARTIFACTS_TABLE, clause)
        self.assertIn(subject.MODULE_TEAMS_SHARES_TABLE, clause)
        self.assertEqual(values[0], 'occurrence')
        self.assertEqual(values[-4:], ['series', 'module', 'module', 'module'])
