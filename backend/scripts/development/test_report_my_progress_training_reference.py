import unittest
from copy import deepcopy
from report_my_progress_training_reference import free_reference_keys, duplicate_live_credit_hours, free_subject_reference_keys


class FreeReferenceIdentityTests(unittest.TestCase):
    def test_subject_free_requires_exact_uuid_and_timing(self):
        key = ('record','subject:timing:1:quiz:2','quiz')
        timing = {'version':1,'verifiedSeconds':60}
        source = {'records':{key:[{'source_payload':{'subject_attempt_id':'attempt-a','studyTime':timing}}]}}
        capture = {'evidence':{'free_subject_attempts':[{'id':'attempt-a','free_component_ref':'free-a','study_time':timing}]}}
        self.assertEqual(free_subject_reference_keys(source,capture),{key})
        capture['evidence']['free_subject_attempts'][0]['study_time']={'version':1,'verifiedSeconds':61}
        self.assertFalse(free_subject_reference_keys(source,capture))
        capture['evidence']['free_subject_attempts'][0].update(id='attempt-b',study_time=timing)
        self.assertFalse(free_subject_reference_keys(source,capture))

    def test_retired_predecessor_does_not_obscure_one_active_source_lineage(self):
        active = dict(id=1, source_system='old_lms', source_activity_id='reading:8', deleted_at=None)
        retired = {**active, 'id': 2, 'deleted_at': '2026-01-01'}
        target = {**active, 'id': 9, 'free': True}
        free, ambiguous = free_reference_keys({'1': active, '2': retired}, {'9': target})
        self.assertEqual(free, {('source', 'old_lms', 'reading:8', '')})
        self.assertFalse(ambiguous)

    def test_two_active_source_candidates_remain_ambiguous(self):
        active = dict(id=1, source_system='old_lms', source_activity_id='reading:8', deleted_at=None)
        free, ambiguous = free_reference_keys({'1': active, '2': {**active, 'id': 2}},
                                             {'9': {**active, 'id': 9, 'free': True}})
        self.assertFalse(free)
        self.assertEqual(ambiguous, {('source', 'old_lms', 'reading:8', '')})

    def test_exact_source_lineage_is_excluded_independently_of_physical_id(self):
        a = {'id': 1, 'source_system': 'old_lms', 'source_activity_id': 'reading:8'}
        b = {**a, 'id': 9, 'free': True}
        keys, ambiguous = free_reference_keys({'1': a}, {'9': b})
        self.assertEqual(keys, {('source', 'old_lms', 'reading:8', '')})
        self.assertFalse(ambiguous)

    def test_same_numeric_native_id_does_not_prove_same_free_event(self):
        a = dict(id=1, kind='component', component_ref='TRAIN', submitted_at='2026-11-01')
        b = {**a, 'component_ref': 'FREE', 'free': True}
        keys, ambiguous = free_reference_keys({'1': a}, {'1': b})
        self.assertFalse(keys)
        self.assertTrue(ambiguous)

    def test_unique_native_event_can_have_a_different_database_id(self):
        a = dict(id=1, kind='component', component_ref='FREE', submitted_at='2026-11-01')
        b = {**a, 'id': 9, 'free': True}
        keys, ambiguous = free_reference_keys({'1': a}, {'9': b})
        self.assertEqual(keys, {('record', '1', 'component')})
        self.assertFalse(ambiguous)

    def test_training_and_missing_source_records_are_not_removed(self):
        a = {'id': 1, 'source_system': 'old_lms', 'source_activity_id': 'reading:8'}
        b = {**a, 'id': 9, 'source_activity_id': 'reading:9', 'free': True}
        keys, ambiguous = free_reference_keys({'1': a}, {'1': {**a, 'free': False}, '9': b})
        self.assertFalse(keys)
        self.assertFalse(ambiguous)


class DuplicateOccurrenceReferenceTests(unittest.TestCase):
    def fixture(self):
        record = dict(id=1, attendance_occurrence_id='occurrence', module_ref=None,
                      component_ref=None, accepted=True, actual_seconds=9000)
        credit = dict(componentId='card', moduleId='module', occurrenceId='occurrence', hours=2.5)
        capture = {'evidence': {'supplements': [dict(
            before={'module': {'hours': {'actual': 2.5}}},
            after={'module': {'hours': {'actual': 5}}}, records=[record], credits=[credit])]}}
        source = dict(adjustment_hours=2.5, records={'entry': [deepcopy(record)]}, contributions={'entry': 9000})
        return capture, source

    def test_exact_occurrence_already_in_base_is_excluded_once(self):
        capture, source = self.fixture()
        self.assertEqual(duplicate_live_credit_hours(capture, source), 2.5)
        credit = capture['evidence']['supplements'][0]['credits'][0]
        capture['evidence']['supplements'][0]['credits'].append(deepcopy(credit))
        self.assertEqual(duplicate_live_credit_hours(capture, source), 2.5)

    def test_different_or_uncredited_occurrence_is_not_removed(self):
        for mutation in ('identity', 'seconds', 'module', 'frozen', 'delta'):
            with self.subTest(mutation=mutation):
                capture, source = self.fixture()
                part = capture['evidence']['supplements'][0]
                if mutation == 'identity': source['records']['entry'][0]['attendance_occurrence_id'] = 'different'
                if mutation == 'seconds': source['contributions']['entry'] = 0
                if mutation == 'module': part['records'][0]['module_ref'] = 'module'
                if mutation == 'frozen': part['credits'][0]['otjhFrozen'] = True
                if mutation == 'delta': part['after']['module']['hours']['actual'] = 7.5
                self.assertEqual(duplicate_live_credit_hours(capture, source), 0)

    def test_zero_and_negative_adjustments_are_never_normalized(self):
        for value in (0, -2.5):
            capture, source = self.fixture()
            source['adjustment_hours'] = value
            self.assertEqual(duplicate_live_credit_hours(capture, source), 0)


if __name__ == '__main__':
    unittest.main()
