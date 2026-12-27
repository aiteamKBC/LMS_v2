"""Synthetic original-signoff admission and exact-history preservation checks."""
from copy import deepcopy
import unittest
from restore_my_progress_month_closures import prepare, verify_preserved


def fixture(prefix='lms-monthly'):
    owner = dict(uuid='synthetic-owner', id=9, enrolment_id=7, aptem_id=42, programme_id='P', month='2026-10')
    sign = dict(id=1, learner_id=9, report_month='2026-10', signer_role='learner', review_confirmed=True,
                signed_at='2026-11-01T10:00:00Z', signature_data='original-bytes', signature_url='',
                snapshot_digest='original-digest', source_system='lms', source_ref=prefix+':synthetic',
                programme_key='lms:7:programme:P')
    reference = {'owners': [owner], 'signatures': [{'uuid': owner['uuid'], 'record': sign}], 'targets': []}
    current = {'owners': [deepcopy(owner)], 'signatures': [], 'targets': []}
    return reference, current, [{'uuid': owner['uuid'], 'month': owner['month']}]


class ClosureReferenceTests(unittest.TestCase):
    def test_approved_historical_mcm_keeps_original_and_current_programmes(self):
        a, b, scopes = fixture('lms-mcm-coach')
        b['owners'][0]['programme_id'] = 'CURRENT'
        before = deepcopy((a, b))
        with self.assertRaises(ValueError):
            prepare(a, b, scopes)
        plan = prepare(a, b, scopes, original_mcm_programme=True)
        self.assertEqual(plan[0]['owner']['programme_id'], 'CURRENT')
        self.assertEqual(plan[0]['signatures'][0]['programme_key'], 'lms:7:programme:P')
        self.assertFalse(plan[0]['native_monthly'])
        self.assertEqual(plan[0]['target_status'], 'open')
        self.assertEqual((a, b), before)

    def test_historical_programme_approval_does_not_relabel_monthly_signatures(self):
        a, b, scopes = fixture()
        b['owners'][0]['programme_id'] = 'CURRENT'
        with self.assertRaises(ValueError):
            prepare(a, b, scopes, original_mcm_programme=True)

    def test_historical_programme_still_requires_same_person_and_one_original_scope(self):
        for field, value in (('enrolment_id', 99), ('aptem_id', 99), ('programme_id', 'P')):
            a, b, scopes = fixture('lms-mcm-coach')
            b['owners'][0]['programme_id'] = 'CURRENT'
            b['owners'][0][field] = value
            with self.assertRaises(ValueError):
                prepare(a, b, scopes, original_mcm_programme=True)

    def test_exact_original_signoff_requires_an_empty_destination_and_keeps_bytes(self):
        a, b, scopes = fixture()
        before = deepcopy((a, b))
        plan = prepare(a, b, scopes)
        self.assertEqual(plan[0]['signatures'], [a['signatures'][0]['record']])
        self.assertEqual(plan[0]['target_status'], 'partially_signed')
        self.assertTrue(plan[0]['native_monthly'])
        self.assertEqual((a, b), before)
        b['signatures'] = deepcopy(a['signatures'])
        with self.assertRaises(ValueError):
            prepare(a, b, scopes)

    def test_mcm_history_does_not_claim_a_native_monthly_signature(self):
        a, b, scopes = fixture('lms-mcm')
        plan = prepare(a, b, scopes)
        self.assertFalse(plan[0]['native_monthly'])
        self.assertEqual(plan[0]['target_status'], 'open')
        self.assertEqual(plan[0]['signatures'][0]['source_ref'], 'lms-mcm:synthetic')

    def test_missing_review_or_original_capture_is_rejected(self):
        for field, value in (('review_confirmed', False), ('signed_at', None),
                             ('signature_data', ''), ('snapshot_digest', '')):
            a, b, scopes = fixture()
            a['signatures'][0]['record'][field] = value
            with self.assertRaises(ValueError):
                prepare(a, b, scopes)

    def test_wrong_programme_or_ambiguous_role_is_rejected(self):
        a, b, scopes = fixture()
        b['owners'][0]['programme_id'] = 'OTHER'
        with self.assertRaises(ValueError):
            prepare(a, b, scopes)
        a, b, scopes = fixture()
        a['signatures'].append(deepcopy(a['signatures'][0]))
        with self.assertRaises(ValueError):
            prepare(a, b, scopes)

    def test_original_signature_and_planned_hours_are_immutable(self):
        before = {'signatures': [{'id': 1, 'signature_data': 'unchanged'}],
                  'targets': [{'id': 2, 'target_hours': 10, 'month_status': 'open'}]}
        after = deepcopy(before)
        after['targets'][0]['month_status'] = 'partially_signed'
        verify_preserved(before, after, [2], [], {})
        after['signatures'][0]['signature_data'] = 'different'
        with self.assertRaises(ValueError):
            verify_preserved(before, after, [2], [], {})
        after = deepcopy(before)
        after['targets'][0]['target_hours'] = 20
        with self.assertRaises(ValueError):
            verify_preserved(before, after, [2], [], {})

    def test_missing_month_container_cannot_import_planned_hours(self):
        before = {'signatures': [], 'targets': []}
        after = {'signatures': [], 'targets': [{'id': 2, 'target_hours': None}]}
        verify_preserved(before, after, [2], [2], {})
        after['targets'][0]['target_hours'] = 0
        with self.assertRaises(ValueError):
            verify_preserved(before, after, [2], [2], {})


if __name__ == '__main__':
    unittest.main()
