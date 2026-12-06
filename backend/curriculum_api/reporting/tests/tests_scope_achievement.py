"""Scope-level achievement roll-ups: Programme -> Cohort -> Group -> Module.

The behaviour under test is the one the Curriculum workspace now depends on at
every level of the hierarchy:

* a scope's achievement is computed from the components *inside that scope*, so a
  cohort is never handed the whole programme's consumption;
* activity that cannot be attributed to a component counts only at programme
  level, where it is at least in the right place, and never below it;
* achieved OTJH credits the learner's own declared hours where a reflection
  exists and the component's expectation where the activity completed without
  one — reporting either alone under-counts;
* achieved KSB weight is capped per learner against the authored weight, so a
  percentage cannot exceed 100 while the uncapped sum stays visible.
"""
from curriculum_api.catalogue.tests.parity.composition_test_support import composition_fixture

from unittest.mock import patch

from django.test import SimpleTestCase

from curriculum_api import views
from curriculum_api.reporting.domain.hours_values import learner_plans_for_scope


PROGRESS_COLUMNS = [
    'learner_id', 'progress_id', 'kind', 'component_ref', 'component_type',
    'quiz_ref', 'submitted_at', 'reported_time', 'feedback', 'passed',
    'programme_ref', 'cohort_ref', 'group_ref', 'module_ref', 'week_ref',
    'progress_expected_otjh', 'component_expected_otjh',
    'resolved_component_title', 'live_module_title', 'live_week_title',
    'live_module_catalogue_id', 'module_found', 'module_deleted',
    'ksb_codes', 'ksb_weights', 'ksb_classes',
]


def progress_row(*, learner_id=19, progress_id=100, component_ref='COMP-IN',
                 code='K1', weight=50, passed=True, expected_otjh=2):
    codes = [code] if code is not None else None
    weights = [weight] if code is not None else None
    classes = ['hard'] if code is not None else None
    return (
        learner_id, progress_id, 'assignment', component_ref, 'assignment',
        None, None, '2 hours', 'Reflection text', passed, '', '', '',
        'MOD-1', 'WEEK-1', expected_otjh, expected_otjh, 'Activity',
        'Module One', 'Week 1', 'MOD-1' if component_ref else None,
        bool(component_ref), False, codes, weights, classes,
    )


class FakeCursor:
    def __init__(self, columns, rows):
        self.description = [(name,) for name in columns]
        self._rows = list(rows)
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchall(self):
        return list(self._rows)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class FakeConnection:
    vendor = 'postgresql'

    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor


class ProgressScopeFilterTests(SimpleTestCase):
    """``component_ids`` is what makes a cohort's number its own."""

    def _run(self, rows, component_ids=(), include_unattributed=True, restrict=None):
        restrict = (not include_unattributed) if restrict is None else restrict
        cursor = FakeCursor(PROGRESS_COLUMNS, rows)
        with composition_fixture(views, 'connection', FakeConnection(cursor)):
            with composition_fixture(views, 'learner_schema_table_exists', return_value=True):
                return views.learner_progress_ksb_consumption(
                    [19], ['K1'], list(component_ids), include_unattributed,
                    restrict_to_components=restrict,
                )

    def test_without_a_scope_every_activity_counts(self):
        totals, achieved, excluded = self._run([progress_row()])

        self.assertEqual(totals, {19: {'K1': 50.0}})
        self.assertEqual(achieved[0]['scopeStatus'], 'in_scope')
        self.assertEqual(excluded, [])

    def test_an_activity_outside_the_scope_is_reported_not_summed(self):
        totals, achieved, excluded = self._run(
            [progress_row(component_ref='COMP-ELSEWHERE')], component_ids=['COMP-IN'],
        )

        self.assertEqual(totals, {})
        self.assertEqual(achieved, [])
        self.assertEqual(len(excluded), 1)
        self.assertEqual(excluded[0]['scopeStatus'], 'out_of_scope')
        # It is real achievement, so the exclusion must not read as a failure.
        self.assertEqual(excluded[0]['achievementStatus'], 'achieved')
        self.assertFalse(excluded[0]['countsTowardAchievement'])

    def test_an_activity_inside_the_scope_still_counts(self):
        totals, achieved, _excluded = self._run(
            [progress_row(component_ref='COMP-IN')], component_ids=['COMP-IN'],
        )

        self.assertEqual(totals, {19: {'K1': 50.0}})
        self.assertEqual(achieved[0]['scopeStatus'], 'in_scope')

    def test_activity_with_no_component_counts_only_at_programme_level(self):
        """The widest scope may keep it; anything narrower would be a guess."""
        rows = [progress_row(component_ref='')]

        totals, achieved, _excluded = self._run(
            rows, component_ids=['COMP-IN'], include_unattributed=True,
        )
        self.assertEqual(totals, {19: {'K1': 50.0}})
        self.assertEqual(achieved[0]['scopeStatus'], 'unattributed')

        totals, achieved, excluded = self._run(
            rows, component_ids=['COMP-IN'], include_unattributed=False,
        )
        self.assertEqual(totals, {})
        self.assertEqual(achieved, [])
        self.assertEqual(excluded[0]['scopeStatus'], 'unattributed')


    def test_a_scope_with_no_components_credits_nothing(self):
        """An empty component list means "nothing is here", not "no filter".

        Without this a cohort that has authored no components yet was credited
        with everything its learners did anywhere on the programme.
        """
        totals, achieved, excluded = self._run(
            [progress_row()], component_ids=[], include_unattributed=False,
        )

        self.assertEqual(totals, {})
        self.assertEqual(achieved, [])
        self.assertEqual(excluded[0]['scopeStatus'], 'out_of_scope')

    def test_a_programme_with_no_linked_modules_still_credits_its_learners(self):
        """The widest scope keeps the old behaviour: no filter to apply."""
        totals, achieved, _excluded = self._run(
            [progress_row()], component_ids=[], include_unattributed=True,
        )

        self.assertEqual(totals, {19: {'K1': 50.0}})
        self.assertEqual(achieved[0]['scopeStatus'], 'in_scope')


class ScopeAuthoredPlanTests(SimpleTestCase):
    """A module belongs to one group, so a scope total is not a learner total."""

    MODULES = [
        {'module_catalogue_id': 'MOD-A1', 'group_id': 'G-A1', 'group_name': 'A1'},
        {'module_catalogue_id': 'MOD-A2', 'group_id': 'G-A2', 'group_name': 'A2'},
    ]
    COMPONENTS = [
        {'id': 'C1', 'module_catalogue_id': 'MOD-A1', 'expected_otjh': 3},
        {'id': 'C2', 'module_catalogue_id': 'MOD-A1', 'expected_otjh': 2},
        {'id': 'C3', 'module_catalogue_id': 'MOD-A2', 'expected_otjh': 5},
    ]
    COVERAGE = [{
        'code': 'K1',
        'raw_total_weight': 100,
        'mappings': [
            {'module_id': 'MOD-A1', 'group_name': 'A1', 'weight': 50},
            {'module_id': 'MOD-A2', 'group_name': 'A2', 'weight': 50},
        ],
    }]

    def test_otjh_and_weight_are_split_by_the_delivering_group(self):
        plan = views.scope_authored_plan(self.MODULES, self.COMPONENTS, self.COVERAGE)

        self.assertEqual(plan['scopeOtjh'], 10)
        self.assertEqual(plan['otjhByGroup']['G-A1'], 5)
        self.assertEqual(plan['otjhByGroup']['G-A2'], 5)
        self.assertEqual(plan['scopeKsbWeights']['K1'], 100)
        self.assertEqual(plan['ksbByGroup']['G-A1']['K1'], 50)
        self.assertEqual(plan['ksbByGroup']['G-A2']['K1'], 50)

    def test_a_learner_is_measured_against_their_own_group(self):
        plan = views.scope_authored_plan(self.MODULES, self.COMPONENTS, self.COVERAGE)
        learner_plan = views.learner_authored_plan(
            plan, {'groupId': 'G-A1', 'assignedModuleIds': ['MOD-A1']},
        )

        self.assertEqual(learner_plan['basis'], 'assigned_modules')
        self.assertEqual(learner_plan['otjh'], 5)
        self.assertEqual(learner_plan['ksbWeights'], {'K1': 50})

    def test_a_learner_without_a_canonical_assignment_is_unavailable(self):
        plan = views.scope_authored_plan(self.MODULES, self.COMPONENTS, self.COVERAGE)
        learner_plan = views.learner_authored_plan(
            plan, {'groupId': 'G-NOWHERE', 'assignedModuleIds': []},
        )

        self.assertEqual(learner_plan['basis'], 'unavailable')
        self.assertIsNone(learner_plan['otjh'])


class ScopeOtjhSummaryTests(SimpleTestCase):
    MODULES = [{'module_catalogue_id': 'MOD-A1', 'group_name': 'A1'}]
    COMPONENTS = [
        {'id': 'C1', 'module_catalogue_id': 'MOD-A1', 'expected_otjh': 3},
        {'id': 'C2', 'module_catalogue_id': 'MOD-A1', 'expected_otjh': 2},
    ]
    LEARNERS = [
        {'id': 19, 'name': 'Amelia Hart', 'email': 'a@example.com', 'cohort': 'C1', 'group': 'A1',
         'assignedModuleIds': ['MOD-A1']},
        {'id': 20, 'name': 'Ben Carter', 'email': 'b@example.com', 'cohort': 'C1', 'group': 'A1',
         'assignedModuleIds': ['MOD-A1']},
    ]

    def _plan(self):
        return views.scope_authored_plan(self.MODULES, self.COMPONENTS, [])

    def _summary(self, activities):
        plan = self._plan()
        learner_plans = learner_plans_for_scope(plan, self.LEARNERS)
        return views.scope_otjh_summary(plan, learner_plans, self.LEARNERS, activities)

    def test_planned_otjh_is_the_group_component_total_per_learner(self):
        summary = self._summary([])

        self.assertEqual(summary['authoredTotal'], 5)
        self.assertEqual(summary['plannedPerLearner'], 5)
        self.assertEqual(summary['plannedTotal'], 10)
        self.assertEqual(summary['achievedTotal'], 0)
        self.assertEqual(summary['progressPercentage'], 0)

    def test_declared_hours_are_credited_when_a_reflection_exists(self):
        summary = self._summary([{
            'learnerId': 19, 'countsTowardAchievement': True, 'scopeStatus': 'in_scope',
            'expectedOtjh': 3, 'actualOtjh': 4,
        }])

        self.assertEqual(summary['declaredTotal'], 4)
        self.assertEqual(summary['achievedTotal'], 4)
        self.assertEqual(summary['creditedFromExpectedTotal'], 0)

    def test_expected_hours_are_credited_when_no_reflection_declared_them(self):
        """A quiz that carries no reflection still delivered its hours."""
        summary = self._summary([{
            'learnerId': 19, 'countsTowardAchievement': True, 'scopeStatus': 'in_scope',
            'expectedOtjh': 3, 'actualOtjh': None,
        }])

        self.assertEqual(summary['declaredTotal'], 0)
        self.assertEqual(summary['achievedTotal'], 3)
        self.assertEqual(summary['creditedFromExpectedTotal'], 3)

    def test_failed_and_out_of_scope_activity_contributes_no_hours(self):
        summary = self._summary([
            {'learnerId': 19, 'countsTowardAchievement': False, 'scopeStatus': 'in_scope',
             'expectedOtjh': 3, 'actualOtjh': 3},
            {'learnerId': 19, 'countsTowardAchievement': True, 'scopeStatus': 'out_of_scope',
             'expectedOtjh': 3, 'actualOtjh': 3},
        ])

        self.assertEqual(summary['achievedTotal'], 0)
        self.assertEqual(summary['completedActivityCount'], 0)

    def test_every_assigned_learner_gets_a_row_even_with_no_activity(self):
        summary = self._summary([])

        self.assertEqual([row['learnerId'] for row in summary['learners']], [19, 20])
        self.assertEqual(summary['learners'][0]['plannedOtjh'], 5)
        self.assertEqual(summary['learners'][0]['plannedBasis'], 'assigned_modules')
        self.assertEqual(summary['learners'][0]['achievedOtjh'], 0)

    def test_progress_percentage_cannot_exceed_one_hundred(self):
        summary = self._summary([{
            'learnerId': 19, 'countsTowardAchievement': True, 'scopeStatus': 'in_scope',
            'expectedOtjh': 3, 'actualOtjh': 500,
        }])

        self.assertEqual(summary['achievedTotal'], 500)
        self.assertEqual(summary['progressPercentage'], 100)

    def test_two_groups_do_not_inflate_a_learners_denominator(self):
        """The bug this replaced: a cohort's own total read as one learner's."""
        modules = [
            {'module_catalogue_id': 'MOD-A1', 'group_name': 'A1'},
            {'module_catalogue_id': 'MOD-A2', 'group_name': 'A2'},
        ]
        components = [
            {'id': 'C1', 'module_catalogue_id': 'MOD-A1', 'expected_otjh': 5},
            {'id': 'C2', 'module_catalogue_id': 'MOD-A2', 'expected_otjh': 5},
        ]
        learners = [
            {'id': 19, 'group': 'A1', 'assignedModuleIds': ['MOD-A1']},
            {'id': 20, 'group': 'A2', 'assignedModuleIds': ['MOD-A2']},
        ]
        plan = views.scope_authored_plan(modules, components, [])
        learner_plans = learner_plans_for_scope(plan, learners)
        summary = views.scope_otjh_summary(plan, learner_plans, learners, [{
            'learnerId': 19, 'countsTowardAchievement': True, 'scopeStatus': 'in_scope',
            'expectedOtjh': 5, 'actualOtjh': 5,
        }])

        self.assertEqual(summary['authoredTotal'], 10)
        # Each learner is assigned 5h, not the cohort's 10h.
        self.assertEqual(summary['plannedTotal'], 10)
        self.assertEqual(summary['learners'][0]['plannedOtjh'], 5)
        self.assertEqual(summary['learners'][0]['progressPercentage'], 100)


class LearnerActivityPlanTests(SimpleTestCase):
    MODULES = [
        {'module_catalogue_id': 'MOD-A1', 'title': 'Module A1', 'group_name': 'A1'},
        {'module_catalogue_id': 'MOD-A2', 'title': 'Module A2', 'group_name': 'A2'},
    ]
    COMPONENTS = [
        {'id': 'C1', 'module_catalogue_id': 'MOD-A1', 'week_id': 'W1', 'title': 'Reading one', 'type': 'reading', 'expected_otjh': 2, 'points': 10, 'display_order': 1},
        {'id': 'C2', 'module_catalogue_id': 'MOD-A2', 'week_id': 'W2', 'title': 'Quiz two', 'type': 'quiz', 'expected_otjh': 1, 'points': 20, 'display_order': 1},
    ]
    WEEKS = [{'id': 'W1', 'title': 'Week 1'}, {'id': 'W2', 'title': 'Week 2'}]

    def test_assigned_component_without_progress_is_not_started(self):
        learners = [{'id': 19, 'name': 'Amelia', 'email': 'a@example.com', 'group': 'A1',
                     'assignedModuleIds': ['MOD-A1']}]
        plan = views.scope_authored_plan(self.MODULES, self.COMPONENTS, [])
        rows = views.learner_activity_plan(learners, self.COMPONENTS, self.MODULES, self.WEEKS, [], plan)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['componentId'], 'C1')
        self.assertEqual(rows[0]['calculatedStatus'], 'not_started')
        self.assertIsNone(rows[0]['progressId'])
        self.assertEqual(rows[0]['points'], 10)

    def test_history_links_to_plan_and_completed_status(self):
        learners = [{'id': 19, 'name': 'Amelia', 'email': 'a@example.com', 'group': 'A1',
                     'assignedModuleIds': ['MOD-A1']}]
        plan = views.scope_authored_plan(self.MODULES, self.COMPONENTS, [])
        activities = [{'progressId': 44, 'learnerId': 19, 'componentId': 'C1', 'progressStatus': 'achieved', 'submittedAt': '2026-10-06T09:00:00Z', 'countsTowardAchievement': True, 'scopeStatus': 'in_scope'}]
        rows = views.learner_activity_plan(learners, self.COMPONENTS, self.MODULES, self.WEEKS, activities, plan)
        self.assertEqual(rows[0]['calculatedStatus'], 'completed')
        self.assertEqual(rows[0]['progressId'], 44)
        self.assertEqual(rows[0]['progressIds'], [44])

    def test_group_plan_does_not_assign_another_groups_components(self):
        learners = [{'id': 19, 'name': 'Amelia', 'email': 'a@example.com', 'group': 'A1',
                     'assignedModuleIds': ['MOD-A1']}]
        plan = views.scope_authored_plan(self.MODULES, self.COMPONENTS, [])
        rows = views.learner_activity_plan(learners, self.COMPONENTS, self.MODULES, self.WEEKS, [], plan)
        self.assertEqual([row['componentId'] for row in rows], ['C1'])


class ScopeKsbAchievementTests(SimpleTestCase):
    COVERAGE = [
        {
            'code': 'K1', 'title': 'Know one', 'ksb_type': 'knowledge', 'raw_total_weight': 50,
            'mappings': [{'module_id': 'MOD-A1', 'group_name': 'A1', 'weight': 50}],
        },
        {
            'code': 'S2', 'title': 'Skill two', 'ksb_type': 'skill', 'raw_total_weight': 20,
            'mappings': [{'module_id': 'MOD-A1', 'group_name': 'A1', 'weight': 20}],
        },
    ]
    MODULES = [{'module_catalogue_id': 'MOD-A1', 'group_name': 'A1'}]

    def _run(self, consumption, learners, coverage=None):
        coverage = self.COVERAGE if coverage is None else coverage
        plan = views.scope_authored_plan(self.MODULES, [], coverage)
        learners = [
            {**learner, 'assignedModuleIds': learner.get(
                'assignedModuleIds', ['MOD-A1'] if learner.get('group') == 'A1' else [],
            )}
            for learner in learners
        ]
        learner_plans = learner_plans_for_scope(plan, learners)
        return views.scope_ksb_achievement(coverage, consumption, learners, plan, learner_plans)

    @staticmethod
    def _learner(learner_id, group='A1', **codes):
        return {
            'learnerId': learner_id,
            'group': group,
            'consumedWeightTotal': sum(value[0] for value in codes.values()),
            'ksbs': [
                {
                    'code': code,
                    'consumedWeight': value[0],
                    'cappedConsumedWeight': value[1],
                    'declaredReflectionWeight': 0,
                    'status': value[2],
                }
                for code, value in codes.items()
            ],
        }

    def test_expected_weight_is_the_learners_own_group_weight_summed(self):
        learners = [{'id': 19, 'group': 'A1'}, {'id': 20, 'group': 'A1'}, {'id': 21, 'group': 'A1'}]
        result = self._run([], learners)

        self.assertEqual(result['plannedWeightTotal'], 70)
        self.assertEqual(result['expectedWeightTotal'], 210)
        self.assertEqual(result['progressPercentage'], 0)
        self.assertEqual(result['notStartedCount'], 2)

    def test_achieved_weight_is_capped_per_learner_but_reported_uncapped(self):
        learners = [{'id': 19, 'group': 'A1'}]
        result = self._run([self._learner(19, K1=(80, 50, 'complete'))], learners)
        row = next(item for item in result['rows'] if item['code'] == 'K1')

        self.assertEqual(row['achievedWeightTotal'], 80)
        self.assertEqual(row['cappedAchievedWeightTotal'], 50)
        self.assertEqual(row['expectedWeightTotal'], 50)
        self.assertEqual(row['achievementPercentage'], 100)
        self.assertEqual(row['status'], 'complete')

    def test_a_ksb_only_some_learners_reached_reads_as_in_progress(self):
        learners = [{'id': 19, 'group': 'A1'}, {'id': 20, 'group': 'A1'}]
        result = self._run([
            self._learner(19, K1=(50, 50, 'complete')),
            self._learner(20, K1=(0, 0, 'not_started')),
        ], learners)
        row = next(item for item in result['rows'] if item['code'] == 'K1')

        self.assertEqual(row['learnersAchievedCount'], 1)
        self.assertEqual(row['learnersCompleteCount'], 1)
        self.assertEqual(row['status'], 'in_progress')
        self.assertEqual(row['expectedWeightTotal'], 100)
        self.assertEqual(row['achievementPercentage'], 50)

    def test_a_ksb_taught_in_only_one_group_is_judged_against_that_group(self):
        """A KSB one group teaches must not read as the whole cohort failing it."""
        coverage = [{
            'code': 'K1', 'raw_total_weight': 50,
            'mappings': [{'module_id': 'MOD-A1', 'group_name': 'A1', 'weight': 50}],
        }]
        learners = [{'id': 19, 'group': 'A1'}, {'id': 20, 'group': 'A2'}]
        result = self._run([self._learner(19, K1=(50, 50, 'complete'))], learners, coverage)
        row = next(item for item in result['rows'] if item['code'] == 'K1')

        self.assertEqual(row['learnerCount'], 1)
        self.assertIsNone(row['expectedWeightTotal'])
        self.assertEqual(row['status'], 'unavailable')
        self.assertIsNone(row['achievementPercentage'])
        self.assertEqual(result['planState'], 'unavailable')

    def test_a_required_but_unmapped_ksb_is_unmapped_not_unplanned(self):
        """Two different facts: a coverage gap, and a code outside the profile."""
        coverage = [{'code': 'K9', 'raw_total_weight': 0, 'mappings': []}]
        result = self._run([], [{'id': 19, 'group': 'A1'}], coverage)
        row = next(item for item in result['rows'] if item['code'] == 'K9')

        self.assertEqual(row['status'], 'unmapped')
        self.assertEqual(result['unmappedCount'], 1)
        self.assertEqual(result['unplannedCount'], 0)
        self.assertEqual(result['requiredCount'], 1)

    def test_a_consumed_code_the_scope_never_planned_is_reported_as_unplanned(self):
        learners = [{'id': 19, 'group': 'A1'}]
        result = self._run([self._learner(19, B7=(10, 10, 'complete'))], learners)
        row = next(item for item in result['rows'] if item['code'] == 'B7')

        self.assertEqual(row['plannedWeight'], 0)
        self.assertEqual(row['status'], 'unplanned')
        self.assertEqual(result['unplannedCount'], 1)
        # No planned weight means no denominator, not a free 100%.
        self.assertEqual(row['achievementPercentage'], 0)

    def test_rows_are_ordered_knowledge_then_skills_then_behaviours(self):
        coverage = [
            {'code': 'B1', 'raw_total_weight': 5, 'mappings': []},
            {'code': 'S2', 'raw_total_weight': 5, 'mappings': []},
            {'code': 'K10', 'raw_total_weight': 5, 'mappings': []},
            {'code': 'K2', 'raw_total_weight': 5, 'mappings': []},
        ]
        result = self._run([], [{'id': 19, 'group': 'A1'}], coverage)

        self.assertEqual([row['code'] for row in result['rows']], ['K2', 'K10', 'S2', 'B1'])


class LearnerConsumptionExpectedWeightTests(SimpleTestCase):
    """The per-learner denominator follows the learner's own group."""

    COVERAGE = [
        {'code': 'K1', 'raw_total_weight': 100},
        {'code': 'S2', 'raw_total_weight': 40},
    ]
    LEARNERS = [{'id': 19, 'name': 'A', 'group': 'A1'}]

    def test_without_a_per_learner_plan_expected_weight_is_unknown(self):
        rows = views.learner_consumption_payload(self.LEARNERS, self.COVERAGE, {}, {})

        self.assertIsNone(rows[0]['expectedWeightTotal'])

    def test_a_per_learner_plan_replaces_the_scope_total(self):
        rows = views.learner_consumption_payload(
            self.LEARNERS, self.COVERAGE, {}, {},
            expected_by_learner={19: {'K1': 50, 'S2': 20}},
        )

        self.assertEqual(rows[0]['expectedWeightTotal'], 70)
        self.assertEqual(
            {row['code']: row['expectedWeight'] for row in rows[0]['ksbs']},
            {'K1': 50, 'S2': 20},
        )


class LearnerPlanFallbackTests(SimpleTestCase):
    """Two situations that look identical one learner at a time."""

    MODULES = [{'module_catalogue_id': 'MOD-A1', 'group_name': 'A1'}]
    COMPONENTS = [{'id': 'C1', 'module_catalogue_id': 'MOD-A1', 'expected_otjh': 5}]

    def _plan(self):
        return views.scope_authored_plan(self.MODULES, self.COMPONENTS, [])

    def test_a_learner_outside_every_delivering_group_has_nothing_planned(self):
        """Some placements match, so a non-match is a real answer, not a gap."""
        learners = [
            {'id': 19, 'group': 'A1', 'assignedModuleIds': ['MOD-A1']},
            {'id': 20, 'group': 'A2', 'assignedModuleIds': []},
        ]
        plans = learner_plans_for_scope(self._plan(), learners)

        self.assertEqual(plans[19]['basis'], 'assigned_modules')
        self.assertEqual(plans[19]['otjh'], 5)
        self.assertEqual(plans[20]['basis'], 'unavailable')
        self.assertIsNone(plans[20]['otjh'])

    def test_when_no_placement_matches_the_scope_stands_in_and_says_so(self):
        """A label mismatch is not an empty curriculum."""
        learners = [
            {'id': 19, 'group': 'Group One', 'assignedModuleIds': ['MOD-A1']},
            {'id': 20, 'group': 'Group Two', 'assignedModuleIds': ['MOD-A1']},
        ]
        plans = learner_plans_for_scope(self._plan(), learners)

        self.assertEqual({row['basis'] for row in plans.values()}, {'assigned_modules'})
        self.assertEqual(plans[19]['otjh'], 5)

    def test_a_scope_with_no_group_labels_measures_everyone_against_it(self):
        modules = [{'module_catalogue_id': 'MOD-X', 'group_name': ''}]
        plan = views.scope_authored_plan(modules, [
            {'id': 'C1', 'module_catalogue_id': 'MOD-X', 'expected_otjh': 4},
        ], [])
        plans = learner_plans_for_scope(
            plan, [{'id': 19, 'group': '', 'assignedModuleIds': ['MOD-X']}],
        )

        self.assertEqual(plans[19]['basis'], 'assigned_modules')
        self.assertEqual(plans[19]['otjh'], 4)


class ScopePlacementLineageTests(SimpleTestCase):
    """A module borrows the roster of the group that delivers it."""

    MODULE = {
        'module_catalogue_id': 'MOD-1',
        'title': 'Module One',
        'programme_id': 'PROG-1',
        'programme_name': 'Digital Marketer',
        'cohort_id': 'COH-1',
        'cohort_name': 'September 2025',
        'group_id': 'GRP-1',
        'group_name': 'A1',
    }

    def test_a_module_resolves_to_its_group(self):
        with composition_fixture(views, 'resolve_authoring_catalogue_id', return_value='MOD-1'):
            with composition_fixture(views, 'authoring_fetch_all', return_value=[self.MODULE]):
                lineage = views.scope_placement_lineage('module', 'MOD-1')

        self.assertTrue(lineage['found'])
        self.assertEqual(lineage['groupName'], 'A1')
        self.assertEqual(lineage['cohortName'], 'September 2025')
        self.assertEqual(lineage['programmeId'], 'PROG-1')
        self.assertEqual(lineage['placementBasis'], 'group')

    def test_a_module_with_no_group_falls_back_to_its_cohort(self):
        module = {**self.MODULE, 'group_id': '', 'group_name': ''}
        with composition_fixture(views, 'resolve_authoring_catalogue_id', return_value='MOD-1'):
            with composition_fixture(views, 'authoring_fetch_all', return_value=[module]):
                lineage = views.scope_placement_lineage('module', 'MOD-1')

        self.assertEqual(lineage['placementBasis'], 'cohort')

    def test_a_group_resolves_from_the_groups_table(self):
        row = {
            'group_id': 'GRP-1', 'group_name': 'A1',
            'cohort_id': 'COH-1', 'cohort_name': 'September 2025',
            'programme_id': 'PROG-1', 'programme_name': 'Digital Marketer',
        }
        with composition_fixture(views, 'resolve_group_row', return_value=row):
            lineage = views.scope_placement_lineage('group', 'GRP-1')

        self.assertTrue(lineage['found'])
        self.assertEqual(lineage['placementBasis'], 'group')
        self.assertEqual(lineage['groupName'], 'A1')

    def test_an_unknown_scope_record_is_reported_as_not_found(self):
        with composition_fixture(views, 'resolve_cohort_row', return_value=None):
            lineage = views.scope_placement_lineage('cohort', 'nope')

        self.assertFalse(lineage['found'])
        self.assertEqual(lineage['programmeId'], '')


class ScopedRosterTests(SimpleTestCase):
    """Membership is narrowed by stable placement IDs, never display labels."""
    ROSTER = [
        {'id': 1, 'name': 'A', 'cohortId': 'COH-1', 'groupId': 'GRP-1', 'cohort': 'September 2025', 'group': 'A1'},
        {'id': 2, 'name': 'B', 'cohortId': 'COH-1', 'groupId': 'GRP-2', 'cohort': 'September 2025', 'group': 'A2'},
        {'id': 3, 'name': 'C', 'cohortId': 'COH-2', 'groupId': 'GRP-3', 'cohort': 'January 2026', 'group': 'B1'},
    ]

    def _run(self, lineage, rows=None):
        with composition_fixture(views, 'assigned_learners_for_programme', return_value=self.ROSTER if rows is None else rows):
            return views.assigned_learners_for_scope('', '', lineage=lineage)

    def test_a_cohort_gets_only_its_own_learners(self):
        learners = self._run({'programmeId':'PROG-1', 'cohortId':'COH-1',
                             'cohortName':'September 2025', 'groupName':''})
        self.assertEqual([row['id'] for row in learners], [1,2])

    def test_a_group_gets_only_its_own_learners(self):
        learners = self._run({'programmeId':'PROG-1', 'cohortId':'COH-1', 'groupId':'GRP-1',
                             'cohortName':'September 2025', 'groupName':'A1'})
        self.assertEqual([row['id'] for row in learners], [1])

    def test_display_label_changes_do_not_change_id_membership(self):
        learners = self._run({'programmeId':'PROG-1', 'cohortId':'COH-1', 'groupId':'GRP-1',
                             'cohortName':' RENAMED cohort ', 'groupName':'renamed group'})
        self.assertEqual([row['id'] for row in learners], [1])

    def test_duplicate_labels_do_not_add_learners_from_other_ids(self):
        rows = [{**row,'cohort':'Same cohort','group':'Same group'} for row in self.ROSTER]
        learners = self._run({'programmeId':'PROG-1','cohortId':'COH-1','groupId':'GRP-1',
                             'cohortName':'Same cohort','groupName':'Same group'}, rows)
        self.assertEqual([row['id'] for row in learners], [1])

    def test_named_scope_without_its_id_does_not_guess_membership(self):
        for lineage in (
            {'programmeId':'PROG-1','cohortName':'September 2025'},
            {'programmeId':'PROG-1','cohortId':'COH-1','groupName':'A1'},
        ):
            with self.subTest(lineage=lineage):
                self.assertEqual(self._run(lineage), [])

    def test_missing_profile_placement_ids_do_not_match_by_label(self):
        rows = [{**row,'cohortId':'','groupId':''} for row in self.ROSTER]
        self.assertEqual(self._run({'programmeId':'PROG-1','cohortId':'COH-1','groupId':'GRP-1',
                                  'cohortName':'September 2025','groupName':'A1'}, rows), [])

    def test_ids_trim_whitespace_but_remain_case_sensitive(self):
        learners = self._run({'programmeId':'PROG-1','cohortId':' COH-1 ','groupId':' GRP-1 '})
        self.assertEqual([row['id'] for row in learners], [1])
        self.assertEqual(self._run({'programmeId':'PROG-1','cohortId':'coh-1','groupId':'GRP-1'}), [])

    def test_unrestricted_programme_keeps_all_members_in_original_order(self):
        self.assertEqual(self._run({'programmeId':'PROG-1'}), self.ROSTER)

    def test_matching_labels_with_different_ids_cannot_match(self):
        lineages = [
            {
                'programmeId': 'PROG-1', 'cohortId': 'COH-OTHER',
                'cohortName': 'September 2025', 'groupId': '', 'groupName': '',
            },
            {
                'programmeId': 'PROG-1', 'cohortId': 'COH-1',
                'cohortName': 'September 2025', 'groupId': 'GRP-OTHER', 'groupName': 'A1',
            },
        ]
        for lineage in lineages:
            with self.subTest(lineage=lineage):
                self.assertEqual(self._run(lineage), [])


    def test_a_scope_with_no_programme_returns_nothing_rather_than_everything(self):
        learners = self._run({'programmeId':'','programmeName':'','cohortName':'x'})
        self.assertEqual(learners, [])
