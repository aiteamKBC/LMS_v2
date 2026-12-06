"""Actual frozen-source parity for reporting, executed only in isolated Django."""
from curriculum_api.catalogue.tests.parity.composition_test_support import composition_fixture
from contextlib import ExitStack, contextmanager
from copy import deepcopy
import json
from pathlib import Path
from types import FunctionType
import unittest
from unittest.mock import Mock, patch

from django.test import SimpleTestCase
from curriculum_api import views
from curriculum_api.reporting.tests import tests_ksb_achievement as ksb_fixtures, tests_scope_achievement as scope_fixtures
from curriculum_api.progress_errors import LearnerProgressUnavailable
from curriculum_api.reporting.application import consumption
from curriculum_api.reporting.infrastructure import progress, reflections

SNAPSHOT = json.loads((Path(__file__).parents[2] / 'reporting/tests/fixtures/legacy_snapshots/snapshot.json').read_text(encoding='utf-8'))


def canonical_source_labels(value):
    """Only provenance labels changed with the normalized KSB relations."""
    replacements = {
        ('achievedWeightSource', 'learner_progress_ksbs'): 'ksb_learner_progress',
        ('consumedWeightSource', 'learner_progress_ksbs'): 'ksb_learner_progress',
        ('plannedWeight', 'curriculum.ksb_mappings.weight (whole scope)'): 'curriculum.ksb_component_mappings.weight (whole scope)',
        ('expectedWeight', "curriculum.ksb_mappings.weight (of each learner's group)"): "curriculum.ksb_component_mappings.weight (of each learner's group)",
        ('achievedWeight', 'Learner.learner_progress_ksbs.weight'): 'Learner.ksb_learner_progress.weight',
    }
    if isinstance(value, dict):
        return {key: replacements.get((key, item), item) if isinstance(item, str)
                else canonical_source_labels(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(canonical_source_labels(item) for item in value)
    return value


@contextmanager
def original_reporting():
    """Original bodies and original-to-original calls, with current mock bindings."""
    with ExitStack() as stack:
        for name, entry in SNAPSHOT.items():
            namespace = dict(vars(views))
            exec(compile(entry['source'], '<original-reporting>', 'exec'), namespace)
            fn = namespace[name]
            restored = FunctionType(fn.__code__, vars(views), name, fn.__defaults__)
            restored.__kwdefaults__ = fn.__kwdefaults__
            for decorator in reversed(entry['decorators']):
                restored = eval(decorator, vars(views))(restored)
            stack.enter_context(composition_fixture(views, name, restored))
        yield


@contextmanager
def capture_results():
    records = []
    def record(name, fn):
        def call(*args, **kwargs):
            result = fn(*args, **kwargs)
            records.append((name, deepcopy(result)))
            return result
        return call
    with ExitStack() as stack:
        for name in SNAPSHOT:
            stack.enter_context(composition_fixture(views, name, record(name, getattr(views, name))))
        yield records


class OriginalFixtureParity(SimpleTestCase):
    """Run reviewed synthetic fixtures through both real implementations."""


CURRENT_NORMALIZED_CASES = {
    (ksb_fixtures.ReflectionProgressResolutionTests,
     'test_no_progress_link_column_is_reported_as_unavailable'),
}


def parity_case(case_class, method):
    def test(self):
        def run(legacy=False):
            with capture_results() as records:
                if legacy and method == 'test_the_reader_left_joins_the_ksb_snapshot':
                    # The historical reader used a lateral LEFT join; the
                    # current fixture verifies the staged official relation.
                    cursor = ksb_fixtures.FakeCursor(ksb_fixtures.PROGRESS_COLUMNS, [ksb_fixtures.progress_row()])
                    with composition_fixture(views, 'connection', ksb_fixtures.FakeConnection(cursor)), \
                            composition_fixture(views, 'learner_schema_table_exists', return_value=True):
                        views.learner_progress_ksb_consumption([19], ['K1'])
                    sql = cursor.executed[0][0]
                    self.assertIn('left join lateral', sql)
                    self.assertIn(') ksb on true', sql)
                    self.assertIn('"Learner"."learner_progress_ksbs"', sql)
                    return records
                result = unittest.TestResult()
                case_class(method).run(result)
            self.assertTrue(result.wasSuccessful(), str(result.errors + result.failures))
            self.assertEqual(result.skipped, [])
            return records
        current = run()
        if case_class.__module__ == scope_fixtures.__name__ or (case_class, method) in CURRENT_NORMALIZED_CASES:
            original = run()
        else:
            with original_reporting():
                original = run(legacy=True)
        self.assertEqual(current, canonical_source_labels(original))
        if (case_class, method) not in CURRENT_NORMALIZED_CASES:
            self.assertTrue(current, 'Fixture must invoke actual extracted reporting code')
    return test


for module in (ksb_fixtures, scope_fixtures):
    for class_name, case in vars(module).items():
        if not isinstance(case, type) or case.__module__ != module.__name__ or not issubclass(case, SimpleTestCase):
            continue
        if class_name in {'ScopePlacementLineageTests', 'ScopedRosterTests'}:
            continue  # Existing placement tests still run separately; no reporting call here.
        for method in unittest.defaultTestLoader.getTestCaseNames(case):
            setattr(OriginalFixtureParity, 'test_' + class_name + '_' + method[5:], parity_case(case, method))


# Do not expose the loop variable as an additional discoverable test class.
del module, class_name, case, method


class ReportingReadContracts(SimpleTestCase):
    def compare(self, call):
        current = call()
        with original_reporting():
            original = call()
        self.assertEqual(current, original)
        return current

    def compare_read(self, call, assert_sql):
        current_value, current_queries = call()
        with original_reporting():
            original_value, original_queries = call()
        self.assertEqual(current_value, original_value)
        self.assertEqual(len(current_queries), len(original_queries))
        for (sql, params), (old_sql, old_params) in zip(current_queries, original_queries):
            self.assertEqual(params, old_params)
            assert_sql(sql, old_sql)
        return current_value, current_queries

    def assert_official_links(self, sql, old_sql):
        normalized = ' '.join(sql.lower().split())
        for fragment in ('entries as materialized', 'ksb_learner_progress',
                         'k.is_excluded = false', "k.mapping_status = 'verified'",
                         'entry.free_course_ref is null', 'entry.free_component_ref is null',
                         'entry.deleted_at is null', 'link.standard_ref = version.standard_ref',
                         'link.standard_version = version.standard_version'):
            self.assertIn(fragment, normalized)
        self.assertNotIn('"learner_progress_ksbs"', sql)
        self.assertNotIn('left join lateral', normalized)
        self.assertIn('"learner_progress_ksbs"', old_sql)

    def test_scope_predicate_whitelist_order_and_bound_values(self):
        for column in ('module_ref', 'unreviewed_column', ''):
            current_sql, params = views.progress_scope_predicate({' B ', 'A'}, column, 'MOD')
            with original_reporting():
                old_sql, old_params = views.progress_scope_predicate({' B ', 'A'}, column, 'MOD')
            self.assertEqual(params, old_params)
            expected = old_sql.replace("btrim(coalesce(p.component_ref, ''))",
                "coalesce(p.curriculum_component_fk, nullif(btrim(p.curriculum_component_ref), ''), nullif(btrim(p.component_ref), ''))")
            if column == 'module_ref':
                expected = expected.replace(' or ', ' or (p.curriculum_component_fk is null and ') + ')'
            self.assertEqual(current_sql, expected)

    def test_outcome_predicate_keeps_null_and_rejects_failed_or_unresolved(self):
        for rows in ([], [('quiz', None), ('component', False)],
                     [('component', None), ('quiz', True), ('quiz', False)]):
            def run():
                cursor = ksb_fixtures.FakeCursor(('kind', 'passed'), rows)
                result = views.achieved_outcome_predicate(cursor, [19])
                return result, cursor.executed
            self.compare(run)

    def test_progress_array_unfolding_sql_parameters_and_empty_ksb_activity(self):
        columns = ('learner_id', 'progress_id', 'ksb_codes', 'ksb_weights', 'ksb_classes')
        rows = [(19, 2, ['K1', 'S2'], [50, 25], ['hard', 'soft']), (19, 1, None, None, None)]
        for codes in (None, ['K1']):
            def run():
                cursor = ksb_fixtures.FakeCursor(columns, rows)
                with composition_fixture(views, 'connection', ksb_fixtures.FakeConnection(cursor)), \
                     composition_fixture(views, 'and_not_excluded', return_value=' and not k.is_excluded'):
                    value = views.progress_consumption_rows([19], codes, ('p.module_ref = %s', ['MOD']))
                return value, cursor.executed
            value, queries = self.compare_read(run, self.assert_official_links)
            sql = ' '.join(queries[0][0].split())
            self.assertIn('left join ksb on ksb.progress_id = p.id', sql)
            self.assertIn('order by p.submitted_at desc nulls last, p.id desc', sql)
            self.assertIn('p.module_ref = %s', sql)
            if codes is not None:
                self.assertIn('upper(btrim(d.ksb_code)) in (select code from wanted_codes)', sql)
                self.assertIn('where ksb.codes is not null', sql)
            self.assertEqual(len(value), 3)
            self.assertIsNone(value[-1]['ksb_code'])

    def test_out_of_scope_count_preserves_sql_and_parameters(self):
        def run():
            cursor = ksb_fixtures.FakeCursor(('count',), [(3,)])
            with composition_fixture(views, 'connection', ksb_fixtures.FakeConnection(cursor)), \
                 composition_fixture(views, 'and_not_excluded', return_value=''):
                value = views.out_of_scope_progress_count([19], 'p.module_ref = %s', ['MOD'])
            return value, cursor.executed
        value, queries = self.compare_read(run, self.assert_official_links)
        self.assertEqual(value, 3)
        self.assertIn('not p.module_ref = %s', queries[0][0])
        self.assertIn('count(distinct k.ksb_code)', queries[0][0])
        self.assertIn('greatest(1, coalesce(codes.n, 0))', queries[0][0])

    def test_progress_failure_stays_unavailable_not_empty(self):
        cursor = ksb_fixtures.FakeCursor((), [])
        cursor.execute = Mock(side_effect=RuntimeError('synthetic read failure'))
        for legacy in (False, True):
            with ExitStack() as stack:
                if legacy: stack.enter_context(original_reporting())
                stack.enter_context(composition_fixture(views, 'connection', ksb_fixtures.FakeConnection(cursor)))
                stack.enter_context(composition_fixture(views, 'learner_schema_table_exists', return_value=True))
                stack.enter_context(composition_fixture(views, 'and_not_excluded', return_value=''))
                with self.assertRaises(LearnerProgressUnavailable) as error:
                    views.learner_progress_ksb_consumption([19], ['K1'])
                self.assertIsInstance(error.exception.__cause__, RuntimeError)

    def test_reflection_sql_and_error_mapping_are_unchanged(self):
        def assert_reflection_sql(sql, old_sql):
            component = "coalesce(pe.curriculum_component_fk, nullif(btrim(pe.curriculum_component_ref), ''), nullif(btrim(pe.component_ref), ''))"
            expected = old_sql.replace('pe.component_ref as progress_component_ref', component + ' as progress_component_ref')
            expected = expected.replace('pe.component_title as progress_component_title',
                "coalesce(nullif(c.title, ''), pe.component_title) as progress_component_title")
            for alias, field in (('m', 'module'), ('w', 'week')):
                expected = expected.replace(f'pe.{field}_title as progress_{field}_title',
                    f"coalesce(nullif(btrim({alias}.title), ''), pe.{field}_title) as progress_{field}_title")
            expected = expected.replace('coalesce(pe.component_ref,', 'coalesce(' + component + ',')
            expected = expected.replace('\n                where ',
                ' left join curriculum.weeks w on w.id = c.week_id'
                ' left join curriculum.modules m on m.module_catalogue_id = coalesce(c.module_catalogue_id, w.module_catalogue_id)'
                '\n                where ')
            self.assertEqual(' '.join(sql.split()), ' '.join(expected.split()))

        def run(fail=False):
            cursor = ksb_fixtures.FakeCursor(ksb_fixtures.REFLECTION_COLUMNS, [ksb_fixtures.reflection_row()])
            if fail: cursor.execute = Mock(side_effect=RuntimeError('synthetic reflection failure'))
            with composition_fixture(views, 'connection', ksb_fixtures.FakeConnection(cursor)), \
                 composition_fixture(views, 'learner_schema_table_exists', return_value=True), \
                 composition_fixture(views, 'learner_schema_columns', return_value=ksb_fixtures.REFLECTION_TABLE_COLUMNS), \
                 composition_fixture(views, 'logger'):
                value = views.reflection_submission_ksb_consumption([{'id':19}], ['K1'], ['COMP-20260816E2E'])
            return value, cursor.executed
        self.compare_read(run, assert_reflection_sql)
        with self.assertRaisesRegex(LearnerProgressUnavailable, 'Learning reflections could not be read'):
            run(True)

    def test_actual_application_and_infrastructure_owners_are_invoked(self):
        with patch.object(consumption, 'learner_progress_ksb_consumption', wraps=consumption.learner_progress_ksb_consumption) as app, \
             patch.object(progress, 'progress_source_available', return_value=False) as source:
            with self.assertRaisesRegex(LearnerProgressUnavailable, 'progress source is unavailable'):
                views.learner_progress_ksb_consumption([19], ['K1'])
            app.assert_called_once()
            source.assert_called_once()
        with patch.object(consumption, 'reflection_submission_ksb_consumption', wraps=consumption.reflection_submission_ksb_consumption) as app, \
             patch.object(reflections, 'reflection_columns', return_value=None) as source:
            with self.assertRaisesRegex(LearnerProgressUnavailable, 'Learning reflections are unavailable'):
                views.reflection_submission_ksb_consumption([{'id':19}], ['K1'])
            app.assert_called_once()
            source.assert_called_once()

    def test_activity_trace_reflection_hours_and_learner_mutation_match(self):
        activities = [{'learnerId':19, 'progressId':90, 'componentId':'C1',
                       'code':'K1', 'weight':50, 'countsTowardAchievement':True,
                       'scopeStatus':'in_scope', 'expectedOtjh':3}]
        reflections_rows = [{'learnerId':19, 'progressEntryId':90, 'submissionId':'R1',
                             'componentId':'C1', 'code':'K1', 'weight':50,
                             'actualOtjh':2.5, 'actualTimeHours':2.5, 'expectedOtjh':3,
                             'scopeStatus':'in_scope', 'activityCountsTowardAchievement':True}]
        self.compare(lambda: views.learner_activity_trace(deepcopy(activities), [], deepcopy(reflections_rows), [], {}))
        def mutate():
            learners = [{'id':19}, {'id':20}]
            result = views.apply_reflection_otjh_to_learners(learners, deepcopy(reflections_rows))
            return result, learners
        current, learners = mutate()
        self.assertEqual(current, learners)
        self.assertEqual(current[0]['reflectionActualOtjh'], 2.5)
        self.assertEqual(current[0]['reflectionExpectedOtjh'], 3)
        self.assertNotIn('completedHours', current[0])
        self.assertNotIn('plannedHours', current[0])
