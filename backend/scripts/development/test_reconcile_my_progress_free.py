"""Pure identity/lifecycle regressions; no database or application startup."""
from copy import deepcopy
import unittest

from reconcile_my_progress_free import desired, check_parents


def pair():
    source = dict(id=1, learner_id=10, component_ref='C1', free_course_ref='F1',
                  completed_at='2026-12-01T10:00:00+00:00', status='active', deleted_at=None)
    target = dict(source, id=2, learner_id=20, completed_at=None,
                  is_completed=False, activity_state='not_started')
    return {'source': {'uuid': 'shared', 'record': source},
            'target': {'uuid': 'shared', 'record': target}}


class FreeRepairTests(unittest.TestCase):
    def test_completion_preserves_local_primary_and_owner_identity(self):
        p = pair()
        before = deepcopy(p)
        value = desired(p)
        self.assertEqual((value['id'], value['learner_id']), (2, 20))
        self.assertTrue(value['is_completed'])
        self.assertEqual(value['completed_at'], p['source']['record']['completed_at'])
        self.assertEqual(p, before)

    def test_never_reactivates_dev_retirement(self):
        for field, value in [('status', 'inactive'), ('deleted_at', '2026-11-01')]:
            p = pair()
            p['target']['record'][field] = value
            with self.assertRaises(ValueError):
                desired(p)

    def test_rejects_cross_owner_or_course_or_component(self):
        for field in ('uuid', 'free_course_ref', 'component_ref'):
            p = pair()
            if field == 'uuid':
                p['target'][field] = 'different'
            else:
                p['target']['record'][field] = 'different'
            with self.assertRaises(ValueError):
                desired(p)

    def test_source_retirement_preserves_descriptive_completion_history(self):
        p = pair()
        p['target']['record'].update(is_completed=True, activity_state='completed')
        p['source']['record'].update(status='inactive', deleted_at='2026-12-02')
        result = desired(p)
        self.assertEqual(result['status'], 'inactive')
        self.assertEqual(result['deleted_at'], '2026-12-02')
        self.assertTrue(result['is_completed'])

    def test_missing_archived_unassigned_or_historical_parent_is_rejected(self):
        row = dict(id=1, assigned=True, historical=False,
                   component={'status': 'active'}, week={'status': 'active'}, course={'status': 'active'})
        check_parents([row], 1)
        cases = [dict(row, assigned=False), dict(row, historical=True), dict(row, course=None)]
        cases += [dict(row, **{key: {'deleted_at': '2026-12-01'}})
                  for key in ('component', 'week', 'course')]
        for case in cases:
            with self.assertRaises(ValueError):
                check_parents([case], 1)


if __name__ == '__main__':
    unittest.main()
