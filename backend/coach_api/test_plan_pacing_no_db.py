"""Coach current week / components target pace like learner detail (no database).

Plan: the canonical plan installed on the source row, else the profile's
normalized plan -- never the enrolment row's stored Training_plan JSON.
Start date: the learner profile's learner_start_date when saved, else its
start_date -- never the enrolment row's.
"""
from datetime import date, timedelta
from types import SimpleNamespace
import unittest
import unittest.mock

from coach_api.caseload.application.plan_pacing import plan_pacing_source
from learner_api.active_users import components_target_to_date, current_week_label


def plan(*weeks):
    return [{"moduleId": "M1", "moduleTitle": "Module one", "weeks": [
        {"weekId": f"W{i}", "weekTitle": title, "components": [{"componentId": f"C{i}{n}"} for n in range(count)]}
        for i, (title, count) in enumerate(weeks)
    ]}]


TODAY = date(2026, 6, 1)
CANONICAL = plan(("Week A", 2), ("Week B", 3), ("Week C", 4))
STALE_JSON = plan(("Old week", 1))


class PlanPacingSourceTests(unittest.TestCase):
    def test_installed_canonical_plan_and_profile_start_date_win(self):
        source = SimpleNamespace(_canonical_training_plan=CANONICAL, training_plan=STALE_JSON,
                                 start_date=TODAY - timedelta(days=700))
        row = SimpleNamespace(_caseload_source=source, start_date=TODAY - timedelta(days=8),
                              training_plan=STALE_JSON)
        pacing = plan_pacing_source(row)
        self.assertEqual(pacing._canonical_training_plan, CANONICAL)
        self.assertEqual(pacing.start_date, row.start_date)
        self.assertEqual(current_week_label(pacing, today=TODAY), {"module": "Module one", "week": "Week B"})
        self.assertEqual(components_target_to_date(pacing, today=TODAY), 5)

    def test_without_an_installed_plan_the_profile_plan_is_read_not_the_source_json(self):
        source = SimpleNamespace(training_plan=STALE_JSON, start_date=TODAY - timedelta(days=700))
        row = SimpleNamespace(_caseload_source=source, start_date=TODAY, training_plan=CANONICAL)
        pacing = plan_pacing_source(row)
        self.assertEqual(pacing._canonical_training_plan, CANONICAL)
        self.assertEqual(current_week_label(pacing, today=TODAY), {"module": "Module one", "week": "Week A"})

    def test_an_explicitly_empty_canonical_plan_stays_empty(self):
        source = SimpleNamespace(_canonical_training_plan=[], training_plan=STALE_JSON)
        row = SimpleNamespace(_caseload_source=source, start_date=TODAY, training_plan=CANONICAL)
        pacing = plan_pacing_source(row)
        self.assertEqual(pacing._canonical_training_plan, [])
        self.assertIsNone(current_week_label(pacing, today=TODAY))
        self.assertIsNone(components_target_to_date(pacing, today=TODAY))

    def test_no_profile_start_date_means_no_week_even_when_the_source_has_one(self):
        source = SimpleNamespace(_canonical_training_plan=CANONICAL, start_date=TODAY - timedelta(days=30))
        row = SimpleNamespace(_caseload_source=source, start_date=None)
        self.assertIsNone(current_week_label(plan_pacing_source(row), today=TODAY))

    def test_a_row_without_a_source_paces_from_itself(self):
        row = SimpleNamespace(start_date=TODAY - timedelta(days=15), training_plan=CANONICAL)
        pacing = plan_pacing_source(row)
        self.assertEqual(current_week_label(pacing, today=TODAY), {"module": "Module one", "week": "Week C"})
        self.assertEqual(components_target_to_date(pacing, today=TODAY), 9)


class InactiveCurriculumPacingTests(unittest.TestCase):
    """Learner detail hides inactive curriculum weeks/components; pacing too."""

    def test_installed_inactive_ids_leave_the_pace(self):
        source = SimpleNamespace(_canonical_training_plan=CANONICAL,
                                 _canonical_plan_inactive=(frozenset({"W0"}), frozenset({"C10", "C20"})))
        row = SimpleNamespace(_caseload_source=source, start_date=TODAY - timedelta(days=8))
        pacing = plan_pacing_source(row)
        self.assertEqual([w["weekTitle"] for w in pacing._canonical_training_plan[0]["weeks"]], ["Week B", "Week C"])
        self.assertEqual(current_week_label(pacing, today=TODAY), {"module": "Module one", "week": "Week C"})
        self.assertEqual(components_target_to_date(pacing, today=TODAY), 2 + 3)
        # The installed plan other screens read is not changed.
        self.assertEqual(source._canonical_training_plan, CANONICAL)

    def _profile(self, statuses, *, defer_status=False):
        from curriculum_api.models import ModuleAuthoringComponent, ModuleAuthoringModule, ModuleAuthoringWeek
        from learner_api.models import (LearnerProfile, LearnerTrainingPlanComponent,
                                        LearnerTrainingPlanModule, LearnerTrainingPlanWeek)
        profile = LearnerProfile(id=7, enrolment_id=70, start_date=TODAY - timedelta(days=8))
        module = LearnerTrainingPlanModule(id=1, curriculum_module_id="M1")
        module._state.fields_cache["curriculum_module"] = ModuleAuthoringModule(module_catalogue_id="M1", title="Module one")
        weeks = []
        for index, (week_status, component_statuses) in enumerate(statuses):
            week = LearnerTrainingPlanWeek(id=10 + index, curriculum_week_id=f"W{index}")
            week._state.fields_cache["curriculum_week"] = ModuleAuthoringWeek(
                id=f"W{index}", title=f"Week {index}", status=week_status)
            components = []
            for number, status in enumerate(component_statuses):
                component = LearnerTrainingPlanComponent(id=100 * index + number, curriculum_component_id=f"C{index}{number}")
                target = ModuleAuthoringComponent(id=f"C{index}{number}", title="c", status=status)
                if defer_status:
                    del target.__dict__["status"]
                component._state.fields_cache["curriculum_component"] = target
                components.append(component)
            week._prefetched_objects_cache = {"components": components}
            weeks.append(week)
        module._prefetched_objects_cache = {"weeks": weeks}
        profile._prefetched_objects_cache = {"plan_modules": [module]}
        return profile

    def test_prefetched_statuses_use_the_detail_rule(self):
        from learner_api.learning_plan import canonical_plan_inactive_from_prefetch
        profile = self._profile([(" Inactive ", ["active"]), ("active", ["inactive", "archived", None, ""])])
        self.assertEqual(canonical_plan_inactive_from_prefetch(profile), (frozenset({"W0"}), frozenset({"C10"})))

    def test_prefetch_install_records_inactive_ids_without_reads(self):
        from django.db import connections
        from learner_api.learning_plan import install_canonical_training_plan_from_prefetch
        profile = self._profile([("inactive", ["active"]), ("active", ["inactive", "active"])])
        source = SimpleNamespace(pk=70)
        with unittest.mock.patch.object(connections["default"], "cursor", side_effect=AssertionError("read")):
            install_canonical_training_plan_from_prefetch(source, profile)
            pacing = plan_pacing_source(SimpleNamespace(_caseload_source=source, start_date=TODAY))
        self.assertEqual(source._canonical_plan_inactive, (frozenset({"W0"}), frozenset({"C10"})))
        self.assertEqual(pacing._canonical_training_plan[0]["weeks"],
                         [{"weekId": "W1", "weekTitle": "Week 1", "components": [{"componentId": "C11"}]}])

    def test_unloaded_statuses_keep_the_saved_plan(self):
        from learner_api.learning_plan import canonical_plan_inactive_from_prefetch
        profile = self._profile([("active", ["inactive"])], defer_status=True)
        self.assertIsNone(canonical_plan_inactive_from_prefetch(profile))
        source = SimpleNamespace(_canonical_training_plan=CANONICAL)
        pacing = plan_pacing_source(SimpleNamespace(_caseload_source=source, start_date=TODAY))
        self.assertEqual(pacing._canonical_training_plan, CANONICAL)

    def test_bulk_install_records_inactive_ids_in_its_one_query(self):
        from learner_api import learning_plan
        rows = [
            (7, 1, "M1", "Module one", 10, "W0", "Week 0", 100, "C00", "inactive", "active"),
            (7, 1, "M1", "Module one", 11, "W1", "Week 1", 110, "C10", "active", "inactive"),
            (7, 1, "M1", "Module one", 11, "W1", "Week 1", 111, "C11", "active", None),
        ]
        cursor = unittest.mock.MagicMock()
        cursor.__enter__.return_value.fetchall.return_value = rows
        fake = {"enrolment": SimpleNamespace(cursor=lambda: cursor)}
        source = SimpleNamespace(pk=70)
        profile = SimpleNamespace(pk=7, enrolment_id=70, _state=SimpleNamespace(db="enrolment"))
        with unittest.mock.patch.object(learning_plan, "connections", fake):
            learning_plan.install_canonical_training_plan_modules_bulk([(source, profile)])
        self.assertEqual(cursor.__enter__.return_value.execute.call_count, 1)
        self.assertEqual(source._canonical_plan_inactive, (frozenset({"W0"}), frozenset({"C10"})))
        self.assertEqual(len(source._canonical_training_plan[0]["weeks"]), 2)


class RemovedVideoPacingTests(unittest.TestCase):
    """Learner detail drops a video left with nothing to open; pacing too."""

    def test_marked_removed_videos_leave_the_pace(self):
        source = SimpleNamespace(_canonical_training_plan=CANONICAL)
        row = SimpleNamespace(_caseload_source=source, start_date=TODAY - timedelta(days=8),
                              _plan_removed_videos=frozenset({"C10", "C20"}))
        pacing = plan_pacing_source(row)
        self.assertEqual(components_target_to_date(pacing, today=TODAY), 2 + 2)
        self.assertEqual(source._canonical_training_plan, CANONICAL)

    def test_removed_videos_join_the_inactive_ids(self):
        source = SimpleNamespace(_canonical_training_plan=CANONICAL,
                                 _canonical_plan_inactive=(frozenset({"W0"}), frozenset({"C10"})))
        row = SimpleNamespace(_caseload_source=source, start_date=TODAY - timedelta(days=8),
                              _plan_removed_videos=frozenset({"C11"}))
        weeks = plan_pacing_source(row)._canonical_training_plan[0]["weeks"]
        self.assertEqual([w["weekId"] for w in weeks], ["W1", "W2"])
        self.assertEqual(weeks[0]["components"], [{"componentId": "C12"}])

    def test_one_read_marks_every_row_with_its_own_ids(self):
        from learner_api import learner_detail, learning_plan
        installed = SimpleNamespace(_caseload_source=SimpleNamespace(_canonical_training_plan=plan(("A", 2))))
        prefetched = SimpleNamespace(_prefetched_objects_cache={"plan_modules": []},
                                     training_plan=[{"moduleId": "M2", "weeks": [
                                         {"weekId": "X", "components": [{"componentId": "D1"}, {"componentId": ""}]}]}])
        unplanned = SimpleNamespace(training_plan=CANONICAL)
        with unittest.mock.patch.object(learner_detail, "removed_video_component_ids",
                                        return_value=frozenset({"C01", "D1"})) as read:
            learning_plan.install_plan_removed_videos([installed, prefetched, unplanned])
        read.assert_called_once()
        self.assertEqual(read.call_args.args[0], {"C00", "C01", "D1"})
        self.assertEqual(installed._plan_removed_videos, frozenset({"C01"}))
        self.assertEqual(prefetched._plan_removed_videos, frozenset({"D1"}))
        self.assertFalse(hasattr(unplanned, "_plan_removed_videos"))

    def test_a_failed_read_keeps_the_saved_plans(self):
        from django.db import DatabaseError
        from learner_api import learner_detail, learning_plan
        row = SimpleNamespace(_caseload_source=SimpleNamespace(_canonical_training_plan=CANONICAL))
        with unittest.mock.patch.object(learner_detail, "removed_video_component_ids",
                                        side_effect=DatabaseError("down")), \
                self.assertLogs("learner_api.learning_plan", "WARNING"):
            learning_plan.install_plan_removed_videos([row])
        self.assertFalse(hasattr(row, "_plan_removed_videos"))

    def test_the_reader_applies_the_shared_rule_in_one_query(self):
        from learner_api import learner_detail
        cursor = unittest.mock.MagicMock()
        cursor.__enter__.return_value.fetchall.return_value = [("C1",)]
        fake = {"enrolment": SimpleNamespace(cursor=lambda: cursor)}
        with unittest.mock.patch.object(learner_detail, "connections", fake):
            self.assertEqual(learner_detail.removed_video_component_ids(["C2", "C1", "C1", ""]), frozenset({"C1"}))
            self.assertEqual(learner_detail.removed_video_component_ids([]), frozenset())
        execute = cursor.__enter__.return_value.execute
        self.assertEqual(execute.call_count, 1)
        sql, params = execute.call_args.args
        self.assertEqual(params, [["C1", "C2"]])
        self.assertIn("='video'", sql)
        self.assertIn(learner_detail.video_playable_sql("c.settings_json::jsonb"), sql)
        for guard in ("liveSessionLinkOverride", "live_sessions_link", "linkedQuizId", "quiz_component_links"):
            self.assertIn(guard, sql)

    def test_caseload_and_dashboard_loaders_mark_removed_videos(self):
        import inspect
        from coach_api.caseload.infrastructure import profiles
        from coach_api.services.dashboard import current
        self.assertIn("install_plan_removed_videos(rows)", inspect.getsource(profiles.attach_caseload_source_rows))
        self.assertIn("install_plan_removed_videos(rows)", inspect.getsource(current.load_profiles))


class CoachSerializersUsePlanPacingTests(unittest.TestCase):
    def test_both_coach_serializers_pace_through_plan_pacing_source(self):
        import inspect
        from coach_api.attendance.application import learners
        from coach_api.caseload.application import serializers
        for module, names in ((serializers, ("serialize_caseload_learner", "serialize_caseload_dashboard_learner")),
                              (learners, ("serialize_attendance_source_learner",))):
            for name in names:
                with self.subTest(name=name):
                    body = inspect.getsource(getattr(module, name))
                    self.assertIn("plan_pacing_source(row)", body)
                    self.assertNotIn("current_week_label(schedule_source", body)

    def test_dashboard_profiles_no_longer_load_the_enrolment_training_plan(self):
        import inspect
        from coach_api.services.dashboard import current
        self.assertNotIn("'training_plan'", inspect.getsource(current.load_profiles))


class LearnerStartDatePacingTests(unittest.TestCase):
    """Owner decision 2026-12-16: pace from learner_start_date when saved."""

    def test_saved_learner_start_date_sets_the_pace(self):
        row = SimpleNamespace(start_date=TODAY - timedelta(days=60), learner_start_date=TODAY - timedelta(days=8),
                              training_plan=CANONICAL)
        pacing = plan_pacing_source(row)
        self.assertEqual(pacing.start_date, row.learner_start_date)
        self.assertEqual(current_week_label(pacing, today=TODAY), {"module": "Module one", "week": "Week B"})
        self.assertEqual(components_target_to_date(pacing, today=TODAY), 5)

    def test_without_learner_start_date_the_profile_start_date_is_used(self):
        row = SimpleNamespace(start_date=TODAY - timedelta(days=8), learner_start_date=None, training_plan=CANONICAL)
        self.assertEqual(plan_pacing_source(row).start_date, row.start_date)

    def test_the_source_rows_learner_start_date_is_not_read(self):
        source = SimpleNamespace(_canonical_training_plan=CANONICAL, learner_start_date=TODAY - timedelta(days=30))
        row = SimpleNamespace(_caseload_source=source, start_date=None, learner_start_date=None)
        self.assertIsNone(current_week_label(plan_pacing_source(row), today=TODAY))

    def test_learner_detail_paces_from_the_same_date(self):
        import inspect
        from learner_api import learner_detail
        body = inspect.getsource(learner_detail._live_otjh_snapshot)
        self.assertIn("learner_start_date = pacing_start_date(learner_profile)", body)
        self.assertNotIn('getattr(learner_profile, "start_date"', body)

    def test_coach_profile_loaders_load_learner_start_date(self):
        import inspect
        from coach_api.caseload.infrastructure import profiles
        for name in ("fetch_caseload_learner_profiles_by_ids", "fetch_caseload_dashboard_profiles",
                     "fetch_attendance_caseload_rows", "fetch_owner_active_learner_profiles"):
            with self.subTest(name=name):
                self.assertIn('"learner_start_date"', inspect.getsource(getattr(profiles, name)))


class LearnerDetailInactiveWeekPacingTests(unittest.TestCase):
    """Owner decision 2026-12-16: learner detail leaves inactive weeks out of
    pacing, as the coach screens do; the displayed week list is unchanged."""

    DETAIL = {
        "week": [
            {"module": "Module one", "week": "Week A", "moduleId": "M1", "weekId": "W0"},
            {"module": "Module one", "week": "Old week", "moduleId": "M1", "weekId": "W-OFF"},
            {"module": "Module one", "week": "Week B", "moduleId": "M1", "weekId": "W1"},
            {"module": "Module one", "week": "Week C", "moduleId": "M1", "weekId": "W2"},
        ],
        "components": [
            {"module": "Module one", "week": "Old week", "moduleId": "M1", "weekId": "W-OFF", "expectedOtjh": 5},
            {"module": "Module one", "week": "Week B", "moduleId": "M1", "weekId": "W1", "expectedOtjh": 2},
        ],
    }

    def test_inactive_weeks_leave_the_pace_but_not_the_detail(self):
        from learner_api import learner_detail
        from learner_api.active_users import week_by_elapsed_time
        with unittest.mock.patch.object(learner_detail, "_inactive_week_ids", return_value=frozenset({"W-OFF"})):
            paced = learner_detail._paced_detail(self.DETAIL)
        self.assertEqual([w["weekId"] for w in paced["week"]], ["W0", "W1", "W2"])
        self.assertEqual(len(self.DETAIL["week"]), 4)
        weeks = [(r["module"], r["week"]) for r in learner_detail._week_target_rows(paced)]
        self.assertEqual(week_by_elapsed_time(weeks, TODAY - timedelta(days=8), today=TODAY), ("Module one", "Week B"))
        self.assertEqual([r["otjh"] for r in learner_detail._week_target_rows(paced)], [0.0, 2.0, 0.0])

    def test_module_assessment_buckets_leave_the_pace(self):
        from learner_api import learner_detail
        bucket = {"module": "Module one", "week": "Module assessments", "moduleId": "M1",
                  "weekId": learner_detail._module_assessment_week_id("M1")}
        detail = {"week": [*self.DETAIL["week"], bucket], "components": [
            *self.DETAIL["components"],
            {"module": "Module one", "week": "Module assessments", "moduleId": "M1",
             "weekId": bucket["weekId"], "isQuiz": True},
        ]}
        with unittest.mock.patch.object(learner_detail, "_inactive_week_ids", return_value=frozenset()):
            paced = learner_detail._paced_detail(detail)
        self.assertEqual([w["weekId"] for w in paced["week"]], ["W0", "W-OFF", "W1", "W2"])
        self.assertEqual(len(detail["week"]), 5)
        self.assertEqual(learner_detail._module_assessment_week_id(""), "quiz-module-assessments::legacy")

    def test_no_inactive_weeks_keeps_the_same_detail(self):
        from learner_api import learner_detail
        with unittest.mock.patch.object(learner_detail, "_inactive_week_ids", return_value=frozenset()):
            self.assertIs(learner_detail._paced_detail(self.DETAIL), self.DETAIL)

    def test_no_week_ids_reads_nothing(self):
        from learner_api import learner_detail
        with unittest.mock.patch.object(learner_detail, "connections") as connections:
            self.assertEqual(learner_detail._inactive_week_ids({"week": [{"week": "Legacy"}]}), frozenset())
        connections.__getitem__.assert_not_called()

    def test_snapshot_paces_target_week_and_components_on_the_paced_detail(self):
        import inspect
        from learner_api import learner_detail
        body = inspect.getsource(learner_detail._live_otjh_snapshot)
        self.assertIn("paced = _paced_detail(detail)", body)
        self.assertIn("_cumulative_week_target(paced,", body)
        self.assertIn("_week_target_rows(paced)", body)
        self.assertIn("_week_component_count_rows(paced)", body)


if __name__ == "__main__":
    unittest.main()
