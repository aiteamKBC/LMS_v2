import inspect
import json
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core.management.base import CommandError
from django.test import RequestFactory, SimpleTestCase

from curriculum_api import learner_assignments
from learner_api import active_users, learning_plan, module_shift
from learner_api.management.commands import assign_programme_plans, sync_learning_plans
from learner_api.training_plan_writes import TrainingPlanConflict


class CanonicalTrainingPlanWriterRoutingTests(SimpleTestCase):
    def test_active_curriculum_writers_do_not_read_legacy_plan_state(self):
        for writer in (learner_assignments._assign, learner_assignments._unassign):
            source = inspect.getsource(writer)
            self.assertIn("_canonical_plan_ids", source)
            self.assertIn("_write_canonical_selection", source)
            self.assertNotIn("stored_training_plan", source)
            self.assertNotIn("get_training_plan", source)
            self.assertNotIn("sync_learning_plan_mirror", source)

    def test_curriculum_module_assignment_appends_to_canonical_membership(self):
        learner = SimpleNamespace(pk=7)
        target = {"scope": "module", "moduleIds": ["M-NEW"]}
        with patch.object(learner_assignments, "_module_members", return_value=set()), patch.object(
            learner_assignments, "_canonical_plan_ids", return_value=["M-OLD"]
        ), patch.object(
            learner_assignments, "_write_canonical_selection", return_value=True
        ) as write:
            changed = learner_assignments._assign(learner, target, {}, {})
        self.assertTrue(changed)
        write.assert_called_once_with(
            learner,
            ["M-OLD", "M-NEW"],
            reason="curriculum-module-assignment",
        )

    def test_curriculum_removal_can_persist_an_explicit_empty_plan(self):
        learner = SimpleNamespace(pk=7)
        target = {"scope": "module", "moduleIds": ["M-ONLY"]}
        with patch.object(learner_assignments, "_module_members", return_value={"7"}), patch.object(
            learner_assignments, "_canonical_plan_ids", return_value=["M-ONLY"]
        ), patch.object(
            learner_assignments, "_write_canonical_selection", return_value=True
        ) as write:
            changed = learner_assignments._unassign(learner, target, {}, {})
        self.assertTrue(changed)
        write.assert_called_once_with(
            learner, [], reason="curriculum-module-removal"
        )

    def test_module_shift_reads_only_the_canonical_snapshot(self):
        learner = SimpleNamespace(pk=19)
        profile = SimpleNamespace(id=91)
        snapshot = SimpleNamespace(plan=({"moduleId": "M-CANONICAL"},))
        with patch.object(module_shift, "learner_profile_for_source", return_value=profile), patch.object(
            module_shift, "training_plan_snapshot", return_value=snapshot
        ) as read:
            plan = module_shift._base_plan(learner)
        self.assertEqual(plan, [{"moduleId": "M-CANONICAL"}])
        read.assert_called_once_with(91, using=learning_plan.TRAINING_PLAN_DATABASE)

    def test_canonical_selection_projects_only_after_reconciliation(self):
        learner = SimpleNamespace(pk=19)
        profile = SimpleNamespace(id=91)
        snapshot = SimpleNamespace(
            plan_version="v1", plan=({"moduleId": "M-OLD", "weeks": []},)
        )
        result = SimpleNamespace(
            plan_version="v2",
            plan=({"moduleId": "M-NEW", "weeks": []},),
        )
        events = []
        with patch.object(learning_plan, "_canonical_profile_for", return_value=profile), patch.object(
            learning_plan, "training_plan_snapshot", return_value=snapshot
        ), patch.object(
            learning_plan,
            "_requested_canonical_plan",
            return_value=[{"moduleId": "M-NEW", "weeks": []}],
        ), patch.object(
            learning_plan,
            "reconcile_training_plan",
            side_effect=lambda *args, **kwargs: events.append("canonical") or result,
        ) as reconcile, patch.object(
            learning_plan,
            "_compatibility_projection",
            side_effect=lambda plan: events.append("projection") or list(plan),
        ), patch.object(
            learning_plan, "_write_compatibility_projection", Mock()
        ) as compatibility, patch.object(
            learning_plan.transaction, "atomic"
        ) as atomic, patch.object(
            learning_plan.transaction, "on_commit"
        ):
            atomic.return_value.__enter__.return_value = None
            learning_plan.reconcile_canonical_module_selection(
                learner,
                ["M-NEW"],
                authorization=learning_plan.TrainingPlanAuthorization.for_staff(),
                expected_version="v1",
                reorder=True,
            )
        self.assertEqual(events, ["canonical", "projection"])
        reconcile.assert_called_once()
        self.assertEqual(reconcile.call_args.kwargs["expected_version"], "v1")
        compatibility.assert_called_once_with(learner, list(result.plan))


class CanonicalModuleRosterBatchTests(SimpleTestCase):
    module = {
        "moduleId": "M-NEW",
        "moduleTitle": "Synthetic",
        "programmeId": "P-1",
        "programmeName": "Programme",
        "groupName": "Group",
        "hours": 1,
        "startDate": "",
        "endDate": "",
    }

    def request(self):
        return RequestFactory().patch(
            "/learner_api/module-learners/M-NEW/",
            data=json.dumps({"learnerIds": ["1", "2"]}),
            content_type="application/json",
        )

    @staticmethod
    def learner(pk):
        return SimpleNamespace(
            pk=pk,
            id=pk,
            username=f"Learner {pk}",
            email=f"learner-{pk}@example.invalid",
            learner_type="commercial",
            programme="Programme",
            cohort="Cohort",
            group="Group",
            programme_status="Active",
        )

    def test_partial_bulk_failure_names_the_failed_learner(self):
        learners = [self.learner(1), self.learner(2)]
        success = SimpleNamespace(changed=True, plan=({"moduleId": "M-NEW"},))
        failure = TrainingPlanConflict("stale_plan_version", "Changed")
        with patch(
            "login.permissions.authenticate_request",
            return_value=SimpleNamespace(role="admin"),
        ), patch.object(learning_plan, "_all_modules", return_value=[self.module]), patch.object(
            learning_plan, "_picker_learners", return_value=learners
        ), patch.object(
            learning_plan,
            "_canonical_picker_plans",
            side_effect=[{1: [], 2: []}, {1: ["M-NEW"], 2: []}],
        ), patch.object(
            learning_plan,
            "reconcile_canonical_module_selection",
            side_effect=[(object(), success, []), failure],
        ), patch.object(learning_plan, "advance_learner"):
            response = learning_plan.canonical_module_learners(
                self.request(), "M-NEW"
            )
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload["changedCount"], 1)
        self.assertEqual(payload["failedIds"], ["2"])

    def test_total_bulk_failure_is_not_reported_as_success(self):
        learners = [self.learner(1), self.learner(2)]
        failure = TrainingPlanConflict("stale_plan_version", "Changed")
        with patch(
            "login.permissions.authenticate_request",
            return_value=SimpleNamespace(role="admin"),
        ), patch.object(learning_plan, "_all_modules", return_value=[self.module]), patch.object(
            learning_plan, "_picker_learners", return_value=learners
        ), patch.object(
            learning_plan, "_canonical_picker_plans", return_value={1: [], 2: []}
        ), patch.object(
            learning_plan,
            "reconcile_canonical_module_selection",
            side_effect=failure,
        ), patch.object(learning_plan, "advance_learner"):
            response = learning_plan.canonical_module_learners(
                self.request(), "M-NEW"
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(json.loads(response.content)["failedIds"], ["1", "2"])


class LegacyWriterClosureTests(SimpleTestCase):
    def test_active_profile_sync_never_reconstructs_plan_from_legacy_json(self):
        hydration = inspect.getsource(active_users.hydrate_source_training_plan)
        self.assertIn("raise ValidationError", hydration)
        self.assertNotIn("get_training_plan", hydration)
        self.assertNotIn(".save(", hydration)
        source = inspect.getsource(active_users.sync_active_user)
        self.assertNotIn("hydrate_source_training_plan", source)
        self.assertNotIn("replace_training_plan", source)

    def test_programme_plan_backfill_apply_is_retired_before_any_query(self):
        command = assign_programme_plans.Command(
            stdout=StringIO(), stderr=StringIO()
        )
        with patch.object(
            assign_programme_plans.EnrolmentUser.all_learners, "all"
        ) as learners, self.assertRaises(CommandError):
            command.handle(apply=True, programme=None)
        learners.assert_not_called()

    def test_sync_command_is_canonical_to_compatibility_only(self):
        source = inspect.getsource(sync_learning_plans.Command.handle)
        self.assertIn("training_plan_snapshot", source)
        self.assertIn("sync_learning_plan_mirror(source, strict=True)", source)
        self.assertNotIn("get_training_plan", source)

    def test_legacy_module_shift_writer_fails_closed(self):
        with self.assertRaises(TrainingPlanConflict) as caught:
            module_shift._save_shifted_plan(
                SimpleNamespace(), [], "MOD-A", "MOD-B"
            )
        self.assertEqual(caught.exception.code, "legacy_writer_retired")

