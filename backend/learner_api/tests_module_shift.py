"""Programme-wide shift options and writes with normalized curriculum links.

All database and delivery side effects are mocked. Cross-cohort shifts are
allowed within a programme; explicit programme boundaries remain enforced.
"""
import json
from contextlib import nullcontext
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase

from . import module_shift

# Groups in two cohorts of the same programme.
GROUPS = [
    {
        "group_id": "G-1",
        "group_name": "G1 T",
        "cohort_id": "COH-1",
        "cohort_name": "25/8/26",
        "programme_id": "PROG-1",
        "programme_name": "Test 25/8",
    },
    {
        "group_id": "G-2",
        "group_name": "G2 T",
        "cohort_id": "COH-1",
        "cohort_name": "25/8/26",
        "programme_id": "PROG-1",
        "programme_name": "Test 25/8",
    },
    {
        "group_id": "G-9",
        "group_name": "Other",
        "cohort_id": "COH-OTHER",
        "cohort_name": "Feb 2026",
        "programme_id": "PROG-1",
        "programme_name": "Test 25/8",
    },
]

MODULES = {
    # Names its cohort outright — a module authored in the curriculum tree.
    "MOD-1": {
        "module_catalogue_id": "MOD-1",
        "title": "Module 1 T",
        "group_name": "G1 T",
        "programme_name": "Test 25/8",
        "programme_id": "PROG-1",
        "status": "active",
        "total_otjh": 7,
        "start_date": date(2025, 10, 1),
        "end_date": date(2026, 2, 4),
        "cohort_id": "COH-1",
        "cohort_name": "25/8/26",
        "group_id": "G-1",
    },
    # Names only its group; the cohort has to come from the group.
    "MOD-GROUP-ONLY": {
        "module_catalogue_id": "MOD-GROUP-ONLY",
        "title": "Group only",
        "group_name": "G2 T",
        "programme_name": "",
        "programme_id": "",
        "status": "active",
        "total_otjh": 3,
        "start_date": None,
        "end_date": None,
        "cohort_id": None,
        "cohort_name": None,
        "group_id": "G-2",
    },
    # Names its normalized group; programme/cohort are resolved through it.
    "MOD-LISTED": {
        "module_catalogue_id": "MOD-LISTED",
        "title": "Listed by a group",
        "group_name": "G1 T",
        "programme_name": "",
        "programme_id": "",
        "status": "active",
        "total_otjh": 5,
        "start_date": None,
        "end_date": None,
        "cohort_id": None,
        "cohort_name": None,
        "group_id": "G-1",
    },
    # Unlinked entirely — the bulk-imported case.
    "MOD-LOOSE": {
        "module_catalogue_id": "MOD-LOOSE",
        "title": "Nathan - Customer Journey Optimisation",
        "group_name": None,
        "programme_name": "",
        "programme_id": "",
        "status": "active",
        "total_otjh": 7,
        "start_date": None,
        "end_date": None,
        "cohort_id": None,
        "cohort_name": None,
        "group_id": None,
    },
}


COHORTS = [
    {"cohort_id": "COH-1", "programme_id": "PROG-1", "programme_name": "Test 25/8"},
    {"cohort_id": "COH-OTHER", "programme_id": "PROG-1", "programme_name": "Test 25/8"},
]
MODULES.update({
    "MOD-OTHER-COHORT": {
        **MODULES["MOD-1"], "module_catalogue_id": "MOD-OTHER-COHORT",
        "title": "Another cohort module", "cohort_id": "COH-OTHER", "group_id": "G-9",
        "group_name": "Other",
    },
    "MOD-OTHER-PROGRAMME": {
        **MODULES["MOD-1"], "module_catalogue_id": "MOD-OTHER-PROGRAMME",
        "title": "Different programme", "programme_id": "PROG-2",
        # Same name and stale cohort link must not override an explicit id.
    },
    "MOD-PROGRAMME-ONLY": {
        **MODULES["MOD-LOOSE"], "module_catalogue_id": "MOD-PROGRAMME-ONLY",
        "title": "Programme only", "programme_id": "PROG-1", "programme_name": "Test 25/8",
    },
    "MOD-DELETED-PROGRAMME": {
        **MODULES["MOD-1"], "module_catalogue_id": "MOD-DELETED-PROGRAMME",
        "title": "Archived programme copy", "status": "archived",
    },
    "MOD-SOFT-DELETED": {
        **MODULES["MOD-1"], "module_catalogue_id": "MOD-SOFT-DELETED",
        "title": "Inactive copy", "status": "inactive",
    },
})


def _fake_rows(sql, params):
    """Stand in for the queries module_shift makes, by shape of SQL."""
    if "FROM curriculum.weeks w" in sql:
        # These fixtures carry no weeks: nothing here maps progress.
        return []
    if "WHERE m.module_catalogue_id = %s" in sql:
        row = MODULES.get(params[0])
        return [dict(row)] if row else []
    if "FROM curriculum.modules m" in sql:
        # Match the canonical candidate SQL; production code then verifies the
        # normalized programme identity a second time.
        programme_id, cohort_ids, group_ids = params
        rows = [
            dict(m)
            for m in MODULES.values()
            if m.get("programme_id") == programme_id
            or (not m.get("programme_id") and (
                m.get("cohort_id") in cohort_ids or m.get("group_id") in group_ids
            ))
        ]
        if 'm."status" not in' in sql:
            rows = [row for row in rows if row.get("status") not in {"inactive", "archived"}]
        return rows
    if "FROM curriculum.cohorts c" in sql:
        return [dict(c) for c in COHORTS]
    if "FROM curriculum.groups g" in sql:
        return [dict(g) for g in GROUPS]
    raise AssertionError(f"Unexpected current-schema query: {sql}")


class ModuleShiftOptionTests(SimpleTestCase):
    def _call(self, module_id=None):
        query = {"moduleId": module_id} if module_id is not None else {}
        request = RequestFactory().get("/learner_api/module-shift/options/", query)
        with patch("learner_api.module_shift._rows", side_effect=_fake_rows):
            response = module_shift.module_shift_options(request)
        return response, json.loads(response.content)

    def test_options_span_cohorts_but_exclude_other_programmes(self):
        _response, body = self._call("MOD-1")

        self.assertEqual(body["cohort"]["name"], "25/8/26")
        self.assertEqual(body["groups"], ["G1 T", "G2 T", "Other"])
        self.assertEqual(body["programme"], {"id": "PROG-1", "name": "Test 25/8"})
        self.assertEqual(
            sorted(m["moduleId"] for m in body["modules"]),
            ["MOD-1", "MOD-GROUP-ONLY", "MOD-LISTED", "MOD-OTHER-COHORT", "MOD-PROGRAMME-ONLY"],
        )
        # An explicit different programme id is never offered.
        self.assertNotIn("MOD-OTHER-PROGRAMME", [m["moduleId"] for m in body["modules"]])

    def test_deleted_programme_and_soft_deleted_modules_are_not_shift_targets(self):
        _response, body = self._call("MOD-1")

        module_ids = [module["moduleId"] for module in body["modules"]]
        self.assertNotIn("MOD-DELETED-PROGRAMME", module_ids)
        self.assertNotIn("MOD-SOFT-DELETED", module_ids)

    def test_a_module_naming_only_its_group_resolves_through_the_group(self):
        _response, body = self._call("MOD-GROUP-ONLY")

        self.assertEqual(body["cohort"]["id"], "COH-1")
        self.assertIn("MOD-1", [m["moduleId"] for m in body["modules"]])

    def test_a_module_linked_only_by_its_normalized_group_still_resolves(self):
        _response, body = self._call("MOD-LISTED")

        self.assertEqual(body["cohort"]["id"], "COH-1")
        self.assertIn("MOD-1", [m["moduleId"] for m in body["modules"]])

    def test_a_programme_only_module_needs_no_cohort_or_group(self):
        response, body = self._call("MOD-PROGRAMME-ONLY")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["programme"]["name"], "Test 25/8")
        self.assertIn("MOD-OTHER-COHORT", [m["moduleId"] for m in body["modules"]])

    def test_a_cohort_only_module_resolves_its_programme(self):
        with patch.dict(MODULES["MOD-1"], {"programme_id": "", "programme_name": "", "group_id": ""}):
            response, body = self._call("MOD-1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["programme"]["id"], "PROG-1")
        self.assertIn("MOD-OTHER-COHORT", [m["moduleId"] for m in body["modules"]])

    def test_a_group_can_supply_the_programme_without_a_cohort(self):
        with patch.dict(GROUPS[1], {"cohort_id": "", "programme_id": "PROG-1", "programme_name": "Test 25/8"}):
            response, body = self._call("MOD-GROUP-ONLY")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["programme"]["id"], "PROG-1")
        self.assertIn("MOD-OTHER-COHORT", [m["moduleId"] for m in body["modules"]])

    def test_normalized_group_link_resolves_across_cohorts(self):
        with patch.dict(MODULES["MOD-LOOSE"], {"group_id": "G-9", "group_name": "Other"}):
            response, body = self._call("MOD-LOOSE")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["programme"]["id"], "PROG-1")
        self.assertIn("MOD-1", [m["moduleId"] for m in body["modules"]])

    def test_options_carry_the_window_and_hours_the_picker_shows(self):
        _response, body = self._call("MOD-1")
        first = next(m for m in body["modules"] if m["moduleId"] == "MOD-1")

        self.assertEqual(first["hours"], 7.0)
        self.assertEqual(first["startDate"], "2025-10-01")
        self.assertEqual(first["endDate"], "2026-02-04")

    def test_an_unlinked_module_explains_itself_rather_than_failing(self):
        response, body = self._call("MOD-LOOSE")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["modules"], [])
        self.assertIn("not linked to a programme", body["reason"])

    def test_a_module_missing_from_the_catalogue_explains_itself(self):
        response, body = self._call("MOD-GONE")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["modules"], [])
        self.assertIn("no longer in the curriculum", body["reason"])

    def test_a_missing_module_id_is_a_client_error(self):
        response, body = self._call()

        self.assertEqual(response.status_code, 400)
        self.assertIn("moduleId", body["error"])

    def test_only_get_is_allowed(self):
        request = RequestFactory().post("/learner_api/module-shift/options/")
        response = module_shift.module_shift_options(request)

        self.assertEqual(response.status_code, 405)


def _learner(plan=None, programme="Test 25/8", group="G1 T"):
    return SimpleNamespace(
        id=62,
        pk=62,
        username="Ayman Badewi",
        programme=programme,
        cohort="25/8/26",
        group=group,
        programme_status="Active",
        learning_plan=plan,
        save=Mock(),
    )


class ModuleShiftWriteTests(SimpleTestCase):
    """Moving a learner between modules.

    The write deliberately does not go through the learning-plan endpoint: it
    keeps every entry it did not move exactly as stored, so a learner part-way
    through delivery whose plan holds a since-retired module can still be moved.
    """

    def setUp(self):
        self.enterContext(patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='admin')))

    def _shift(self, learner, body, preset=(), profile=None, archived=0,
               completed_hours_error=None):
        request = RequestFactory().patch(
            "/learner_api/module-shift/62/",
            data=json.dumps(body),
            content_type="application/json",
        )
        canonical_plan = list(learner.learning_plan or [])

        def save_canonical(source, shifted, *_args):
            source.learning_plan = shifted
            return "learning_plan", profile, True
        # The plan write is wrapped in a transaction and followed by the two
        # derived-data refreshes; none of the three has a database here.
        with (
            patch("learner_api.module_shift._rows", side_effect=_fake_rows),
            patch("learner_api.module_shift.EnrolmentUser") as model,
            patch("learner_api.module_shift.LearnerProfile"),
            patch("learner_api.module_shift.transaction.atomic",
                  side_effect=lambda **kwargs: nullcontext()),
            patch("learner_api.module_shift.hydrate_training_plan",
                  side_effect=lambda plan, **_kwargs: plan),
            patch("learner_api.module_shift.learner_profile_for_source", return_value=profile),
            patch("learner_api.module_shift._base_plan", return_value=canonical_plan),
            patch("learner_api.module_shift._save_canonical_shifted_plan", side_effect=save_canonical),
            patch("learner_api.module_shift._archive_unmatched_progress", return_value=archived) as archive,
            patch("learner_api.module_shift.advance_learner") as advance,
            patch("learner_api.module_shift.sync_active_user") as sync,
            patch("learner_api.module_shift.refresh_learner_ksb_snapshot"),
            patch("learner_api.monthly_actual_cache.sync_completed_hours",
                  side_effect=completed_hours_error) as completed_sync,
            patch("learner_api.module_shift.learner_programme_modules",
                  return_value=[module_shift._module_payload(m) for m in MODULES.values()]),
            patch("learner_api.module_shift.learner_group_module_ids", return_value=list(preset)),
        ):
            model.all_learners.get.return_value = learner
            response = module_shift.module_shift(request, 62)
            model.all_learners.get.assert_called_once_with(pk=62)
            self.sync = sync
            self.advance = advance
            self.archive = archive
            self.completed_sync = completed_sync
        return response, json.loads(response.content)

    def test_the_chosen_entry_is_replaced_and_the_rest_kept_verbatim(self):
        # One real module, one whose module has left the curriculum — the shape a
        # learner mid-delivery actually has.
        orphan = {"moduleId": "MOD-GONE", "moduleTitle": "Retired", "hours": 4, "weeks": 6}
        learner = _learner([{"moduleId": "MOD-1", "moduleTitle": "Module 1 T"}, orphan])

        response, _body = self._shift(learner, {"fromModuleId": "MOD-1", "toModuleId": "MOD-LISTED"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [m.get("moduleId") for m in learner.learning_plan],
            ["MOD-LISTED", "MOD-GONE"],
        )
        # Untouched entries keep even the keys this shape no longer uses.
        self.assertEqual(learner.learning_plan[1], orphan)
        # The shifted-in entry is rebuilt from the catalogue, not from the client.
        self.assertEqual(learner.learning_plan[0]["moduleTitle"], "Listed by a group")
        self.assertEqual(learner.learning_plan[0]["hours"], 5.0)

    def test_an_empty_canonical_plan_is_not_reconstructed_from_group_preset(self):
        learner = _learner(None)

        response, _body = self._shift(
            learner,
            {"fromModuleId": "MOD-1", "toModuleId": "MOD-LISTED"},
            preset=["MOD-1", "MOD-GROUP-ONLY"],
        )

        self.assertEqual(response.status_code, 400)
        # The preset is saved along with the move — agreeing to it is implicit in
        # moving within it.
        self.assertIsNone(learner.learning_plan)

    def test_a_module_in_another_cohort_of_the_programme_can_be_selected(self):
        learner = _learner([{"moduleId": "MOD-1"}, {"moduleId": "MOD-GONE", "hours": 4}])
        response, _body = self._shift(learner, {
            "fromModuleId": "MOD-1", "toModuleId": "MOD-OTHER-COHORT",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(learner.learning_plan[0]["moduleId"], "MOD-OTHER-COHORT")
        self.assertEqual(learner.learning_plan[1], {"moduleId": "MOD-GONE", "hours": 4})
        self.assertEqual((learner.programme, learner.cohort, learner.group), ("Test 25/8", "25/8/26", "G1 T"))
        learner.save.assert_not_called()

    def test_a_module_outside_the_programme_is_refused(self):
        learner = _learner([{"moduleId": "MOD-1"}])

        response, body = self._shift(learner, {"fromModuleId": "MOD-1", "toModuleId": "MOD-OTHER-PROGRAMME"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("not taught to", body["error"])
        learner.save.assert_not_called()

    def test_a_module_from_a_deleted_programme_is_refused_by_the_write(self):
        learner = _learner([{"moduleId": "MOD-1"}])

        response, body = self._shift(learner, {
            "fromModuleId": "MOD-1", "toModuleId": "MOD-DELETED-PROGRAMME",
        })

        self.assertEqual(response.status_code, 400)
        self.assertIn("not taught to", body["error"])
        learner.save.assert_not_called()

    def test_shifting_onto_a_module_the_learner_already_has_is_refused(self):
        learner = _learner([{"moduleId": "MOD-1"}, {"moduleId": "MOD-LISTED"}])

        response, body = self._shift(learner, {"fromModuleId": "MOD-1", "toModuleId": "MOD-LISTED"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("already on this learner's plan", body["error"])
        learner.save.assert_not_called()

    def test_shifting_from_a_module_the_learner_does_not_have_is_refused(self):
        learner = _learner([{"moduleId": "MOD-LISTED"}])

        response, body = self._shift(learner, {"fromModuleId": "MOD-1", "toModuleId": "MOD-GROUP-ONLY"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("not on this learner's plan", body["error"])
        learner.save.assert_not_called()

    def test_a_module_with_no_programme_cannot_be_shifted_from(self):
        learner = _learner([{"moduleId": "MOD-LOOSE"}])

        response, body = self._shift(learner, {"fromModuleId": "MOD-LOOSE", "toModuleId": "MOD-1"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("not linked to a programme", body["error"])
        learner.save.assert_not_called()

    def test_the_same_module_twice_is_refused_before_any_lookup(self):
        learner = _learner([{"moduleId": "MOD-1"}])

        response, body = self._shift(learner, {"fromModuleId": "MOD-1", "toModuleId": "MOD-1"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("different module", body["error"])

    def test_both_ids_are_required(self):
        learner = _learner([{"moduleId": "MOD-1"}])

        response, body = self._shift(learner, {"fromModuleId": "MOD-1"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("required", body["error"])

    def test_an_active_learners_delivery_record_is_refreshed(self):
        # Their own workspace reads the materialised plan, not this list.
        learner = _learner([{"moduleId": "MOD-1"}])

        self._shift(learner, {"fromModuleId": "MOD-1", "toModuleId": "MOD-LISTED"})

        self.sync.assert_called_once_with(learner)
        self.advance.assert_not_called()

    def test_unmatched_progress_is_archived_and_completed_hours_sync_from_official_hours(self):
        learner = _learner([{"moduleId": "MOD-1"}])
        profile = SimpleNamespace(id=211, pk=211, learning_plan=None)

        response, body = self._shift(
            learner,
            {"fromModuleId": "MOD-1", "toModuleId": "MOD-LISTED"},
            profile=profile,
            archived=2,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["progressMoved"], 0)
        self.assertEqual(body["progressArchived"], 2)
        self.archive.assert_called_once_with(profile, "MOD-1", set(), set(), [])
        # The snapshot coach screens quote is copied from the official hours,
        # not recomputed from the shifted plan's own progress list.
        self.completed_sync.assert_called_once_with(profile.id, database="enrolment")

    def test_a_failed_completed_hours_sync_does_not_fail_the_saved_shift(self):
        learner = _learner([{"moduleId": "MOD-1"}])
        profile = SimpleNamespace(id=212, pk=212, learning_plan=None)

        response, body = self._shift(
            learner,
            {"fromModuleId": "MOD-1", "toModuleId": "MOD-LISTED"},
            profile=profile,
            archived=1,
            completed_hours_error=ValueError("Canonical accepted hours are unavailable."),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["progressArchived"], 1)
        self.completed_sync.assert_called_once_with(profile.id, database="enrolment")

    def test_an_identity_under_review_does_not_fail_the_saved_shift(self):
        learner = _learner([{"moduleId": "MOD-1"}])
        profile = SimpleNamespace(id=213, pk=213, learning_plan=None)

        response, _body = self._shift(
            learner,
            {"fromModuleId": "MOD-1", "toModuleId": "MOD-LISTED"},
            profile=profile,
            archived=1,
            completed_hours_error=LookupError("The consolidated learner identity needs review."),
        )

        self.assertEqual(response.status_code, 200)

    def test_a_pre_delivery_learner_still_gets_the_progression_check(self):
        learner = _learner([{"moduleId": "MOD-1"}])
        learner.programme_status = "Ready to start"

        self._shift(learner, {"fromModuleId": "MOD-1", "toModuleId": "MOD-LISTED"})

        self.advance.assert_called_once_with(learner)
        self.sync.assert_not_called()

    def test_a_get_is_not_a_shift(self):
        request = RequestFactory().get("/learner_api/module-shift/62/")
        response = module_shift.module_shift(request, 62)

        self.assertEqual(response.status_code, 405)
