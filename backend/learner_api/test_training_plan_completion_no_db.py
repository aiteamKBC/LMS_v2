"""Completion display must not expand ownership or mutate accepted history."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from .training_plan_completion import annotate_source_completion, project_source_completion


class TrainingPlanSourceCompletionTests(TestCase):
    def setUp(self):
        self.components = [dict(componentId='C1', moduleId='M1', type='reading'),
                           dict(componentId='C2', moduleId='M1', type='quiz', isQuiz=True)]
        self.definitions = [dict(component_id='C1', module_id='M1', source_course_ref='50', source_activity_id='material:10'),
                            dict(component_id='C2', module_id='M1', source_course_ref='50', source_activity_id='quiz:10')]
        self.records = [dict(id=1, completed=True, accepted=False, actual_seconds=0,
                             sources=[dict(source_system='old_lms', source_course_ref='50', source_activity_id='material:10')])]

    def project(self, definitions=None, records=None):
        return project_source_completion(self.components, self.records if records is None else records,
                                         self.definitions if definitions is None else definitions)

    def test_reading_completion_does_not_pass_same_number_quiz_or_award_hours(self):
        before = deepcopy((self.components, self.records, self.definitions))
        result = self.project()
        self.assertTrue(result[0]['sourceCompleted'])
        self.assertNotIn('sourceCompleted', result[1])
        self.assertEqual((self.components, self.records, self.definitions), before)

    def test_exact_quiz_status_is_recognized_without_fabricating_passed_attempt(self):
        record = dict(id=2, activity_status='passed', passed=None, accepted=False,
                      sources=[dict(source_system='old_lms', source_course_ref='50', source_activity_id='quiz:10')])
        result = self.project(records=[record])
        self.assertTrue(result[1]['sourceCompleted'])
        self.assertNotIn('sourceCompleted', result[0])
        self.assertIsNone(record['passed'])

    def test_wrong_course_and_wrong_module_cannot_credit_component(self):
        wrong_course = [{**d, 'source_course_ref': '51'} for d in self.definitions]
        wrong_module = [{**d, 'module_id': 'M2'} for d in self.definitions]
        for definitions in (wrong_course, wrong_module):
            self.assertFalse(any(c.get('sourceCompleted') for c in self.project(definitions)))

    def test_one_source_cannot_credit_two_component_copies(self):
        self.components.append(dict(componentId='C3', moduleId='M1', type='reading'))
        self.definitions.append({**self.definitions[0], 'component_id': 'C3'})
        self.assertFalse(any(c.get('sourceCompleted') for c in self.project()))

    def test_conflicting_sources_for_one_component_are_rejected(self):
        self.definitions.append({**self.definitions[0], 'source_course_ref': '51'})
        self.assertFalse(any(c.get('sourceCompleted') for c in self.project()))

    def test_hours_only_failed_and_unfinished_sources_do_not_complete(self):
        for record in ({**self.records[0], 'hours_only': True},
                       {**self.records[0], 'deleted_at': '2026-01-01T00:00:00Z'},
                       {**self.records[0], 'completed': False, 'activity_status': 'failed'},
                       {**self.records[0], 'completed': False, 'activity_status': 'reading_viewed'}):
            self.assertFalse(any(c.get('sourceCompleted') for c in self.project(records=[record])))

    def test_repeated_evidence_is_one_display_fact_and_titles_cannot_supply_mapping(self):
        result = self.project(records=self.records * 2)
        self.assertEqual(sum(bool(c.get('sourceCompleted')) for c in result), 1)
        self.assertFalse(any(c.get('sourceCompleted') for c in self.project(definitions=[])))

    def test_missing_owned_membership_keeps_native_components_and_skips_crosswalk(self):
        with patch('learner_api.training_plan_completion.canonical.owned_source_courses', return_value=[]) as memberships, \
             patch('learner_api.training_plan_completion.canonical.query') as query:
            result = annotate_source_completion({'id': 7}, self.components, self.records)
        self.assertIs(result, self.components)
        memberships.assert_called_once_with({'id': 7}, module_ids=['M1'])
        query.assert_not_called()

    def test_transferred_module_cannot_gain_credit_outside_its_frozen_policy(self):
        with patch('learner_api.training_plan_completion.canonical.owned_source_courses') as memberships:
            result = annotate_source_completion({'id': 7}, self.components, self.records, excluded_modules={'M1'})
        self.assertIs(result, self.components)
        memberships.assert_not_called()

    def test_imported_content_cannot_override_live_meeting_completion(self):
        for kind in ('live_session', 'live-session', 'recording_placeholder'):
            self.components[0]['type'] = kind
            self.assertFalse(any(c.get('sourceCompleted') for c in self.project()))
