"""Agreeing a plan is the last thing a commercial learner waits for.

Their progression is date-driven: past their start date, with a plan assigned,
they are Active. The plan is normally the last of those to arrive — so the save
that assigns it has to re-run the check, or the learner sits in Delivery until
some unrelated edit happens to run it for them. See learner_progression.
"""
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase

from .learning_plan import canonical_learning_plan
from .training_plan_writes import TrainingPlanValidationError

CATALOGUE = [
    {
        "moduleId": "MOD-1",
        "moduleTitle": "Module 1",
        "groupName": "Aya Group",
        "programmeName": "Final Test",
        "hours": 7.0,
        "startDate": "",
        "endDate": "",
    },
]


def _learner():
    return SimpleNamespace(
        id=101,
        pk=101,
        username="Aya Aya Test",
        programme="Final Test",
        cohort="Final Cohort",
        group="Aya Group",
        programme_status="Delivery",
        learning_plan=None,
        save=Mock(),
    )


class PlanSaveAdvancesLearnerTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch('learner_api.free_course_catalogue.builder_free_courses', return_value=[]))
        self.enterContext(patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='admin')))

    def _patch(self, learner, body):
        request = RequestFactory().patch(
            "/learner_api/learning-plan/101/",
            data=json.dumps(body),
            content_type="application/json",
        )
        request.login_account = SimpleNamespace(role="admin")
        view = canonical_learning_plan
        while hasattr(view, "__wrapped__"):
            view = view.__wrapped__
        profile = SimpleNamespace(id=901)
        result = SimpleNamespace(plan=(), plan_version="v2")
        reconcile = (
            TrainingPlanValidationError("unknown_curriculum_assignment", "Unknown module")
            if any(item.get("moduleId") == "MOD-ELSEWHERE" for item in body.get("modules", []))
            else (profile, result, [])
        )
        with patch("learner_api.learner_progression.advance_learner") as advance, \
                patch("learner_api.learning_plan.EnrolmentUser") as model, \
                patch("learner_api.learning_plan._canonical_profile_for", return_value=profile), \
                patch("learner_api.learning_plan.reconcile_canonical_module_selection", side_effect=(
                    reconcile if isinstance(reconcile, Exception) else None
                ), return_value=(None if isinstance(reconcile, Exception) else reconcile)), \
                patch("learner_api.learning_plan._serialize", return_value={}):
            model.all_learners.using.return_value.get.return_value = learner
            response = view(request, 101)
        return response, advance

    def test_saving_a_normalized_plan_does_not_call_the_retired_progression_hook(self):
        learner = _learner()

        response, advance = self._patch(learner, {
            "modules": [{"moduleId": "MOD-1"}], "expectedPlanVersion": "v1",
        })

        self.assertEqual(response.status_code, 200)
        advance.assert_not_called()

    def test_a_rejected_save_does_not_advance_anyone(self):
        learner = _learner()

        response, advance = self._patch(learner, {
            "modules": [{"moduleId": "MOD-ELSEWHERE"}], "expectedPlanVersion": "v1",
        })

        self.assertEqual(response.status_code, 400)
        advance.assert_not_called()

    def test_reading_a_plan_advances_nobody(self):
        # A GET is not a change; progression runs on writes.
        learner = _learner()
        request = RequestFactory().get("/learner_api/learning-plan/101/")
        request.login_account = SimpleNamespace(role="admin")
        view = canonical_learning_plan
        while hasattr(view, "__wrapped__"):
            view = view.__wrapped__
        with patch("learner_api.learner_progression.advance_learner") as advance, \
                patch("learner_api.learning_plan.EnrolmentUser") as model, \
                patch("learner_api.learning_plan._canonical_profile_for", return_value=None), \
                patch("learner_api.learning_plan._serialize", return_value={}):
            model.all_learners.using.return_value.get.return_value = learner
            view(request, 101)

        advance.assert_not_called()
