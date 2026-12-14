"""Database-free regressions for compact learner reads."""
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch
import json

from django.test import SimpleTestCase, RequestFactory

from curriculum_api.week_visibility import visible_child_sql, visible_week_sql

from . import learner_detail as detail
from .tests import ScriptedConnection, ScriptedCursor


class CompactLearnerLoadingTests(SimpleTestCase):
    def test_dashboard_identity_reads_dates_without_loading_plan_or_progress(self):
        source = SimpleNamespace(id=125, username='Learner', email='learner@example.test', phone_number='',
                                 programme='Programme', programme_status='Active', cohort='', group='', employer='',
                                 employer_id=None, organization='Example Organization', learner_type='apprenticeship', aptem_id=None, start_date='2026-09-01',
                                 end_date=None, practical_period_end_date='2027-09-01', apprenticeship_end_date=None)
        model = MagicMock()
        model.all_learners.only.return_value.get.return_value = source
        with patch.object(detail, 'SOURCE_MODELS', {'apprenticeship': model}), \
                patch.object(detail, 'access_gate', return_value={'blocked': False}), \
                patch.object(detail, 'build_learner_detail') as graph:
            response = detail.learner_summary.__wrapped__(RequestFactory().get('/'), 'apprenticeship', 125)
        payload = json.loads(response.content)
        self.assertEqual(payload['programmeStartDate'], '2026-09-01')
        self.assertEqual(payload['programmeEndDate'], '2027-09-01')
        self.assertEqual(payload['organization'], 'Example Organization')
        self.assertNotIn('components', payload)
        self.assertNotIn('learning_plan', model.all_learners.only.call_args.args)
        graph.assert_not_called()

    def build(self, compact, refreshed_ksbs, *, quiz_view=False):
        component = {"module": "Module", "week": None, "component": "Reading",
                     "expectedOtjh": None, "contentHtml": None, "hasReadingContent": True,
                     "reflectionRequired": False, "ksbMappingCount": 0}
        profile = SimpleNamespace(pk=248, ksbs=[], enrolment_id=125)
        with ExitStack() as stack:
            work = {}
            for name in ("advance_learner", "_apply_cohort_schedule",
                         "persist_live_otjh_snapshot", "_apply_live_otjh_snapshot"):
                work[name] = stack.enter_context(patch.object(detail, name))
            install = stack.enter_context(patch.object(detail, "install_canonical_training_plan", return_value=[]))
            install_progress = stack.enter_context(patch.object(detail, "install_canonical_training_plan_progress", return_value=[]))
            resolve = stack.enter_context(patch.object(detail, "_active_profile_for_source", return_value=profile))
            stack.enter_context(patch.object(detail, "_linked_profile_ids", return_value=()))
            stack.enter_context(patch("learner_api.active_users.refresh_learner_ksb_snapshot", return_value=refreshed_ksbs))
            stack.enter_context(patch.object(detail, "to_learner_detail", return_value={
                "modules": ["Module"], "week": [], "components": [component], "quizAttempts": [{"grade": 1}]}))
            effective_plan = [{"moduleId": "GROUP-NEW"}]
            stack.enter_context(patch.object(detail, "effective_training_plan", return_value=effective_plan))
            stack.enter_context(patch.object(detail, "access_gate", return_value={"blocked": False}))
            master = stack.enter_context(patch.object(
                detail, "_resolve_from_master", side_effect=lambda m, w, c, **kw: (m, w, c),
            ))
            stack.enter_context(patch.object(detail, "_annotate_otjh", return_value=([component], 0)))
            quizzes = stack.enter_context(patch.object(
                detail, "_append_week_quizzes", side_effect=lambda w, c, **kw: (w, c),
            ))
            replacement_read = stack.enter_context(patch(
                "learner_api.progress_transfer_store.read_state", return_value={"items": []}))
            totals = stack.enter_context(patch.object(detail, "_live_otjh_snapshot", return_value={}))
            source = SimpleNamespace(programme="", attendance_type="Recorded")
            result = detail.build_learner_detail(
                source, 125, compact=compact, read_only=quiz_view, quiz_view=quiz_view,
            )
            if quiz_view:
                totals.assert_not_called()
                for task in work.values():
                    if task is not work["_apply_cohort_schedule"]:
                        task.assert_not_called()
            # Annotation and retained-history projection each read the scoped
            # state on this non-optimized detail path.
            self.assertEqual(replacement_read.call_args_list, [call(125), call(125)])
            (install_progress if compact else install).assert_called_once_with(source, profile)
            (install if compact else install_progress).assert_not_called()
            self.resolved_plan = master.call_args.kwargs["assigned_modules"]
            self.quiz_plan = quizzes.call_args.kwargs["assigned_modules"]
        return result, resolve.call_count

    def test_compact_payload_preserves_required_nulls_false_zero_and_progress(self):
        result, calls = self.build(True, [])
        component = result["components"][0]
        self.assertNotIn("contentHtml", component)
        self.assertIsNone(component["expectedOtjh"])
        self.assertIsNone(component["week"])
        self.assertIs(component["reflectionRequired"], False)
        self.assertEqual(component["ksbMappingCount"], 0)
        self.assertEqual(result["quizAttempts"], [{"grade": 1}])
        self.assertEqual(result["attendanceType"], "Recorded")
        self.assertEqual(calls, 1)

    def test_refresh_still_reloads_a_changed_ksb_assignment(self):
        _, calls = self.build(True, [{"code": "K1"}])
        self.assertEqual(calls, 2)

    def test_existing_full_response_keeps_nullable_fields(self):
        result, _ = self.build(False, [])
        self.assertIn("contentHtml", result["components"][0])

    def test_effective_plan_drives_live_components_and_quizzes(self):
        self.build(True, [])
        self.assertEqual(self.resolved_plan, [{"moduleId": "GROUP-NEW"}])
        self.assertEqual(self.quiz_plan, self.resolved_plan)

    def test_selected_reading_stays_scoped_to_assigned_modules_and_parameterized(self):
        cursor = ScriptedCursor([[("C1", "<p>Selected reading</p>")]])
        selected = "C1' OR true --"
        with patch.object(detail, "connections", {"enrolment": ScriptedConnection(cursor)}), \
                patch.object(detail, "effective_training_plan", return_value=[{"moduleId": "M1"}]), \
                patch.object(cursor, "execute", wraps=cursor.execute) as execute:
            result = detail._reading_content(SimpleNamespace(), selected)
        sql, params = execute.call_args.args
        self.assertNotIn(selected, sql)
        self.assertIn("c.module_catalogue_id=ANY(%s)", sql)
        self.assertIn("lower(btrim(coalesce(m.status, ''))) <> 'inactive'", sql)
        # A deleted week or component shows only as an archived module's own history.
        self.assertIn(visible_child_sql("c"), sql)
        self.assertIn(visible_week_sql("w"), sql)
        self.assertEqual(params, [selected, ["M1"]])
        self.assertEqual(result, {"componentId": "C1", "contentHtml": "<p>Selected reading</p>"})

    def test_unassigned_reading_is_not_returned(self):
        cursor = ScriptedCursor([[]])
        with patch.object(detail, "connections", {"enrolment": ScriptedConnection(cursor)}), \
                patch.object(detail, "effective_training_plan", return_value=[{"moduleId": "M1"}]):
            self.assertIsNone(detail._reading_content(SimpleNamespace(), "C2"))

    def test_empty_assignment_needs_no_content_query(self):
        with patch.object(detail, "effective_training_plan", return_value=[]):
            self.assertIsNone(detail._reading_content(SimpleNamespace(), "C1"))

    def test_quiz_read_preserves_requirements_and_results_without_dashboard_work(self):
        result, _ = self.build(True, [], quiz_view=True)
        self.assertIs(result['components'][0]['reflectionRequired'], False)
        self.assertEqual(result['quizAttempts'], [{'grade': 1}])
        self.assertEqual(self.resolved_plan, self.quiz_plan)

    def test_quiz_projection_is_scoped_to_the_requested_learner(self):
        source = SimpleNamespace()
        model = MagicMock()
        model.all_learners.defer.return_value = model.all_learners
        model.all_learners.get.return_value = source
        with patch.object(detail, 'SOURCE_MODELS', {'commercial': model}), patch.object(
            detail, 'build_learner_detail', return_value={'components': []}
        ) as build:
            response = detail.learner_detail.__wrapped__(
                RequestFactory().get('/?content=quiz'), 'commercial', 101,
            )
        self.assertEqual(response.status_code, 200)
        model.all_learners.defer.assert_called_once_with('learning_plan', 'training_plan', 'free_courses')
        model.all_learners.get.assert_called_once_with(pk=101)
        build.assert_called_once_with(source, 101, compact=True, read_only=True, quiz_view=True,
                                      optimize_quiz_read=True)

    def test_quiz_reuses_selected_hours_without_changing_totals_or_legacy_fallback(self):
        components = [
            {'componentId': 'C1'}, {'componentId': 'C2'}, {'componentId': 'C3'},
            {'componentId': 'Q', 'isQuiz': True}, {'componentId': 'MISSING'},
            {'module': 'Legacy', 'week': 'Week 1', 'component': 'Read'},
        ]
        known = {'C1': 1.5, 'C2': 0, 'C3': None, 'Q': 2}
        with patch.object(detail, '_otjh_by_component_id', return_value={'MISSING': .25}) as read, patch.object(
            detail, '_otjh_by_legacy_title', return_value={('Legacy', 'Week 1', 'Read'): .5}
        ):
            actual, total = detail._annotate_otjh(components, known_by_id=known)
        read.assert_called_once_with(components[4:])
        self.assertEqual([item['expectedOtjh'] for item in actual], [1.5, 0, None, 2, .25, .5])
        self.assertEqual(total, 2.25)
        self.assertEqual(known, {'C1': 1.5, 'C2': 0, 'C3': None, 'Q': 2})
