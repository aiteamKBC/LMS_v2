"""MCM target and follow-up contracts; no database or external services."""
from unittest import TestCase

from curriculum_api.review_management.domain.target_planning import legacy_target, validate_outcomes, validate_targets


class McmPlanningTests(TestCase):
    def test_bounds_types_offsets_and_invalid_outcomes(self):
        target = {'id': 'one', 'focus': ' Action ', 'evidence': ' Evidence ', 'dueAt': '2026-07-01T10:00:00+01:00'}
        self.assertEqual(validate_targets([target])[0], {
            'id': 'one', 'focus': 'Action', 'evidence': 'Evidence', 'dueAt': '2026-07-01T09:00:00Z',
        })
        self.assertEqual(len(validate_targets([{**target, 'id': str(i)} for i in range(10)])), 10)
        bad_lists = [None, {}, 'text', [None], [{**target, 'id': '../other'}],
                     [{**target, 'focus': 'x' * 301}], [{**target, 'evidence': 5}],
                     [{**target, 'dueAt': '2026-07-01T10:00:00'}], [{**target, 'dueAt': 'invalid'}],
                     [{**target, 'id': str(i)} for i in range(11)]]
        for value in bad_lists:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_targets(value)
        for status in ([], {}, None, 1, 'unknown'):
            with self.subTest(status=status), self.assertRaises(ValueError):
                validate_outcomes({'previousInstanceId': 'previous', 'statuses': {'one': status}},
                                  previous_id='previous', target_ids=['one'])

    def test_draft_can_be_incomplete_but_completion_needs_all_target_parts(self):
        draft = [{'id': 'goal-1', 'focus': 'Finish assignment', 'evidence': '', 'dueAt': ''}]
        self.assertEqual(validate_targets(draft)[0]['dueAt'], '')
        with self.assertRaisesRegex(ValueError, 'Complete the focus'):
            validate_targets(draft, require_complete=True)
        with self.assertRaisesRegex(ValueError, 'valid UK deadline'):
            validate_targets([{**draft[0], 'dueLocal': '2026-03-29T01:30'}])
        complete = [{**draft[0], 'evidence': 'Submitted assignment', 'dueAt': '2026-06-15T09:00:00Z'}]
        self.assertEqual(validate_targets(complete, require_complete=True)[0]['dueAt'], '2026-06-15T09:00:00Z')
        with self.assertRaisesRegex(ValueError, 'unique ID'):
            validate_targets(complete * 2)

    def test_follow_up_cannot_change_a_different_review_or_target(self):
        value = {'previousInstanceId': 'mcm-1', 'statuses': {'goal-1': 'partial'}}
        self.assertEqual(validate_outcomes(value, previous_id='mcm-1', target_ids=['goal-1']), value)
        with self.assertRaisesRegex(ValueError, 'previous MCM changed'):
            validate_outcomes(value, previous_id='mcm-other', target_ids=['goal-1'])
        with self.assertRaisesRegex(ValueError, 'invalid'):
            validate_outcomes(value, previous_id='mcm-1', target_ids=['goal-other'])

    def test_old_free_text_is_readable_without_inventing_a_deadline(self):
        sections = [{'fields': [
            {'id': 'focus-field', 'title': 'Next Month Focus'},
            {'id': 'evidence-field', 'title': 'Expected Evidence Next Month'},
        ]}]
        answers = {'focus-field': {'answer': 'Complete unit 2'}, 'evidence-field': {'answer': 'Portfolio item'}}
        self.assertEqual(legacy_target(sections, answers, decode=lambda value: value), [{
            'id': 'legacy-next-month', 'focus': 'Complete unit 2',
            'evidence': 'Portfolio item', 'dueAt': None,
        }])
