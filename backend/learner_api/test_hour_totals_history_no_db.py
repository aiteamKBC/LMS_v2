"""Hours never depend on frozen completion scores or missing historic rows."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from learner_api import canonical_learning as canonical
from learner_api.canonical_hours import full_hour_projection_ids


class HourTotalsHistoryTests(TestCase):
    owners = [
        {'id': 1, 'enrolment_id': 101, 'progress_transfer_active': True},
        {'id': 2, 'enrolment_id': 102, 'progress_transfer_active': True},
        {'id': 3, 'enrolment_id': 103, 'progress_transfer_active': True},
    ]

    def test_totals_skip_completion_only_transfer_but_keep_retakes_and_local_timers(self):
        with patch.object(canonical, 'query', side_effect=[
            [{'learner_id': 2}], [{'name': 'attempts'}], [
                {'enrolment_id': 101, 'timing': {}},
                {'enrolment_id': 101, 'timing': {'version': 1, 'verifiedSeconds': True}},
                {'enrolment_id': 101, 'timing': {'version': 1, 'verifiedSeconds': 100,
                                               'timeEntrySource': 'input', 'selectedSeconds': None}},
                {'enrolment_id': 103, 'timing': {'version': 1, 'verifiedSeconds': 0}},
            ],
        ]):
            self.assertEqual(full_hour_projection_ids(self.owners, completion_history=False), {2, 3})
        with patch.object(canonical, 'query', side_effect=[[], [{'name': None}]]):
            self.assertEqual(full_hour_projection_ids(self.owners), {1, 2, 3})

    def test_full_history_and_totals_keep_identical_hours_without_loading_transfer_bodies(self):
        owner = self.owners[0]
        stored = {'id': 8, 'learner_id': 1, 'accepted': True, 'actual_seconds': 3600,
                  'source_system': 'old_lms', 'completed': True, 'achieved_score': 90,
                  'source_payload': {}, 'reporting_month': '2026-09'}
        state = {101: {'items': [], 'records': [
            {**stored, 'completed': False, 'actual_seconds': 999999, 'achieved_score': 10},
            {'id': 9, 'accepted': True, 'actual_seconds': 5000, 'completed': True},
        ]}}
        frozen_before = deepcopy(state)
        with patch.object(canonical, '_entry_facts_bulk', return_value=[stored]), \
             patch.object(canonical, 'current_records_bulk', return_value={101: [stored]}), \
             patch('learner_api.journal_sources.enabled', return_value=False), \
             patch('learner_api.attendance_otjh.read_bulk', return_value={1: {}}), \
             patch('learner_api.progress_transfer_store.read_states', return_value=state) as read:
            full = canonical.entries_for_bulk([owner])[1]
            self.assertFalse(full[0]['completed'])
            self.assertEqual(full[0]['achieved_score'], 10)
            read.assert_called_once()
            read.reset_mock()
            narrow = canonical.entries_for_bulk([owner], hours_only=True)[1]
            read.assert_not_called()
            self.assertEqual(canonical.metrics_from_records(full, {})['otjh'],
                             canonical.metrics_from_records(narrow, {})['otjh'])
            self.assertEqual(canonical.metrics_from_records(narrow, {})['otjh']['actual'], 1)
        self.assertEqual(state, frozen_before)
