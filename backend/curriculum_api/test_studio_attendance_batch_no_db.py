"""AST endpoint fixtures: no Django settings, database, network or Graph."""
import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from curriculum_api.meetings.tests import test_session_results_no_db as harness


class StudioAttendanceBatchTests(unittest.TestCase):
    def setUp(self):
        self.fixture = harness.EndpointTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.ns = self.fixture.ns
        self.ns['connections']['default'].vendor = 'postgresql'
        self.ns['apply_recovery'] = lambda rows: None
        self.occurrences = [{'id': 'O', 'session_number': 1, 'status': 'completed',
            'attendance_report_id': 'REPORT', 'actual_end': '2026-10-07T12:00Z',
            'scheduled_start': '2026-10-07T10:00Z', 'scheduled_end': '2026-10-07T12:00Z'}]
        self.records = [
            {'id': 'A', 'occurrence_id': 'O', 'email': 'a@example.invalid', 'total_attendance_seconds': 7000},
            {'id': 'A2', 'occurrence_id': 'O', 'email': 'a@example.invalid', 'total_attendance_seconds': 0},
            {'id': 'B', 'occurrence_id': 'O', 'email': 'outsider@example.invalid', 'total_attendance_seconds': 7000},
        ]
        self.roster = [{'occurrence_id': 'O', 'learner_profile_id': 7,
            'learner_email': 'a@example.invalid', 'learner_name': 'Synthetic Learner',
            'attendance_status': 'absent', 'attended_seconds': 0}]

    def call(self):
        return self.ns['result_rows']({'id': 'SERIES', 'module_catalogue_id': 'MODULE'},
            email='a@example.invalid', attendance_only=True, occurrence_ids={'O'})

    def test_batched_inputs_preserve_ownership_duplicate_and_saved_attendance_rules(self):
        from learner_api import studio_read_context as scope
        self.ns['read'].side_effect = copy.deepcopy([self.occurrences, self.records, self.roster, []])
        expected = self.call()
        self.ns['read'].reset_mock(side_effect=True)
        self.ns['read'].return_value = []
        with scope.studio_read_scope(), patch.object(scope, 'read_batch',
                return_value=copy.deepcopy([self.occurrences, self.records, self.roster])) as batch:
            actual = self.call()
        self.assertEqual(actual, expected)
        self.assertEqual([row['email'] for row in actual[0]['attendance']], ['a@example.invalid'])
        self.assertEqual(actual[0]['attendance'][0]['seconds'], 7000)
        statements = batch.call_args.args[1]
        self.assertEqual(len(statements), 3)
        for sql, params in statements:
            self.assertIn('live_session_id=%s', sql)
            self.assertEqual(params[:2], ['SERIES', ['O']])
        self.assertEqual(statements[-1][1][-1], 'MODULE')
        self.assertEqual(self.ns['read'].call_count, 1)  # Optional aliases only.

    def test_batch_failure_is_not_hidden_or_retried(self):
        from learner_api import studio_read_context as scope
        with scope.studio_read_scope(), patch.object(scope, 'read_batch', side_effect=RuntimeError('offline')) as batch:
            with self.assertRaisesRegex(RuntimeError, 'offline'):
                self.call()
        batch.assert_called_once()
        self.ns['read'].assert_not_called()

    def test_empty_series_returns_no_roster_or_attendance(self):
        from learner_api import studio_read_context as scope
        with scope.studio_read_scope(), patch.object(scope, 'read_batch', return_value=[[], [], []]):
            self.assertEqual(self.call(), [])
        self.ns['read'].assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
