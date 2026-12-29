"""Module hours parity, with synthetic evidence and isolated in-memory SQL."""
from copy import deepcopy
import ast
from datetime import datetime, timezone
import sqlite3
from math import floor
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from . import attendance_otjh, canonical_learning, module_hours
from .training_plan_dashboard import _canonical_module_progress
from .weekly_hours import module_activity_hours


class ModuleHoursTests(TestCase):
    def setUp(self):
        self.module = {'id': 'M1', 'title': 'Synthetic module'}
        self.components = [{'id': 'READ'}, {'id': 'LIVE'}, {'id': 'QUIZ', 'quiz_id': 71}]
        self.owner = {'id': 1, 'enrolment_id': 11, 'learner_type': 'commercial'}

    def record(self, ident=1, **fields):
        return {'id': ident, 'learner_id': 1, 'module_ref': 'M1',
                'component_ref': 'READ', 'component_type': 'reading',
                'kind': 'component', 'component_link_source': 'direct',
                'submitted_at': '2026-11-04T12:00:00Z', 'accepted': True,
                'actual_seconds': 3600, **fields}

    def project(self, records, *, facts=None, transfers=(), owners=None):
        owners = owners or [self.owner]
        def read(sql, params):
            self.assertTrue(sql.lstrip().startswith('SELECT'))
            if 'learner_activity_reporting_segments' in sql:
                return []
            if 'progress_transfer_requests' in sql:
                self.assertEqual(params, [owner['enrolment_id'] for owner in owners])
                return transfers
            if 'learning_reflection_submissions' in sql:
                return []
            self.fail(f'Unexpected database access: {sql}')
        registers = {owner['id']: facts or {'protected': {}, 'lectures': [], 'frozen_rows': []}
                     for owner in owners}
        with patch.object(attendance_otjh, 'read_bulk', return_value=registers):
            return module_hours.project_module_hour_records(owners, records, read)

    def test_retained_time_and_quiz_title_identity_are_in_both_totals(self):
        records = [self.record(), self.record(2, component_ref='REMOVED', actual_seconds=7200),
                   self.record(3, module_ref=None, module_title='M1', component_ref=None,
                               quiz_ref='71', actual_seconds=900),
                   self.record(4, module_ref=None, module_title='Synthetic module',
                               component_ref=None, quiz_ref='71', actual_seconds=600),
                   self.record(5, module_ref='M2', actual_seconds=99999),
                   self.record(6, accepted=False, actual_seconds=99999)]
        original = deepcopy(records)
        summary = module_hours.module_hour_summary(records, self.module, self.components)
        learner = _canonical_module_progress(records, [self.module])['M1']['hours']['actual']
        self.assertAlmostEqual(summary['actual'], 3 + 1500 / 3600)
        self.assertAlmostEqual(learner, summary['actual'], places=4)
        self.assertEqual(summary['historical'], 2)
        weekly = module_activity_hours(records, [self.module])['M1']
        self.assertAlmostEqual(weekly['quizzes']['71'], 1500 / 3600)
        self.assertEqual(records, original)

    def test_explicit_module_identity_wins_over_another_modules_title(self):
        record = self.record(module_ref='M2', module_title='Synthetic module')
        self.assertEqual(module_hours.module_hour_summary([record], self.module, self.components)['actual'], 0)

    def test_duplicate_module_titles_do_not_guess_ownership(self):
        modules = [self.module, {'id': 'M2', 'title': self.module['title']}]
        _, index = module_hours.module_record_index([self.record(module_ref=None,
            module_title=self.module['title'])], modules)
        self.assertFalse(index)

    def test_input_and_timer_seconds_are_used_without_planned_fallback(self):
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                records = [self.record(actual_seconds=None, claimed_seconds=5400, verified_seconds=30,
                    time_tracking_source='session:input', expected_otjh=20),
                    self.record(2, component_ref='TIMER', actual_seconds=None, claimed_seconds=600,
                    verified_seconds=600, time_tracking_source='signed_session_capped_visible_page')]
                result = self.project(records, owners=[{**self.owner, 'learner_type': kind}])[1]
                self.assertEqual(sum(canonical_learning.recorded_seconds(row) for row in result), 6000)
                self.assertIsNone(records[0]['actual_seconds'])

    def test_stored_zero_is_not_replaced_by_new_input(self):
        record = self.record(actual_seconds=0, claimed_seconds=7200, time_tracking_source='session:input')
        self.assertEqual(self.project([record])[1][0]['actual_seconds'], 0)

    def test_database_json_strings_are_decoded_before_attempt_reconciliation(self):
        result = self.project([self.record(sources='[]', historical_components='[]', segments='[]')])[1]
        self.assertEqual(result[0]['sources'], [])
        self.assertEqual(result[0]['historical_components'], [])

    def test_retries_do_not_add_time_or_hide_the_valid_percentage(self):
        records = [self.record(i, actual_seconds=None, claimed_seconds=seconds,
            verified_seconds=seconds, time_tracking_source='session:input')
            for i, seconds in [(1, 1200), (2, 1800)]]
        summary = module_hours.module_hour_summary(self.project(records)[1], self.module, self.components)
        self.assertEqual(summary['actual'], .5)
        self.assertEqual(summary['unallocated'], 0)

    def test_missing_imported_allocations_remain_visible(self):
        summary = module_hours.module_hour_summary([self.record(actual_seconds=None,
            source_system='old_lms')], self.module, self.components)
        self.assertEqual(summary['unallocated'], 1)

    def test_shared_quiz_retry_is_reconciled_before_selecting_the_module(self):
        records = [self.record(1, module_ref='M1', component_ref='Q1', kind='quiz', passed=True,
            quiz_ref='71', actual_seconds=None, claimed_seconds=1200, time_tracking_source='session:input'),
            self.record(2, module_ref='M2', component_ref='Q2', kind='quiz', passed=True,
            quiz_ref='71', actual_seconds=None, claimed_seconds=1800, time_tracking_source='session:input')]
        projected = self.project(records)[1]
        self.assertEqual(module_hours.module_hour_summary(projected, self.module, self.components)['actual'], 0)
        self.assertEqual(module_hours.module_hour_summary(projected, {'id': 'M2'}, [{'id': 'Q2'}])['actual'], .5)

    def test_projection_is_scoped_to_each_owner(self):
        other = {'id': 2, 'enrolment_id': 22, 'learner_type': 'apprenticeship'}
        result = self.project([self.record(), self.record(2, learner_id=2, actual_seconds=1800)],
                              owners=[self.owner, other])
        self.assertEqual(result[1][0]['actual_seconds'], 3600)
        self.assertEqual(result[2][0]['actual_seconds'], 1800)

    def test_transfer_snapshot_preserves_learning_facts_without_overriding_current_time(self):
        snapshot = self.record(source_system='old_lms', component_ref='LIVE')
        original = deepcopy(snapshot)
        current = {**snapshot, 'actual_seconds': 7200}
        facts = {'protected': {}, 'frozen_rows': [], 'lectures': [{
            'records': [current], 'occurrence_id': 'OCC'}]}
        transfers = [{'enrolment_id': 11, 'records': [snapshot], 'items': [{'courseRef': 'legacy:4'}]}]
        result = self.project([current], facts=facts, transfers=transfers)[1]
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['actual_seconds'], 7200)
        self.assertEqual(result[0]['source_system'], 'old_lms')
        self.assertEqual(snapshot, original)

    def test_entered_recording_is_replaced_once_by_verified_live_credit(self):
        saved = self.record(component_ref='LIVE', actual_seconds=None, claimed_seconds=7200,
                            time_tracking_source='session:input')
        facts = {'protected': {}, 'frozen_rows': [], 'lectures': [{
            'records': [saved], 'occurrence_id': 'OCC', 'module_catalogue_id': 'M1',
            'start': datetime(2026, 11, 4, 10, tzinfo=timezone.utc),
            'end': datetime(2026, 11, 4, 12, tzinfo=timezone.utc), 'session_date': '2026-11-04'}]}
        summary = module_hours.module_hour_summary(self.project([saved], facts=facts)[1], self.module, self.components)
        self.assertEqual(summary['actual'], 2.5)


class PlannedHoursTests(TestCase):
    def test_weekly_target_uses_authored_hours_instead_of_media_or_quiz_duration(self):
        # Execute the production activity projection with synthetic SQL rows.
        path = Path(__file__).parents[1] / 'coach_api' / 'caseload' / 'infrastructure' / 'weekly_learning.py'
        tree = ast.parse(path.read_text(encoding='utf-8'))
        loop = next(node for node in ast.walk(tree) if isinstance(node, ast.For)
                    and any(isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
                            and isinstance(child.func.value, ast.Name) and child.func.value.id == 'activities'
                            and child.func.attr == 'append' for child in ast.walk(node)))
        details = [{'id': 'READ', 'type': 'reading', 'title': 'Reading', 'quiz_title': None,
                    'expected_otjh': 2, 'duration_minutes': None, 'quiz_duration': None, 'quiz_time_unit': None},
                   {'id': 'VIDEO', 'type': 'video', 'title': 'Video', 'quiz_title': None,
                    'expected_otjh': 0, 'duration_minutes': 120, 'quiz_duration': None, 'quiz_time_unit': None},
                   {'id': 'QUIZ', 'type': 'quiz', 'title': 'Quiz', 'quiz_title': 'Quiz',
                    'expected_otjh': .1667, 'duration_minutes': None, 'quiz_duration': 2, 'quiz_time_unit': 'hours'}]
        scope = {'details': details, 'activities': [], 'planned_hours': module_hours.planned_hours,
                 'completion': {row['id']: (False, 'not_started') for row in details},
                 'selected_by_id': {row['id']: {'is_quiz': row['type'] == 'quiz'} for row in details},
                 'mappings': {}, '_display_quiz_title': lambda title: title,
                 '_display_component_title': lambda kind, title: title}
        exec(compile(ast.Module(body=[loop], type_ignores=[]), str(path), 'exec'), scope)
        self.assertEqual([row['expectedHours'] for row in scope['activities']], [2, 0, 10 / 60])
        self.assertEqual(scope['activities'][1]['durationMinutes'], 120)
        self.assertEqual(scope['activities'][2]['quizDuration'], 2)

    def test_component_precision_matches_authored_whole_minutes(self):
        self.assertEqual(module_hours.planned_hours(.1667), 10 / 60)
        self.assertEqual(module_hours.planned_hours(2.5), 2.5)
        self.assertEqual(module_hours.planned_hours(0), 0)
        for value in (None, '', -1, float('nan'), float('inf')):
            self.assertIsNone(module_hours.planned_hours(value))

    def test_module_target_sums_current_component_minutes_not_stored_total(self):
        with sqlite3.connect(':memory:') as db:
            db.execute("ATTACH DATABASE ':memory:' AS curriculum")
            db.create_function('greatest', 2, lambda a, b: max(a or 0, b))
            db.create_function('floor', 1, floor)
            db.create_function('btrim', 1, lambda value: str(value or '').strip())
            db.executescript('''CREATE TABLE curriculum.modules(module_catalogue_id TEXT,total_otjh REAL);
                CREATE TABLE curriculum.weeks(id TEXT,module_catalogue_id TEXT,status TEXT);
                CREATE TABLE curriculum.components(week_id TEXT,module_catalogue_id TEXT,expected_otjh REAL,status TEXT);
                INSERT INTO curriculum.modules VALUES ('M1',99),('M2',77);
                INSERT INTO curriculum.weeks VALUES ('W1','M1','active'),('OLD','M1','inactive'),('W2','M2','active');
                INSERT INTO curriculum.components VALUES ('W1','M1',.1667,'active'),('W1','M1',2.5,'active'),
                    ('W1','M1',8,'inactive'),('OLD','M1',9,'active'),('W2','M2',7,'active');''')
            expression = module_hours.planned_module_sql().replace('m_c.expected_otjh::numeric', 'm_c.expected_otjh')
            expression = expression.replace('ROUND(m_c.expected_otjh * 60)::bigint', 'CAST(ROUND(m_c.expected_otjh * 60) AS integer)')
            expression = expression.replace('COALESCE((SELECT', 'COALESCE((SELECT').replace('), 0)::numeric', '), 0)')
            target = db.execute('SELECT '+expression+
                ' FROM curriculum.modules m WHERE m.module_catalogue_id=?', ['M1']).fetchone()[0]
            self.assertEqual(target, 2.67)
