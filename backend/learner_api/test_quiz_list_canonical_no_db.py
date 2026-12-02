from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from learner_api import learner_detail, learner_quizzes


class QuizListCanonicalAssignmentTests(SimpleTestCase):
    def test_quiz_list_uses_current_canonical_assignments_not_registration_plan(self):
        source = SimpleNamespace(pk=101, username='Learner', programme='P', cohort='C',
                                 learning_plan=[{'moduleId': 'STALE'}])
        canonical = [{'moduleId': 'CURRENT', 'weeks': []}]
        profile = SimpleNamespace(id=9, enrolment_id=101)
        def install(value, owner):
            self.assertIs(owner, profile)
            value._canonical_training_plan = canonical
        with patch.object(learner_quizzes, 'learner_profile_for_source', return_value=profile), patch.object(
            learner_quizzes, 'install_canonical_training_plan_module_ids', side_effect=install
        ), patch.object(learner_detail, '_resolve_from_master', return_value=([], [], [])) as resolve, patch.object(
            learner_detail, '_append_week_quizzes', return_value=([], [])
        ), patch.object(learner_quizzes, '_progress', return_value=([], [], [])), patch.object(
            learner_quizzes, 'retain_imported_quiz_progress'
        ), patch.object(learner_quizzes, 'retain_quiz_progress'):
            learner_quizzes.read_quiz_list(source, 101)
        self.assertEqual(resolve.call_args.kwargs['assigned_modules'], canonical)
        self.assertEqual(source.learning_plan, [{'moduleId': 'STALE'}])
