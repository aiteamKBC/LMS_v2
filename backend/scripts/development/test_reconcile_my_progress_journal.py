import unittest
from unittest.mock import patch
import reconcile_my_progress_journal as repair


class ScopeTests(unittest.TestCase):
    def graph(self):
        return {name: {'deleted_at': None, 'kind': 'reading'}
                for name in ('journal', 'progress', 'source')}

    def test_retired_sibling_cannot_be_reactivated(self):
        source, target = self.graph(), self.graph()
        target['journal']['deleted_at'] = '2026-01-01T00:00:00Z'
        self.assertEqual(repair.admission(source, target), 'retired_development_evidence_preserved')

    def test_assignment_is_owned_by_other_session(self):
        source, target = self.graph(), self.graph()
        source['progress']['component_type'] = 'assignment'
        self.assertEqual(repair.admission(source, target), 'assignment_owned_by_other_session')

    def test_existing_admission_failure_is_retained(self):
        with patch.object(repair, 'original_admission', return_value='payload_history'):
            self.assertEqual(repair.admission(self.graph(), self.graph()), 'payload_history')

    def test_reviewed_mode_rejects_unlisted_or_changed_graph(self):
        source, target = self.graph(), self.graph()
        source['journal']['id'] = target['journal']['id'] = 1
        with patch.object(repair, 'reviewed_graphs', {}):
            self.assertEqual(repair.admission(source, target), 'outside_exact_reviewed_reference')
        import copy
        saved = copy.deepcopy((source, target))
        target['progress']['actual_seconds'] = 10
        with patch.object(repair, 'reviewed_graphs', {1: saved}):
            self.assertEqual(repair.admission(source, target), 'outside_exact_reviewed_reference')


if __name__ == '__main__':
    unittest.main()
