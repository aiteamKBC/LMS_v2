"""MCM target and follow-up contracts; no database or external services."""
from unittest import TestCase

from curriculum_api.review_management.domain.target_planning import legacy_target, validate_outcomes, validate_targets


class McmPlanningTests(TestCase):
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

    def test_native_target_uses_a_calendar_month_without_an_invented_day(self):
        target = {'id': 'goal-1', 'focus': 'Finish assignment',
                  'evidence': 'Submitted assignment', 'dueMonth': '2026-12'}
        self.assertEqual(validate_targets([target], require_complete=True), [{**target, 'dueAt': ''}])
        for month in ('0000-12', '2026-00', '2026-13', '2026-12-01'):
            with self.subTest(month=month), self.assertRaisesRegex(ValueError, 'target month'):
                validate_targets([{**target, 'dueMonth': month}])
        with self.assertRaisesRegex(ValueError, 'either a target month'):
            validate_targets([{**target, 'dueAt': '2026-12-15T09:00:00Z'}])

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
