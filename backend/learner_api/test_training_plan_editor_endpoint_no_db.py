import inspect
import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.urls import resolve

from learner_api import learning_plan
from learner_api.training_plan_writes import empty_training_plan_version


MODULE = {
    "moduleId": "M-GROUP",
    "moduleTitle": "Group suggestion",
    "groupName": "Group A",
    "programmeId": "P-1",
    "programmeName": "Programme",
    "hours": 10.0,
    "startDate": "",
    "endDate": "",
    "learnerRosterMode": "inherited",
    "isFreeCourse": False,
}


class CanonicalTrainingPlanEditorNoDatabaseTests(SimpleTestCase):
    def learner(self, kind="apprenticeship"):
        return SimpleNamespace(
            id=101,
            pk=101,
            username="Synthetic learner",
            programme="Programme",
            cohort="Cohort",
            group="Group A",
            programme_status="Active",
            learner_type=kind,
        )

    @patch("learner_api.free_course_catalogue.builder_free_courses", return_value=[])
    @patch("learner_api.learning_plan.placement_payload", return_value={})
    @patch("learner_api.learning_plan._canonical_free_course_assignment_version", return_value="free-v1")
    @patch("learner_api.learning_plan._canonical_free_course_assignments", return_value=[])
    @patch("learner_api.learning_plan._canonical_free_course_assignment_ids", return_value=[])
    @patch("learner_api.learning_plan._meetings", return_value=([], ""))
    @patch("learner_api.learning_plan._all_modules", return_value=[MODULE])
    @patch("learner_api.learning_plan._modules_by_id", return_value={})
    @patch("learner_api.learning_plan.learner_group_module_ids", return_value=["M-GROUP"])
    @patch("learner_api.learning_plan.learner_programme_modules", return_value=[MODULE])
    def test_get_shape_does_not_implicitly_insert_group_or_aptem_modules(self, *mocks):
        payload = learning_plan._serialize(
            self.learner(),
            canonical_plan=(),
            plan_version=empty_training_plan_version(),
        )

        self.assertEqual(payload["plan"], [])
        self.assertEqual(payload["preset"], [MODULE])
        self.assertFalse(payload["saved"])
        self.assertEqual(payload["inheritedCount"], 0)
        self.assertEqual(payload["planVersion"], empty_training_plan_version())

    def test_save_changes_only_canonical_plan_and_returns_new_version(self):
        manager = MagicMock()
        manager.using.return_value.get.return_value = self.learner()
        tree = [{'moduleId': 'M-1', 'weeks': []}]
        result = SimpleNamespace(plan=tree, plan_version='new-version')
        request = SimpleNamespace(method='PATCH', login_account=SimpleNamespace(role='staff'),
                                  body=json.dumps({'modules': ['M-1'], 'expectedPlanVersion': 'old-version'}).encode())
        with patch.object(learning_plan.EnrolmentUser, 'all_learners', manager), patch.object(
            learning_plan, '_canonical_profile_for', return_value=SimpleNamespace(id=9)
        ), patch.object(learning_plan, '_canonical_tree_for_modules', return_value=tree), patch.object(
            learning_plan, 'reconcile_training_plan', return_value=result
        ) as reconcile, patch.object(learning_plan, '_serialize', return_value={'planVersion': 'new-version'}), patch.object(
            learning_plan.transaction, 'atomic', return_value=nullcontext()
        ), patch.object(learning_plan.transaction, 'on_commit'):
            response = inspect.unwrap(learning_plan.canonical_learning_plan)(request, 101)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['planVersion'], 'new-version')
        self.assertEqual(reconcile.call_args.kwargs['expected_version'], 'old-version')
        manager.using.return_value.filter.assert_not_called()

    def test_canonical_candidate_has_no_destructive_mirror_or_progression_call(self):
        source = inspect.getsource(learning_plan.canonical_learning_plan)
        self.assertIn("reconcile_training_plan(", source)
        self.assertIn("expected_version=editor_request.expected_plan_version", source)
        self.assertNotIn("sync_learning_plan_mirror(", source)
        self.assertNotIn("advance_learner(", source)
        self.assertNotIn("stored_training_plan(", source)

    def test_canonical_writer_is_the_active_route(self):
        active = resolve("/learner_api/learning-plan/101/").func
        self.assertIs(active, learning_plan.canonical_learning_plan)
        self.assertIsNot(active, learning_plan.learning_plan)

