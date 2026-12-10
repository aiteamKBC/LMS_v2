"""Imported target planning contracts; no database or external service calls."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from django.http import JsonResponse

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
    def test_imported_mcm_accepts_a_month_without_inventing_a_day_or_time(self):
        month_target = {'id': 'target-1', 'focus': 'Complete module',
                        'evidence': 'Portfolio entry', 'dueMonth': '2026-10'}
        state = validate_planning({'targets': [month_target]}, family='MCM', completing=True)
        self.assertEqual(state['targets'], [{**month_target, 'dueAt': ''}])
        overlay = SimpleNamespace(template_snapshot={'sections': [{'fields': MCM_FIELDS}]},
                                  answers={}, meeting_intelligence={})
        store_planning(overlay, state)
        self.assertEqual(planning_response(overlay, 'MCM')['targets'][0]['dueMonth'], '2026-10')

        for invalid in ('0000-10', '2026-00', '2026-13', '2026-10-01', 'October 2026'):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'target month'):
                validate_planning({'targets': [{**month_target, 'dueMonth': invalid}]}, family='MCM')
        with self.assertRaisesRegex(ValueError, 'target month'):
            validate_planning({'targets': [{**month_target, 'dueMonth': ''}]}, family='MCM', completing=True)
        with self.assertRaisesRegex(ValueError, 'either a target month'):
            validate_planning({'targets': [{**month_target, 'dueAt': TARGET['dueAt']}]}, family='MCM')

    def test_old_exact_deadlines_remain_and_imported_progress_reviews_accept_months(self):
        self.assertEqual(validate_planning({'targets': [TARGET]}, family='MCM', completing=True)['targets'], [TARGET])
        for family in ('PR', 'PR_SKILLS_RADAR'):
            month_target = {'id': 'target-1', 'focus': 'Complete module',
                            'evidence': 'Portfolio entry', 'dueMonth': '2026-10'}
            self.assertEqual(validate_planning({'targets': [month_target]}, family=family,
                                               completing=True)['targets'], [{**month_target, 'dueAt': ''}])

    def test_imported_review_endpoint_selects_month_validation_from_server_template(self):
        from coach_api.views import _validated_imported_review_planning

        overlay = SimpleNamespace(event_key='imported-review:synthetic', learner_profile_id=42,
                                  template_snapshot={'templateSource': {'family': 'MCM'},
                                                     'sections': [{'fields': MCM_FIELDS}]},
                                  meeting_intelligence={})
        payload = {'reviewPlanning': {'targets': [{'id': 'target-1', 'focus': 'Complete module',
                                                   'evidence': 'Portfolio entry', 'dueMonth': '2026-12'}]}}
        with patch('coach_api.migrated_previous.previous_review', return_value=JsonResponse({'available': False})):
            state = _validated_imported_review_planning(overlay, payload, 'coach@example.invalid', completing=True)
        self.assertEqual(state['targets'][0]['dueMonth'], '2026-12')
        self.assertEqual(state['targets'][0]['dueAt'], '')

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
