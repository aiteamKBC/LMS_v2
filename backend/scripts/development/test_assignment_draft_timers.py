import copy
import unittest

from restore_assignment_draft_timers import verified_target


class DraftTimerGuards(unittest.TestCase):
    def setUp(self):
        self.target = {'uuid': 'synthetic-owner', 'row': {
            'id': 'synthetic-submission', 'status': 'draft', 'activity_type': 'assignment',
            'learner_id': 42, 'plan_component_id': 100, 'progress_entry_id': None,
            'submitted_at': '2026-12-01T10:00:00+00:00',
            'full_submission': {'assignmentElapsedSeconds': 10, 'assignmentAnswer': 'Synthetic answer'},
        }}
        self.source = copy.deepcopy(self.target)
        self.source['row'].update(learner_id=99, plan_component_id=None, submitted_at='2026-12-01T10:01:00+00:00')
        self.source['row']['full_submission']['assignmentElapsedSeconds'] = 20

    def test_monotonic_timer_retains_canonical_relationships(self):
        result = verified_target(self.source, self.target)
        self.assertEqual(result['learner_id'], 42)
        self.assertEqual(result['plan_component_id'], 100)
        self.assertEqual(result['full_submission']['assignmentAnswer'], 'Synthetic answer')
        self.assertEqual(result['full_submission']['assignmentElapsedSeconds'], 20)

    def test_changed_answer_is_not_a_timer_repair(self):
        self.source['row']['full_submission']['assignmentAnswer'] = 'Different answer'
        with self.assertRaises(ValueError):
            verified_target(self.source, self.target)

    def test_timer_cannot_regress_or_use_boolean(self):
        for value in (0, 10, True, '20'):
            with self.subTest(value=value):
                self.source['row']['full_submission']['assignmentElapsedSeconds'] = value
                with self.assertRaises(ValueError):
                    verified_target(self.source, self.target)

    def test_older_source_save_is_rejected(self):
        self.source['row']['submitted_at'] = '2026-11-01T10:00:00+00:00'
        with self.assertRaises(ValueError):
            verified_target(self.source, self.target)

    def test_different_owner_is_rejected(self):
        self.source['uuid'] = 'another-owner'
        with self.assertRaises(ValueError):
            verified_target(self.source, self.target)

    def test_reviewed_or_linked_work_is_rejected(self):
        for key, value in [('status', 'accepted'), ('progress_entry_id', 1), ('reviewed_by', 'synthetic-reviewer')]:
            with self.subTest(field=key):
                target = copy.deepcopy(self.target)
                target['row'][key] = value
                with self.assertRaises(ValueError):
                    verified_target(self.source, target)


if __name__ == '__main__':
    unittest.main()
