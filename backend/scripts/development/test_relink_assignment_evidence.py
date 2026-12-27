"""Safety checks for restoring evidence lineage, with synthetic data only."""
import copy
import unittest
from unittest.mock import patch

import relink_assignment_evidence as repair


class Result(list):
    def fetchall(self):
        return list(self)


class Database:
    def __init__(self, responses):
        self.responses = iter(responses)

    def execute(self, *_):
        return Result(next(self.responses))


class EvidenceLineageSafetyTests(unittest.TestCase):
    def setUp(self):
        self.source = {'id': 'evidence-A', 'component_ref': 'component-A',
                       'section_ref': 'component-A', 'blob_name': 'original-blob',
                       'progress_entry_id': 10}
        self.target = dict(self.source, component_ref=None, progress_entry_id=20,
                           learner_profile_id=7, plan_component_id=None)
        self.owner = {'id': 7, 'uuid': 'owner-A'}
        self.plan = {'id': 30, 'learner_id': 7, 'component': 'component-A'}

    def prepare(self, owners=None, plans=None, progress_owner=7):
        p = Database([[{'record': self.source, 'uuid': 'owner-A'}],
                      [{'id': 10, 'uuid': 'owner-A'}]])
        d = Database([owners if owners is not None else [self.owner],
                      plans if plans is not None else [self.plan],
                      [{'id': 20, 'learner_id': progress_owner}]])
        with patch.object(repair, 'evidence', return_value={'evidence-A': self.target}):
            return repair.prepare(p, d, ['evidence-A'])

    def test_restoration_preserves_canonical_progress_and_file_identity(self):
        before = copy.deepcopy(self.target)
        row = self.prepare()[0]
        self.assertEqual(row['after'], dict(before, component_ref='component-A', plan_component_id=30))
        self.assertEqual(self.target, before)

    def test_cross_learner_owner_or_progress_is_rejected(self):
        with self.assertRaises(RuntimeError):
            self.prepare(owners=[dict(self.owner, id=8)])
        with self.assertRaises(RuntimeError):
            self.prepare(progress_owner=8)

    def test_missing_or_ambiguous_plan_is_rejected(self):
        for plans in ([], [self.plan, dict(self.plan, id=31)]):
            with self.subTest(plans=plans), self.assertRaises(RuntimeError):
                self.prepare(plans=plans)

    def test_changed_blob_and_nonnull_reference_are_not_overwritten(self):
        self.target['blob_name'] = 'different-blob'
        with self.assertRaises(RuntimeError):
            self.prepare()
        self.target['blob_name'] = 'original-blob'
        self.target['component_ref'] = 'different-component'
        with self.assertRaises(RuntimeError):
            self.prepare()


if __name__ == '__main__':
    unittest.main()
