"""Group membership changes reaching a plan that was already agreed.

A saved plan used to be a closed list: adding a module to the group taught
every *unsaved* learner (they are shown the preset live) and no saved one, so
the same group could be taught two different module sets depending on whether
anyone had opened the modal. These cover the rule that closes that gap and,
just as importantly, the two things it must not do.

The rule is additive. A module the group gained joins the plan; a module the
group *lost* stays on it, because a plan records what was agreed and may carry
progress -- dropping it is the deliberate per-learner act the modal confirms.
An emptied plan stays empty, since emptying one is how staff say this learner
is taught none of their group's modules.
"""
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase

from .learning_plan import _effective_plan_ids, _module_payload, effective_training_plan, learning_plan

MODULE_ROWS = [
    {
        "module_catalogue_id": "MOD-1", "title": "Agreed module", "group_name": "G1",
        "programme_name": "MBA", "total_otjh": 7, "start_date": None, "end_date": None,
    },
    {
        "module_catalogue_id": "MOD-2", "title": "Added to the group later", "group_name": "G1",
        "programme_name": "MBA", "total_otjh": 5, "start_date": None, "end_date": None,
    },
]


def _learner(plan=None):
    return SimpleNamespace(
        id=19, pk=19, username="Learner", programme="MBA", cohort="C1", group="G1",
        programme_id="PROG-MBA", cohort_id="COH-C1", group_id="GROUP-G1",
        programme_status="Delivery", learning_plan=plan, training_plan=None, free_courses=[], save=Mock(),
    )


class GroupSyncTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch('learner_api.free_course_catalogue.builder_free_courses', return_value=[]))
        self.enterContext(
            patch("login.permissions.authenticate_request", return_value=SimpleNamespace(role="admin")),
        )
        self.enterContext(patch("learner_api.learning_plan._meetings", return_value=([], "")))

    def _get(self, learner, preset):
        catalogue = [_module_payload(row) for row in MODULE_ROWS]
        request = RequestFactory().get("/learner_api/learning-plan/19/")
        profile = SimpleNamespace(id=55, enrolment_id=learner.pk)
        snapshot = SimpleNamespace(plan=tuple(learner.learning_plan or ()), plan_version="plan-v1")
        with patch("learner_api.learning_plan.EnrolmentUser") as model, \
                patch("learner_api.learning_plan._canonical_profile_for", return_value=profile), \
                patch("learner_api.learning_plan.training_plan_snapshot", return_value=snapshot), \
                patch("learner_api.learning_plan.learner_programme_modules", return_value=catalogue), \
                patch("learner_api.learning_plan._all_modules", return_value=catalogue), \
                patch("learner_api.learning_plan._modules_by_id",
                      side_effect=lambda ids, catalogue=catalogue, **kwargs: {m["moduleId"]: m for m in catalogue if m["moduleId"] in set(ids)}), \
                patch("learner_api.learning_plan.learner_group_module_ids", return_value=preset), \
                patch("learner_api.learning_plan._canonical_free_course_assignment_ids", return_value=[]):
            model.all_learners.defer.return_value.get.return_value = learner
            model.all_learners.using.return_value.defer.return_value.get.return_value = learner
            response = learning_plan(request, 19)
        return json.loads(response.content)

    def test_a_module_added_to_the_group_does_not_broaden_canonical_ownership(self):
        body = self._get(_learner([{"moduleId": "MOD-1"}]), ["MOD-1", "MOD-2"])

        self.assertEqual([m["moduleId"] for m in body["plan"]], ["MOD-1"])
        self.assertEqual(body["inheritedCount"], 0)

    def test_the_inherited_module_counts_towards_the_hours_being_agreed(self):
        body = self._get(_learner([{"moduleId": "MOD-1"}]), ["MOD-1", "MOD-2"])

        self.assertEqual(body["totals"], {
            "moduleCount": 1,
            "moduleHours": 7.0,
            "freeCourseCount": 0,
            "freeCourseHours": 0,
            "plannedFreeCourseHours": 0,
            "meetingCount": 0,
            "meetingHours": 0,
            "totalHours": 7.0,
        })

    def test_an_inherited_module_is_not_also_offered_by_the_picker(self):
        body = self._get(_learner([{"moduleId": "MOD-1"}]), ["MOD-1", "MOD-2"])

        self.assertEqual([m["moduleId"] for m in body["available"]], ["MOD-2"])

    def test_group_changes_do_not_remove_canonical_ownership(self):
        body = self._get(_learner([{"moduleId": "MOD-1"}]), ["MOD-2"])

        self.assertEqual([m["moduleId"] for m in body["plan"]], ["MOD-1"])

    def test_an_emptied_plan_is_not_refilled_from_the_group(self):
        body = self._get(_learner([]), ["MOD-1", "MOD-2"])

        self.assertEqual(body["plan"], [])
        self.assertEqual(body["inheritedCount"], 0)

    def test_nothing_is_inherited_when_the_plan_already_matches_the_group(self):
        body = self._get(_learner([{"moduleId": "MOD-1"}, {"moduleId": "MOD-2"}]), ["MOD-1", "MOD-2"])

        self.assertEqual(body["inheritedCount"], 0)
        self.assertTrue(all("inherited" not in m for m in body["plan"]))

    def test_an_unsaved_learner_still_simply_shows_the_preset(self):
        body = self._get(_learner(None), ["MOD-1", "MOD-2"])

        self.assertEqual([m["moduleId"] for m in body["plan"]], [])
        self.assertFalse(body["saved"])
        # Nothing is "inherited" here: none of it was ever agreed to begin with.
        self.assertEqual(body["inheritedCount"], 0)

    def _save(self, learner, preset, module_ids):
        """PATCH the plan with `module_ids`; returns (body, what was stored)."""
        catalogue = [_module_payload(row) for row in MODULE_ROWS]
        request = RequestFactory().patch(
            "/learner_api/learning-plan/19/",
            data=json.dumps({"modules": [{"moduleId": i} for i in module_ids],
                             "expectedPlanVersion": "plan-v1"}),
            content_type="application/json",
        )
        profile = SimpleNamespace(id=55, enrolment_id=learner.pk)

        def reconcile(_learner, selected, **kwargs):
            selected = list(selected)
            plan = tuple(m for m in catalogue if m["moduleId"] in selected)
            learner.learning_plan = list(plan)
            return profile, SimpleNamespace(plan=plan, plan_version="plan-v2"), None

        with patch("learner_api.learning_plan.EnrolmentUser") as model, \
                patch("learner_api.learning_plan._canonical_profile_for", return_value=profile), \
                patch("learner_api.learning_plan.learner_programme_modules", return_value=catalogue), \
                patch("learner_api.learning_plan._all_modules", return_value=catalogue), \
                patch("learner_api.learning_plan._modules_by_id",
                      side_effect=lambda ids, catalogue=catalogue, **kwargs: {m["moduleId"]: m for m in catalogue if m["moduleId"] in set(ids)}), \
                patch("learner_api.learning_plan.learner_group_module_ids", return_value=preset), \
                patch("learner_api.learning_plan._canonical_free_course_assignment_ids", return_value=[]), \
                patch("learner_api.learning_plan._editor_authorization", return_value=SimpleNamespace()), \
                patch("learner_api.learning_plan.reconcile_canonical_module_selection", side_effect=reconcile):
            model.all_learners.defer.return_value.get.return_value = learner
            model.all_learners.using.return_value.defer.return_value.get.return_value = learner
            response = learning_plan(request, 19)
        return json.loads(response.content), learner.learning_plan

    def test_a_module_taken_off_a_learner_stays_off(self):
        """Remove, save, and it used to come straight back as "New from group".

        The plan is the only record, so the omission has to be the record: a
        save that drops a module the group teaches freezes the set.
        """
        agreed = [_module_payload(row) for row in MODULE_ROWS]
        preset = ["MOD-1", "MOD-2"]

        body, stored = self._save(_learner(agreed), preset, ["MOD-1"])
        self.assertEqual([m["moduleId"] for m in body["plan"]], ["MOD-1"])
        self.assertEqual(body["inheritedCount"], 0)

        # And still gone when the plan is read back afterwards.
        reread = self._get(_learner(stored), preset)
        self.assertEqual([m["moduleId"] for m in reread["plan"]], ["MOD-1"])
        self.assertEqual(reread["inheritedCount"], 0)

    def test_a_save_is_not_broadened_by_later_group_additions(self):
        _body, stored = self._save(_learner([_module_payload(MODULE_ROWS[0])]), ["MOD-1"], ["MOD-1"])

        reread = self._get(_learner(stored), ["MOD-1", "MOD-2"])
        self.assertEqual([m["moduleId"] for m in reread["plan"]], ["MOD-1"])
        self.assertEqual(reread["inheritedCount"], 0)

    def test_a_module_the_group_never_taught_does_not_freeze_the_plan(self):
        """Adding a module from another programme is not a decision about this
        learner's group, so the group's own modules keep flowing in."""
        _body, stored = self._save(
            _learner([_module_payload(MODULE_ROWS[0])]), ["MOD-1"], ["MOD-1", "MOD-2"],
        )
        reread = self._get(_learner(stored), ["MOD-1"])
        self.assertEqual([m["moduleId"] for m in reread["plan"]], ["MOD-1", "MOD-2"])
        self.assertTrue(all("inherited" not in m for m in reread["plan"]))



class ModulePickerAgreesWithThePlanTests(SimpleTestCase):
    """Installed canonical ownership is complete and never widened by a preset."""

    def test_group_preset_does_not_broaden_installed_canonical_ownership(self):
        learner = _learner([{"moduleId": "MOD-1"}])
        learner._canonical_training_plan = [{"moduleId": "MOD-1"}]
        with patch("learner_api.learning_plan._group_module_ids", return_value=["MOD-1", "MOD-2"]) as preset:
            self.assertEqual(_effective_plan_ids(learner, {}), ["MOD-1"])
        preset.assert_not_called()

    def test_an_emptied_plan_reads_as_assigned_to_nothing(self):
        with patch("learner_api.learning_plan._group_module_ids") as preset:
            self.assertEqual(_effective_plan_ids(_learner([]), {}), [])
        # Not merely empty -- the group is never consulted for an emptied plan.
        preset.assert_not_called()

    def test_learner_read_appends_inherited_modules_without_saving_them(self):
        saved = [{"moduleId": "MOD-1", "moduleTitle": "Agreed module", "weeks": []}]
        learner = _learner(saved)
        learner._canonical_training_plan = saved
        with patch("learner_api.learning_plan._group_module_ids", return_value=["MOD-1", "MOD-2"]) as preset:
            effective = effective_training_plan(learner)

        self.assertEqual([module["moduleId"] for module in effective], ["MOD-1"])
        self.assertEqual(learner.learning_plan, saved)
        preset.assert_not_called()

    def test_explicit_learner_read_does_not_add_group_modules(self):
        saved = [{"moduleId": "MOD-1", "assignmentMode": "explicit"}]
        learner = _learner(saved)
        learner._canonical_training_plan = saved
        with patch("learner_api.learning_plan._group_module_ids") as preset:
            self.assertEqual(effective_training_plan(learner), saved)
        preset.assert_not_called()
