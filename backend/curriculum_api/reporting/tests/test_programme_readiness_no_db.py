"""No database, network or provider access: assigned-plan reporting contracts."""
import unittest
from unittest.mock import Mock

from curriculum_api.catalogue.domain.values import clean_str
from curriculum_api.directory.application.assigned_reads import assigned_learners_for_programme
from curriculum_api.ksb_coverage import float_weight, normalise_code, ksb_sort_key
from curriculum_api.progress_errors import LearnerProgressUnavailable
from curriculum_api.reporting.application.assigned_plans import assigned_plans_for_scope
from curriculum_api.reporting.application.activity import learner_consumption_payload
from curriculum_api.reporting.application.achievement import _achievement_projection, _achievement_query
from curriculum_api.reporting.application.supplementary import learner_progress_ksb_totals, progress_evidence_index
from curriculum_api.reporting.domain.hours_values import scope_authored_plan, learner_plans_for_scope, apply_reflection_otjh_to_learners
from curriculum_api.reporting.domain.planned_content import active_planned_content
from curriculum_api.reporting.domain.programme_readiness import programme_readiness
from curriculum_api.reporting.domain.source_values import merge_ksb_totals, scope_ksb_achievement
from curriculum_api.reporting.domain.source_values import ksb_type_family, split_ksb_source
from learner_api.learning_plans.domain.membership_policy import members_for_lineages


class ProgrammeReadinessTests(unittest.TestCase):
    def setUp(self):
        self.modules = [
            {'module_catalogue_id': 'M1', 'programme_id': 'P', 'cohort_id': 'C', 'group_id': 'G1', 'group_name': 'Same'},
            {'module_catalogue_id': 'M2', 'programme_id': 'P', 'cohort_id': 'C', 'group_id': 'G2', 'group_name': 'Same'},
        ]
        self.components = [
            {'id': 'C1', 'module_catalogue_id': 'M1', 'week_id': 'W1', 'expected_otjh': 2},
            {'id': 'C2', 'module_catalogue_id': 'M2', 'week_id': 'W2', 'expected_otjh': 8},
        ]
        self.coverage = [{'code': 'K1', 'raw_total_weight': 100, 'mappings': [
            {'module_id': 'M1', 'weight': 20}, {'module_id': 'M2', 'weight': 80},
        ]}]
        self.plan = scope_authored_plan(self.modules, self.components, self.coverage)
        self.learners = [{'id': 1, 'completedHours': 1, 'status': 'active'},
                         {'id': 2, 'completedHours': 2, 'status': 'withdrawn'}]

    def assigned(self, facts):
        return assigned_plans_for_scope(self.plan, self.learners, read_facts=lambda *_: facts,
                                        members_for_lineages=members_for_lineages, build_plans=learner_plans_for_scope)

    def test_duplicate_group_names_never_merge_plan_buckets(self):
        self.assertEqual(self.plan['otjhByGroup'], {'G1': 2, 'G2': 8})
        self.assertEqual(self.plan['ksbByGroup'], {'G1': {'K1': 20}, 'G2': {'K1': 80}})

    def test_saved_plan_overrides_placement_all_statuses_retained(self):
        plans = self.assigned([
            {'id': 1, 'programme_id': 'P', 'cohort_id': 'C', 'group_id': 'G1', 'explicit': True, 'module_ids': ['M2']},
            {'id': 2, 'programme_id': 'P', 'cohort_id': 'C', 'group_id': 'G1', 'explicit': False},
        ])
        result = programme_readiness('P', self.learners, plans, {1: {'K1': 40}, 2: {'K1': 20}}, has_ksb_source=True)
        self.assertEqual(plans[1]['moduleIds'], ['M2'])
        self.assertEqual(plans[2]['moduleIds'], ['M1'])
        self.assertEqual(result['otjhReadiness']['plannedTotal'], 10)
        self.assertEqual(result['otjhReadiness']['progressPercentage'], 30)
        self.assertEqual(result['ksbReadiness']['expectedWeight'], 100)
        self.assertEqual(result['ksbReadiness']['progressPercentage'], 60)
        self.assertEqual(result['ksbReadiness']['fullyAchievedKsbCount'], 0)

    def test_missing_assignment_does_not_borrow_whole_programme(self):
        plans = self.assigned([{'id': 1, 'explicit': True, 'module_ids': ['OTHER']}, {'id': 2}])
        result = programme_readiness('P', self.learners, plans, {}, has_ksb_source=True)
        self.assertIsNone(result['otjhReadiness']['plannedTotal'])
        self.assertIsNone(result['ksbReadiness']['progressPercentage'])
        self.assertEqual(result['otjhReadiness']['unassignedLearnerCount'], 2)

    def test_missing_membership_fact_raises_instead_of_empty_plan(self):
        with self.assertRaises(LearnerProgressUnavailable):
            self.assigned([{'id': 1}])

    def test_manual_module_does_not_inherit_placement(self):
        self.plan['moduleRows'][0]['learner_roster_mode'] = 'manual'
        plans = self.assigned([{'id': 1, 'programme_id': 'P', 'cohort_id': 'C', 'group_id': 'G1'}, {'id': 2}])
        self.assertEqual(plans[1]['state'], 'unavailable')

    def test_null_hours_are_unknown_and_real_zero_is_known(self):
        plans = learner_plans_for_scope(self.plan, [{'id': 1, 'assignedModuleIds': ['M1']}])
        unknown = programme_readiness('P', [{'id': 1, 'completedHours': None}], plans, {}, has_ksb_source=True)
        zero = programme_readiness('P', [{'id': 1, 'completedHours': 0}], plans, {}, has_ksb_source=True)
        self.assertIsNone(unknown['otjhReadiness']['completedTotal'])
        self.assertEqual(unknown['otjhReadiness']['reason'], 'missing_completed_hours')
        self.assertEqual(zero['otjhReadiness']['progressPercentage'], 0)

    def test_roster_projection_preserves_null_hours_and_explicit_zero(self):
        rows = assigned_learners_for_programme('P', read_programme_profiles=lambda *_a, **_k: [
            {'id': 1, 'completed_hours': None, 'planned_hours': 0, 'target_hours': None, 'progress_hours': 0},
        ], clean_str=clean_str, float_weight=float_weight, normalise=lambda value: str(value).lower())
        self.assertIsNone(rows[0]['completedHours'])
        self.assertEqual(rows[0]['plannedHours'], 0)
        self.assertIsNone(rows[0]['targetHours'])
        self.assertEqual(rows[0]['progressHours'], 0)

    def test_missing_component_hours_do_not_invent_target(self):
        self.components[0]['expected_otjh'] = None
        plan = scope_authored_plan(self.modules, self.components, self.coverage)
        plans = learner_plans_for_scope(plan, [{'id': 1, 'assignedModuleIds': ['M1']}])
        result = programme_readiness('P', self.learners[:1], plans, {}, has_ksb_source=True)
        self.assertEqual(result['otjhReadiness']['reason'], 'missing_planned_hours')
        self.assertIsNone(result['otjhReadiness']['plannedTotal'])

    def test_missing_source_is_unavailable_even_when_mappings_exist(self):
        plans = learner_plans_for_scope(self.plan, [{'id': 1, 'assignedModuleIds': ['M1']}])
        result = programme_readiness('P', self.learners[:1], plans, {}, has_ksb_source=False)
        self.assertEqual(result['ksbReadiness']['reason'], 'missing_ksb_source')
        self.assertIsNone(result['ksbReadiness']['expectedWeight'])

    def test_retired_content_excluded_from_plan(self):
        modules = self.modules + [{'module_catalogue_id': 'OLD', 'status': 'inactive'}]
        weeks = [{'id': 'W1', 'module_catalogue_id': 'M1', 'status': 'inactive'}, {'id': 'W2', 'module_catalogue_id': 'M2'}]
        result = active_planned_content(modules, weeks, self.components, [{'component_id': 'C1'}, {'component_id': 'C2'}])
        self.assertEqual([row['id'] for row in result[2]], ['C2'])
        self.assertEqual(result[3], [{'component_id': 'C2'}])

    def test_reflection_hours_never_fill_missing_programme_hours(self):
        learners = [{'id': 1, 'completedHours': None, 'plannedHours': None}]
        apply_reflection_otjh_to_learners(learners, [{'learnerId': 1, 'submissionId': 1, 'actualOtjh': 5, 'expectedOtjh': 8}])
        self.assertIsNone(learners[0]['completedHours'])
        self.assertIsNone(learners[0]['plannedHours'])
        self.assertEqual(learners[0]['reflectionActualOtjh'], 5)

    def consumption(self, expected):
        return learner_consumption_payload(self.learners[:1], self.coverage, {1: {'K1': 40, 'K2': 999}}, {},
                                           expected_by_learner={1: expected}, coverage_normalise_code=normalise_code,
                                           float_weight=float_weight, ksb_sort_key=ksb_sort_key, merge_ksb_totals=merge_ksb_totals)

    def test_unknown_expectation_remains_null_even_with_real_achievement(self):
        rows = self.consumption(None)
        self.assertEqual(rows[0]['consumedWeightTotal'], 1039)
        self.assertIsNone(rows[0]['expectedWeightTotal'])
        self.assertTrue(all(row['expectedWeight'] is None for row in rows[0]['ksbs']))
        summary = scope_ksb_achievement(self.coverage, rows, self.learners[:1], self.plan, {1: {'state': 'unavailable'}})
        self.assertIsNone(summary['progressPercentage'])
        self.assertIsNone(summary['byType'][0]['expectedWeightTotal'])

    def test_extra_historical_achievement_cannot_inflate_plan_percentage(self):
        row = self.consumption({'K1': 80})[0]
        self.assertEqual(row['progressPercentage'], 50)
        self.assertEqual(row['consumedWeightTotal'], 1039)

    def test_progress_read_errors_never_mean_zero_achievement(self):
        dependencies = dict(clean_str=clean_str, compact_progress_totals=lambda: Mock(side_effect=RuntimeError('offline')),
                            coverage_normalise_code=normalise_code, float_weight=float_weight, logger=Mock(),
                            progress_counts_as_achieved=lambda **_: True, progress_source_available=lambda: True,
                            progress_total_rows=Mock(side_effect=RuntimeError('offline')))
        for compact in (False, True):
            with self.subTest(compact=compact), self.assertRaises(LearnerProgressUnavailable):
                learner_progress_ksb_totals([1], ['K1'], compact=compact, **dependencies)
        dependencies['progress_source_available'] = lambda: False
        with self.assertRaises(LearnerProgressUnavailable):
            learner_progress_ksb_totals([1], ['K1'], **dependencies)

    def test_evidence_read_failure_differs_from_no_evidence(self):
        with self.assertRaises(LearnerProgressUnavailable):
            progress_evidence_index([1], clean_str=clean_str, evidence_rows=lambda _: None, unique=lambda rows: rows)
        self.assertEqual(progress_evidence_index([1], clean_str=clean_str, evidence_rows=lambda _: [], unique=lambda rows: rows), {})


class AchievementFilterTests(unittest.TestCase):
    def project(self, query, *, source=('standard', 'STD')):
        return _achievement_projection({
            'coverage': {'items': [
                {'code': 'K1', 'description': 'Knowledge outcome'}, {'code': 'S1', 'description': 'Skill outcome'},
            ]},
            'assignedLearners': [{'id': 1, 'cohortId': 'C1', 'cohort': 'Shared', 'groupId': 'G1', 'group': 'Shared'}],
            'consumptionSources': {'progress': [{'learnerId': 1, 'code': 'K1', 'countsTowardAchievement': True,
                                                 'scopeStatus': 'in_scope', 'weight': 10, 'componentId': 'C'}]},
        }, query, 'P', _achievement_query=lambda q, name, *aliases: _achievement_query(q, name, *aliases, clean_str=clean_str),
            clean_str=clean_str, coverage_normalise_code=normalise_code, float_weight=float_weight,
            ksb_type_family=ksb_type_family, programme_row_ksb_source=lambda _: source,
            source_display_metadata=lambda *_: {}, split_ksb_source=split_ksb_source)

    def test_definition_filters_apply_before_paging_even_with_zero_consumptions(self):
        for query in ({'search': 'Skill'}, {'ksb_type': 'skill'}, {'ksb_id': 'S1'}):
            with self.subTest(query=query):
                result, error = self.project(query)
                self.assertIsNone(error)
                self.assertEqual([row['code'] for row in result['items']], ['S1'])
                self.assertEqual(result['ksbPagination']['total'], 1)
                self.assertEqual(result['summary']['appliedKsbCount'], 2)

    def test_current_placement_filters_accept_ids_only(self):
        result, _ = self.project({'group_id': 'Shared'})
        self.assertEqual(result['summary']['consumptionCount'], 0)
        result, _ = self.project({'group_id': 'G1', 'cohort_id': 'C1'})
        self.assertEqual(result['summary']['consumptionCount'], 1)

    def test_undated_history_is_not_falsely_inside_a_requested_date_range(self):
        result, _ = self.project({'date_from': '2026-01-01'})
        self.assertEqual(result['summary']['consumptionCount'], 0)

    def test_missing_applied_source_returns_explicit_error(self):
        result, error = self.project({}, source=('', ''))
        self.assertIsNone(result)
        self.assertEqual(error[1], 409)


if __name__ == '__main__':
    unittest.main()
