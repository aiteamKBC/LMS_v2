import unittest
from report_my_progress_hour_causes import event_aliases, facts, key


class HourCauseEvidenceTests(unittest.TestCase):
    def native(self, ident, **changes):
        return {'id': ident, 'kind': 'component', 'component_ref': 'COMP-SYNTHETIC',
                'submitted_at': '2026-12-01T12:00:00Z', 'started_at': None,
                'source_system': None, **changes}

    def test_same_exact_native_event_matches_across_different_database_ids(self):
        a, b = self.native(1), self.native(2)
        source, target = {'1': a}, {'2': b}
        self.assertEqual(event_aliases(source, target), {key(b, target): key(a, source)})

    def test_unknown_timestamp_is_not_evidence_of_same_attempt(self):
        self.assertEqual(event_aliases({'1': self.native(1, submitted_at=None)},
                                      {'2': self.native(2, submitted_at=None)}), {})

    def test_ambiguous_source_event_is_not_guessed(self):
        self.assertEqual(event_aliases({'1': self.native(1), '3': self.native(3)},
                                      {'2': self.native(2)}), {})

    def test_different_start_instant_is_not_silently_merged(self):
        self.assertEqual(event_aliases({'1': self.native(1)},
                                      {'2': self.native(2, started_at='2026-12-01T11:00:00Z')}), {})

    def test_free_recorded_time_replaces_matching_award_and_totals_reconcile(self):
        main = {'id': 1, 'kind': 'component', 'accepted': True, 'actual_seconds': 3600}
        free = {'id': 2, 'kind': 'component', 'accepted': True, 'actual_seconds': 900,
                'free_course_ref': 'FREE', 'free_component_ref': 'ACTIVITY'}
        capture = {'home': {'otjh': {'actual': 3.5, 'freeCourseActual': .25}}, 'evidence': {
            'canonical_overlay': [{'after': {'actual': 1}}],
            'metrics': [{'otjh': {'actual': 1}, 'contributions': [{'record': main, 'seconds': 3600}]}],
            'free_hours': [{'records': [main, free], 'native': [
                {'course': 'FREE', 'component': 'ACTIVITY', 'seconds': 1800}], 'combined_seconds': 900}]}}
        result = facts(capture, {'1': main, '2': free})
        self.assertEqual(result['free_native_seconds'], 0)
        self.assertEqual(result['adjustment_hours'], 2.5)
        self.assertEqual(result['total_hours'], 3.75)
        self.assertEqual(sum(result['contributions'].values()), 4500)

    def test_unreconciled_captured_sum_fails_closed(self):
        capture = {'home': {'otjh': {'actual': 1}}, 'evidence': {
            'canonical_overlay': [{'after': {'actual': 1}}],
            'metrics': [{'otjh': {'actual': 1}, 'contributions': []}]}}
        with self.assertRaisesRegex(ValueError, 'Base sum'):
            facts(capture, {})


if __name__ == '__main__':
    unittest.main()
