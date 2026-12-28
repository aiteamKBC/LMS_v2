from copy import deepcopy
import unittest
from reconcile_my_progress_reflection_hours import admissible


def proof():
    native = {'id': 1, 'kind': 'quiz', 'quiz_ref': '7', 'accepted': True,
              'component_link_source': 'quiz_ref',
              'submitted_at': '2026-11-01T10:00:00.300000+00:00', 'verified_seconds': 600}
    submission = {'id': 'synthetic-reflection', 'activity_type': 'quiz', 'quiz_id': 7,
                  'status': 'accepted', 'actual_time_hours': '1', 'progress_entry_id': None,
                  'submitted_at': '2026-11-01T10:00:00+00:00',
                  'full_submission': {'reflectionTimeEdited': False}}
    source = {'uuid': 'synthetic-owner', 'native': native, 'submission': submission, 'generated': []}
    target = deepcopy(source)
    target['native']['id'] = 9
    target['submission']['progress_entry_id'] = 10
    target['generated'] = [{'id': 10, 'source_system': 'reflection_submission',
                            'source_activity_id': submission['id'], 'kind': 'reflection',
                            'accepted': True, 'actual_seconds': 3600, 'actual_basis': 'reflection:coach_review'}]
    return source, target


class DuplicateReflectionHoursTests(unittest.TestCase):
    def test_same_original_event_with_restored_native_id_can_be_reconciled(self):
        self.assertTrue(admissible(*proof()))

    def test_independent_or_edited_review_is_not_a_duplicate(self):
        for mode in ('time_edit', 'different_attempt', 'owner', 'assignment', 'source_already_counted', 'free'):
            a, b = proof()
            if mode == 'time_edit': b['submission']['full_submission']['reflectionTimeEdited'] = True
            if mode == 'different_attempt': b['native']['submitted_at'] = '2026-11-01T11:00:00+00:00'
            if mode == 'owner': b['uuid'] = 'other-owner'
            if mode == 'assignment': a['submission']['activity_type'] = b['submission']['activity_type'] = 'assignment'
            if mode == 'source_already_counted': a['generated'] = deepcopy(b['generated'])
            if mode == 'free': b['generated'][0]['free_course_ref'] = 'free-course'
            self.assertFalse(admissible(a, b), mode)

    def test_no_unverified_time_or_ambiguous_generated_record(self):
        a, b = proof()
        a['native']['verified_seconds'] = b['native']['verified_seconds'] = 0
        self.assertFalse(admissible(a, b))

    def test_native_time_must_already_have_a_valid_hour_authority(self):
        for values in ({'component_link_source': 'unresolved'}, {'actual_seconds': 0}, {'component_type': 'assignment'}):
            a, b = proof()
            a['native'].update(values); b['native'].update(values)
            self.assertFalse(admissible(a, b))
        a, b = proof()
        b['generated'].append(deepcopy(b['generated'][0]))
        self.assertFalse(admissible(a, b))


if __name__ == '__main__':
    unittest.main()
