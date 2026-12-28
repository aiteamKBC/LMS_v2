import copy
import unittest
from report_my_progress_reconciliation import compare


class ComparisonTests(unittest.TestCase):
    def capture(self):
        return {'status': 'projected', 'home': {'otjh': {'actual': 10, 'freeCourseActual': 0,
                'submitted': 0, 'planned': 100}}, 'diagnostic': {'module_counts': [
                    {'id': 'current:synthetic', 'total': 4, 'completed': 2}]},
                'captured_at': '2026-12-26T00:00:00Z', 'run_label': 'synthetic',
                'source_fingerprint': 'synthetic'}

    def test_split_hours_compared_as_total_and_planned_preserved(self):
        a, b = self.capture(), self.capture()
        b['home']['otjh'].update(actual=7, freeCourseActual=3, planned=200)
        result = compare(a, b)
        self.assertTrue(result['total_completed_match'])
        self.assertEqual(result['development_planned_retained'], 200)

    def test_missing_free_hours_does_not_fabricate_zero(self):
        a, b = self.capture(), self.capture()
        del b['home']['otjh']['freeCourseActual']
        self.assertFalse(compare(a, b)['total_completed_match'])

    def test_removed_module_is_reported_without_mutating_evidence(self):
        a, b = self.capture(), self.capture()
        a['diagnostic']['module_counts'].append({'id': 'current:removed', 'total': 3, 'completed': 1})
        before = copy.deepcopy((a, b))
        result = compare(a, b)
        self.assertEqual(result['source_only_modules'], ['current:removed'])
        self.assertEqual((a, b), before)

    def test_duplicate_modules_block_comparison(self):
        a, b = self.capture(), self.capture()
        b['diagnostic']['module_counts'] *= 2
        self.assertEqual(compare(a, b)['state'], 'missing_or_duplicate_module_evidence')

    def test_unavailable_counters_are_not_certified_equal(self):
        result = compare(self.capture(), self.capture())
        self.assertFalse(result['assignments_match'])
        self.assertFalse(result['unused_home_lecture_aggregate_match'])


if __name__ == '__main__':
    unittest.main()
