"""Synthetic owner/attempt identity tests; never access a shared database."""
from copy import deepcopy
import json
from unittest.mock import Mock
from django.test import SimpleTestCase
from .signature_references import verified_references, resolve, reference_for_row


class SignatureReferenceTests(SimpleTestCase):
    def setUp(self):
        self.owner = {'id': 7, 'uuid': 'synthetic-owner'}
        self.record = {'id': 10, 'learner_id': 7, 'kind': 'quiz', 'quiz_ref': 'Q1',
            'module_ref': 'M1', 'submitted_at': '2026-11-02T12:00:00+00:00',
            'time_tracking_session_ref': 'quiz:attempt-1', 'actual_seconds': 600}
        self.target = {**self.record, 'id': 20}
        self.signature = {'id': 1, 'learner_id': 7, 'review_confirmed': True,
            'signature_data': json.dumps({'rows': [{'progress_id': 10, 'actual_hours': .25}]})}

    def verify(self, **kwargs):
        return verified_references(self.signature, self.owner, kwargs.get('owner', self.owner),
            [self.record], kwargs.get('records', [self.target]))

    def test_original_payload_and_differing_current_hours_remain_immutable(self):
        before = deepcopy((self.signature, self.record, self.target))
        refs = self.verify()
        self.assertEqual(refs[0]['canonical_progress_id'], 20)
        self.assertEqual(refs[0]['original_progress_id'], 10)
        self.assertEqual((self.signature, self.record, self.target), before)

    def test_owner_collision_ambiguous_attempt_and_missing_reference_fail_closed(self):
        for records in ([], [self.target, {**self.target, 'id': 21}],
                        [{**self.target, 'learner_id': 8}], [{**self.target, 'deleted_at': '2026-12-01'}],
                        [{**self.target, 'quiz_ref': 'Q2'}], [{**self.target, 'module_ref': 'M2'}]):
            with self.subTest(records=records), self.assertRaises(ValueError):
                self.verify(records=records)
        with self.assertRaises(ValueError):
            self.verify(owner={'id': 7, 'uuid': 'other-owner'})

    def test_sessionless_records_require_direct_id_and_matching_placement(self):
        self.record['time_tracking_session_ref'] = None
        self.target['time_tracking_session_ref'] = None
        with self.assertRaises(ValueError):
            self.verify()
        self.target['id'] = self.record['id']
        self.assertEqual(self.verify()[0]['canonical_progress_id'], 10)

    def test_resolver_scopes_both_signature_and_progress_owner(self):
        read = Mock(return_value=[{'canonical_progress_id': 20}])
        self.assertEqual(resolve(self.owner, 1, 10, read), 20)
        self.assertEqual(read.call_args.args[1], [1, 7, 10])
        self.assertIn('p.learner_id=s.learner_id', read.call_args.args[0])
        read.return_value = []
        with self.assertRaises(ValueError):
            resolve({'id': 8}, 1, 10, read)

    def test_historical_link_cannot_choose_between_different_canonical_records(self):
        read = Mock(side_effect=[[{'relation': 'present'}],
            [{'canonical_progress_id': 20}, {'canonical_progress_id': 21}]])
        self.assertIsNone(reference_for_row(self.owner, '2026-11', 111, read))
        self.assertEqual(read.call_args.args[1], [7, '2026-11', '111'])

    def test_two_signers_keep_individual_capture_values_and_same_reference(self):
        first = self.verify()
        original = self.signature['signature_data']
        self.signature = {**self.signature, 'id': 2,
            'signature_data': json.dumps({'rows': [{'progress_id': 10, 'actual_hours': .5}]})}
        second = self.verify()
        self.assertNotEqual(original, self.signature['signature_data'])
        self.assertNotEqual(first[0]['signature_id'], second[0]['signature_id'])
        self.assertEqual(first[0]['canonical_progress_id'], second[0]['canonical_progress_id'])
