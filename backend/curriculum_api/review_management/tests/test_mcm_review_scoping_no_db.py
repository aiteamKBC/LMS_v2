"""Read-only previous MCM linkage without a database or external services."""
import os
from unittest import TestCase
from unittest.mock import patch


class McmPreviousReviewScopingTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if os.environ.get('DJANGO_USE_SQLITE') != 'true':
            raise RuntimeError('This test requires the verified local SQLite configuration.')
        os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
        import django
        django.setup()

    def test_only_immediately_previous_review_for_same_learner_and_coach_is_read(self):
        from curriculum_api.review_management.application import instance_planning as review_instances
        from curriculum_api.review_management.domain.target_planning import TARGETS_KEY

        current = {'review_template_id': 'template-1', 'learner_id': 7,
                   'occurrence_number': 2, 'coach_email': 'coach@example.test'}
        previous = {'id': 'mcm-1', 'status': 'completed', 'coach_email': 'COACH@example.test'}
        target = {'id': 'goal-1', 'focus': 'Complete module', 'evidence': 'Portfolio',
                  'dueAt': '2026-06-15T09:00:00Z'}
        with patch.object(review_instances, 'find_review_instance', return_value=previous) as find, \
             patch.object(review_instances, 'get_review_instance_answers',
                          return_value={TARGETS_KEY: {'answer': [target]}}):
            previous_id, targets = review_instances._mcm_previous_targets(current)
        find.assert_called_once_with('template-1', 7, 1)
        self.assertEqual(previous_id, 'mcm-1')
        self.assertEqual(targets[0]['focus'], 'Complete module')

        with patch.object(review_instances, 'find_review_instance',
                          return_value={**previous, 'coach_email': 'another@example.test'}), \
             patch.object(review_instances, 'get_review_instance_answers') as get_answers:
            self.assertEqual(review_instances._mcm_previous_targets(current), (None, []))
        get_answers.assert_not_called()

    def test_previous_native_target_keeps_its_month_for_the_next_review(self):
        from curriculum_api.review_management.application import instance_planning as review_instances
        from curriculum_api.review_management.domain.target_planning import TARGETS_KEY

        current = {'review_template_id': 'template-1', 'learner_id': 7,
                   'occurrence_number': 2, 'coach_email': 'coach@example.test'}
        previous = {'id': 'mcm-1', 'status': 'completed', 'coach_email': 'coach@example.test'}
        target = {'id': 'goal-1', 'focus': 'Complete module', 'evidence': 'Portfolio',
                  'dueAt': '', 'dueMonth': '2026-12'}
        with patch.object(review_instances, 'find_review_instance', return_value=previous), \
             patch.object(review_instances, 'get_review_instance_answers',
                          return_value={TARGETS_KEY: {'answer': [target]}}):
            self.assertEqual(review_instances._mcm_previous_targets(current), ('mcm-1', [target]))
