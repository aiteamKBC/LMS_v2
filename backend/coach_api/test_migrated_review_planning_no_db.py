"""Imported target planning contracts; no database or external service calls."""
from types import SimpleNamespace
from unittest import TestCase

from coach_api.migrated_review_planning import (
    legacy_targets, planning_fields, planning_response, store_planning, validate_planning,
)


MCM_FIELDS = [
    {'key': 'focus', 'title': 'Next Month Focus'},
    {'key': 'evidence', 'title': 'Expected Evidence Next Month'},
]
PR_FIELDS = [{'key': 'agreed', 'title': 'Agreed progress targets & actions from this review.'}]
TARGET = {'id': 'target-1', 'focus': 'Complete module', 'evidence': 'Portfolio entry',
          'dueAt': '2026-06-15T09:00:00Z'}


class MigratedReviewPlanningTests(TestCase):
    def test_all_imported_target_families_use_their_actual_template_questions(self):
        self.assertEqual(planning_fields([{'fields': MCM_FIELDS}], 'MCM'), tuple(MCM_FIELDS))
        for family in ('PR', 'PR_SKILLS_RADAR'):
            self.assertEqual(planning_fields([{'fields': PR_FIELDS}], family), (PR_FIELDS[0], None))
        self.assertIsNone(planning_fields([{'fields': PR_FIELDS}], 'PSP'))

    def test_previous_legacy_text_has_no_invented_deadline(self):
        self.assertEqual(legacy_targets([{'fields': PR_FIELDS}], {'agreed': 'Complete module'}, 'PR'), [{
            'id': 'legacy-next-target', 'focus': 'Complete module', 'evidence': '', 'dueAt': None,
        }])
        self.assertEqual(legacy_targets([{'fields': [
            {'label': 'Next Month Focus:', 'value': 'Complete module'},
            {'label': 'Expected Evidence Next Month:', 'value': 'Portfolio entry'},
        ]}], {}, 'MCM', historical=True)[0]['evidence'], 'Portfolio entry')

    def test_deadline_and_prior_outcome_are_validated_and_stored_without_losing_other_state(self):
        value = {'targets': [TARGET], 'previousOutcomes': {
            'previousInstanceId': 'prior-review', 'statuses': {'target-1': 'partial'},
        }}
        state = validate_planning(value, previous_id='prior-review', previous_targets=[TARGET], completing=True)
        overlay = SimpleNamespace(template_snapshot={'sections': [{'fields': PR_FIELDS}]},
                                  answers={}, meeting_intelligence={'summaryStatus': 'ready'})
        store_planning(overlay, state)
        self.assertEqual(overlay.meeting_intelligence['summaryStatus'], 'ready')
        self.assertEqual(planning_response(overlay, 'PR')['previousOutcomes'], {'target-1': 'partial'})
        with self.assertRaisesRegex(ValueError, 'previous review changed'):
            validate_planning(value, previous_id='other-review', previous_targets=[TARGET])
        with self.assertRaisesRegex(ValueError, 'Add a target'):
            validate_planning({'targets': []}, completing=True)
