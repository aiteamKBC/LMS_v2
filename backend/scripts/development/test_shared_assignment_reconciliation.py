"""Pure checks for false parity and trusted restoration lineage; no DB setup."""
import copy
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'docs/audits'))
from restore_submission_feedback import same_native_progress, digest
from audit_shared_assignments import compare


class NativeReceiptTests(unittest.TestCase):
    def setUp(self):
        self.source = {'id': 10, 'learner_id': 20, 'accepted': True, 'actual_seconds': None,
                       'component_ref': 'A', 'source_payload': {'attempt': 'original'}}
        self.target = {**self.source, 'id': 30, 'source_payload': {
            **self.source['source_payload'], 'production_native_restore': {
                'source_progress_id': 10, 'source_fingerprint': digest(self.source)}}}

    def test_exact_restore_receipt_preserves_identity(self):
        self.assertTrue(same_native_progress(self.source, self.target))

    def test_changed_hours_are_rejected(self):
        self.assertFalse(same_native_progress(self.source, {**self.target, 'actual_seconds': 3600}))

    def test_wrong_source_receipt_is_rejected(self):
        target = copy.deepcopy(self.target)
        target['source_payload']['production_native_restore']['source_progress_id'] = 11
        self.assertFalse(same_native_progress(self.source, target))

    def test_stale_fingerprint_is_rejected(self):
        self.assertFalse(same_native_progress({**self.source, 'accepted': False}, self.target))

    def test_receipt_cannot_mask_payload_changes(self):
        target = copy.deepcopy(self.target)
        target['source_payload']['attempt'] = 'different'
        self.assertFalse(same_native_progress(self.source, target))


class InventoryTests(unittest.TestCase):
    def snapshot(self, ids):
        return {'owners': [{'uuid': 'shared', 'id': 1}], 'submissions': [
            {'uuid': 'shared', 'record': {'id': key, 'field_hashes': {'status': 'accepted', 'coach_feedback': 'same'}}}
            for key in ids]}

    def test_equal_counts_with_different_identities_are_not_parity(self):
        learners, summary = compare(self.snapshot(['A']), self.snapshot(['B']))
        self.assertEqual(summary['learners_with_submission_differences'], 1)
        self.assertEqual(len(learners[0]['differences']), 2)

    def test_feedback_difference_is_reported_when_status_matches(self):
        a, b = self.snapshot(['A']), self.snapshot(['A'])
        b['submissions'][0]['record']['field_hashes']['coach_feedback'] = 'different'
        learners, _ = compare(a, b)
        self.assertEqual(learners[0]['differences'][0]['fields'], ['coach_feedback'])

    def test_duplicate_ownership_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, 'Ambiguous submission owner'):
            compare(self.snapshot(['A', 'A']), self.snapshot(['A']))


if __name__ == '__main__':
    unittest.main()
