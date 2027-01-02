"""Isolated consolidated-record regressions: no DB, app startup or network."""
import ast
import base64
import hashlib
import json
import math
import re
import sys
import unittest
from collections import defaultdict
from contextlib import nullcontext
from datetime import date, datetime
from html import escape
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT.parent))
from learner_api.hour_review_status import review_hour_totals
from learner_api.ksb_domain import official_progress_relation
from learner_api.activity_document_projection import active_relation as active_document_relation
from learner_api.monthly_programme_scope import signature_programme_key, signature_scope_sql


class ServiceError(Exception):
    def __init__(self, message, code=None, status=None):
        super().__init__(message)
        self.code, self.status = code, status


def functions(filename, scope, names=None):
    # Function-only loading still needs the real module identity for relative
    # imports inside functions. Do not execute module startup or DB setup.
    scope['__name__'] = f'learner_api.{Path(filename).stem}'
    scope['__package__'] = 'learner_api'
    nodes = [node for node in ast.parse((ROOT / filename).read_text(encoding='utf-8')).body
             if isinstance(node, ast.FunctionDef) and (names is None or node.name in names)]
    for node in nodes:
        node.decorator_list = []
    exec(compile(ast.Module(body=nodes, type_ignores=[]), filename, 'exec'), scope)


def adapter(query):
    scope = dict(active_document_relation=active_document_relation,
                 official_progress_relation=official_progress_relation, query=query, json=json, math=math, hashlib=hashlib, re=re,
                 datetime=datetime, escape=escape, UK=ZoneInfo('Europe/London'), ServiceError=ServiceError,
                 # KSB exclusion registry: absent here, as on a database the
                 # standards migration has not touched (no filter applied).
                 not_excluded_sql=lambda alias='k', using='default': '1 = 1',
                 # Learner coach: the copied columns, as on the legacy schema.
                 owner_coach_sql=lambda alias='l', using='default': f'{alias}.coach_name,{alias}.coach_email',
                 repository=SimpleNamespace(_query_alias=SimpleNamespace(get=lambda: None), DB='enrolment'),
                 current_records=lambda owner, records: records,
                 current_records_bulk=lambda owners, records: {
                     owner['enrolment_id']: records.get(owner['id'], []) for owner in owners
                 })
    functions('monthly_log_sources.py', scope, {'decoded', 'number', 'stable_id', 'row'})
    functions('current_learning.py', scope, {'source_payload_metadata', 'is_unsynchronised_direct_save'})
    functions('canonical_learning.py', scope)
    return scope


class NativeAssignmentCreditTests(unittest.TestCase):
    def test_discarded_native_attempt_is_not_reintroduced_as_accepted_credit(self):
        scope = adapter(Mock())
        first = dict(id=1, component_type='assignment', component_link_source='direct',
                     source_system='', actual_seconds=None, accepted=True, ksbs=['K1'])
        second = {**first, 'id': 2}
        for accepted in (False, True):
            current = [{**second, 'accepted': accepted, 'completed': accepted,
                        'actual_seconds': 3600, 'activity_status': 'Completed' if accepted else 'Submitted'}]
            rows = scope['progress_records_with_completion']([first, second], current)
            self.assertEqual([r['id'] for r in rows], [2])
            self.assertEqual(rows[0]['accepted'], accepted)
            self.assertEqual(first['accepted'], True)  # stored history is untouched

    def test_imported_and_consolidated_assignment_history_remains_unchanged(self):
        scope = adapter(Mock())
        rows = [dict(id=1, component_type='assignment', component_link_source='direct',
                     source_system='aptem', accepted=True),
                dict(id=2, component_type='assignment', component_link_source='direct',
                     actual_seconds=0, accepted=True)]
        self.assertEqual(scope['progress_records_with_completion'](rows, []), rows)


class AssignmentActivityDateTests(unittest.TestCase):
    def setUp(self):
        self.query = Mock(return_value=[])
        self.scope = adapter(self.query)
        self.owner = {'id': 510, 'enrolment_id': 271}

    def test_assignment_displays_saved_activity_date_without_changing_other_fields(self):
        self.query.return_value = [{'id': 9, 'progress_id': 1,
                                   'display_name': 'Synthetic assignment.pdf',
                                   'content_type': 'application/pdf'}]
        for category in ({'kind': 'assignment'}, {'kind': 'component', 'component_type': 'assignment'}):
            for saved_date in ('2026-11-04', '2026-10-30'):
                with self.subTest(category=category, saved_date=saved_date):
                    entry = {'id': 1, **category, 'source_system': 'aptem', 'ksbs': ['K1'],
                             'accepted': True, 'actual_seconds': 3600, 'expected_otjh': 2,
                             'reporting_month': '2026-11',
                             'started_at': '2026-11-19T09:00:00Z',
                             'submitted_at': '2026-11-19T10:00:00Z',
                             'reporting_started_at': f'{saved_date}T00:00:00Z',
                             'reporting_timestamp_label': 'Input',
                             'source_payload': {'activity_date': saved_date}}
                    original = json.loads(json.dumps(entry))
                    previous = self.scope['rows_for'](self.owner, [{**entry, 'source_payload': {}}])[0]
                    result = self.scope['rows_for'](self.owner, [entry])[0]
                    self.assertEqual(previous['activity_date'], '2026-11-19')
                    self.assertEqual(result, {**previous, 'activity_date': saved_date})
                    self.assertEqual(result['reporting_month'], '2026-11')
                    self.assertEqual(result['actual_hours'], 1)
                    self.assertEqual(result['documents'][0]['display_name'], 'Synthetic assignment.pdf')
                    self.assertEqual(entry, original)
                    allocation = self.scope['allocations'](entry)[0]
                    self.assertEqual(allocation['completion_reporting_date'], '2026-11-19')

    def test_assignment_saved_date_supports_json_metadata_and_rejects_invalid_dates(self):
        self.query.return_value = []
        entry = {'id': 1, 'kind': 'assignment', 'ksbs': [], 'accepted': False,
                 'actual_seconds': 0, 'reporting_month': '2026-11',
                 'submitted_at': '2026-11-19T10:00:00Z'}
        result = self.scope['rows_for'](self.owner, [{**entry,
            'source_payload': json.dumps({'activity_date': '2026-11-04'})}])[0]
        self.assertEqual(result['activity_date'], '2026-11-04')
        self.assertFalse(result['accepted'])
        self.assertEqual(result['actual_hours'], 0)
        for payload in ({}, None, [], '[]', *({'activity_date': value} for value in (
                None, '', '2026-02-30', '2026-1-4', '2026-11-04T00:00:00Z', 20261104, []))):
            with self.subTest(payload=payload):
                row = self.scope['rows_for'](self.owner, [{**entry, 'source_payload': payload}])[0]
                self.assertEqual(row['activity_date'], '2026-11-19')

    def test_non_assignment_keeps_existing_completion_date_policy(self):
        self.query.return_value = []
        entry = {'id': 1, 'kind': 'video', 'ksbs': [], 'accepted': True,
                 'actual_seconds': 60, 'reporting_month': '2026-11',
                 'submitted_at': '2026-11-19T10:00:00Z',
                 'source_payload': {'activity_date': '2026-11-04'}}
        result = self.scope['rows_for'](self.owner, [entry])[0]
        self.assertEqual(result['activity_date'], '2026-11-19')


class CanonicalLearningTests(unittest.TestCase):
    def test_new_completion_date_moves_month_and_timestamp_without_rewriting_audit(self):
        self.query.return_value = []
        entry = {'id': 1, 'ksbs': [], 'accepted': True, 'actual_seconds': 1800,
                 'reporting_month': '2026-10', 'submitted_at': '2026-10-02T10:00:00Z',
                 'declared_completed_at': '2026-09-30T14:30:00+01:00',
                 'started_at': '2026-10-02T09:30:00Z',
                 'reporting_timestamp_label': '10:30:00 - 11:00:00'}
        original = dict(entry)
        row = self.scope['rows_for'](self.owner, [entry])[0]
        self.assertEqual(row['reporting_month'], '2026-09')
        self.assertEqual(row['activity_date'], '2026-09-30')
        self.assertEqual(row['timestamp_label'], '14:30:00')
        self.assertEqual(row['actual_hours'], 0.5)
        self.assertEqual(entry, original)
        scope = {'defaultdict': defaultdict, 'canonical_learning': SimpleNamespace(**self.scope)}
        functions('training_plan_dashboard.py', scope, {'_canonical_actual_rows'})
        totals = scope['_canonical_actual_rows'](self.owner, [entry])
        self.assertEqual(totals, [{'month': '2026-09', 'groupId': None, 'hours': 0.5, 'count': 1}])
        # The dashboard uses the same allocation to select the month and hours.
        parts = self.scope['allocations'](entry)
        self.assertEqual(sum(p['actual_seconds'] for p in parts if p['reporting_month'] == '2026-09'), 1800)
        self.assertFalse(any(p['reporting_month'] == '2026-10' for p in parts))
        dashboard = {'defaultdict': defaultdict, 'canonical': SimpleNamespace(**self.scope),
                     'review_hour_totals': review_hour_totals,
                     'number': self.scope['number']}
        functions('dashboard_tabs.py', dashboard, {'monthly_hours'})
        with patch('learner_api.monthly_actuals.monthly_snapshot', return_value=None) as snapshot:
            chart = dashboard['monthly_hours'](self.owner, [entry], {}, current_month='2026-10')
        snapshot.assert_called_once_with(self.owner, targets={})
        self.assertEqual(chart['months'], [{'month': '2026-09', 'actual_hours': 0.5,
                                          'not_accepted_hours': 0, 'submitted_hours': 0, 'verification_hours': 0,
                                          'training_plan_target': None}])
        self.scope['entries_for'] = Mock(return_value=[entry])
        found, original_record = self.scope['content_row'](self.owner, '2026-09', row['id'])
        self.assertEqual(found['id'], row['id'])
        self.assertEqual(original_record, original)
        with self.assertRaises(ServiceError):
            self.scope['content_row'](self.owner, '2026-10', row['id'])

    def test_new_submission_fallback_uses_uk_month_and_saved_start(self):
        self.query.return_value = []
        entry = {'id': 2, 'ksbs': [], 'accepted': True, 'actual_seconds': 900,
                 'reporting_month': '2026-10', 'submitted_at': '2026-09-30T23:30:00Z',
                 'started_at': '2026-09-30T23:15:00Z'}
        row = self.scope['rows_for'](self.owner, [entry])[0]
        self.assertEqual(row['activity_date'], '2026-10-01')
        self.assertEqual(row['reporting_month'], '2026-10')
        self.assertEqual(row['timestamp_label'], '00:15:00 - 00:30:00')
        report_start = {**entry, 'started_at': None, 'reporting_started_at': entry['started_at']}
        self.assertEqual(self.scope['rows_for'](self.owner, [report_start])[0]['timestamp_label'],
                         '00:15:00 - 00:30:00')
        for missing in (None, ''):
            single = self.scope['rows_for'](self.owner, [{**entry, 'started_at': missing,
                                                          'declared_completed_at': missing}])[0]
            self.assertEqual(single['timestamp_label'], '00:30:00')

    def test_completion_policy_preserves_older_and_missing_submission_records(self):
        cases = [
            {'reporting_month': '2026-09', 'submitted_at': '2026-09-20T12:00:00Z',
             'declared_completed_at': '2026-09-19T10:00:00Z'},
            {'reporting_month': '2025-11', 'submitted_at': '2026-10-20T12:00:00Z',
             'source_system': 'journal', 'reporting_timestamp_label': 'Input'},
            {'reporting_month': '2026-10', 'submitted_at': None,
             'reporting_timestamp_label': 'attended'},
        ]
        for entry in cases:
            with self.subTest(entry=entry):
                self.assertEqual(self.scope['allocations'](entry), [entry])

    def test_declared_completion_handles_uk_dst_without_changing_seconds_or_acceptance(self):
        for value, expected in [('2026-10-24T23:30:00Z', '00:30:00'),
                                ('2026-10-25T02:30:00Z', '02:30:00'),
                                ('2026-10-25T14:30:00', '14:30:00')]:
            with self.subTest(value=value):
                entry = {'submitted_at': '2026-11-02T12:00:00Z', 'declared_completed_at': value,
                         'reporting_month': '2026-11', 'actual_seconds': 123, 'accepted': False}
                part = self.scope['allocations'](entry)[0]
                self.assertEqual(part['reporting_month'], '2026-10')
                self.assertEqual(part['reporting_timestamp_label'], expected)
                self.assertEqual(part['actual_seconds'], 123)
                self.assertFalse(part['accepted'])

    def test_staff_input_date_reaches_activity_log_without_inventing_a_timestamp(self):
        self.query.return_value=[]
        entry={'id':1,'accepted':True,'actual_seconds':3617,'actual_basis':'staff:module-progress','reporting_month':'2026-10',
            'reporting_timestamp_label':'Input','reporting_started_at':None,'reporting_ended_at':None,'ksbs':[],
            'source_payload':{'staff_time_entry':{'mode':'input','activity_date':'2026-10-01'}}}
        row=self.scope['rows_for'](self.owner,[entry])[0]
        self.assertEqual(row['activity_date'],'2026-10-01')
        self.assertEqual(row['timestamp_label'],'Input')
        self.assertAlmostEqual(row['actual_hours'],3617/3600)
        self.assertIsNone(entry['reporting_started_at']);self.assertIsNone(entry['reporting_ended_at'])
        for day in ('2026-09-30','2026-02-30'):
            invalid={**entry,'source_payload':{'staff_time_entry':{'mode':'input','activity_date':day}}}
            self.assertIsNone(self.scope['input_activity_date'](invalid))
    def test_completion_status_does_not_invent_accepted_otj_hours(self):
        completed = {'activity_status': 'completed', 'accepted': False,
                     'actual_seconds': None, 'ksbs': []}
        pending = {'activity_status': 'not_started', 'accepted': False,
                   'actual_seconds': None, 'ksbs': []}
        result = self.scope['metrics_from_records']([completed, pending], {})
        self.assertEqual(result['programme']['completed'], 1)
        self.assertEqual(result['programme']['total'], 2)
        self.assertEqual(result['otjh']['actual'], 0)
        self.assertTrue(self.scope['counts_as_completed']({'activity_status': 'passed'}))
        self.assertTrue(self.scope['counts_as_completed']({
            'activity_status': 'not accepted',
            'sources': [{'activity_status': 'completed', 'completed': True}],
        }))
        self.assertFalse(self.scope['counts_as_completed']({'activity_status': 'not accepted'}))

    def test_native_mcm_credit_reaches_log_and_hours_without_becoming_a_component(self):
        component = {'kind': 'component', 'activity_status': 'completed', 'accepted': True,
                     'actual_seconds': 3600, 'ksbs': []}
        review = {'id': 91, 'kind': 'native_review', 'component_title': 'Monthly Coaching Meeting',
                  'component_type': 'review', 'activity_status': 'Completed', 'accepted': True,
                  'actual_seconds': 9000, 'submitted_at': '2026-11-02T10:00:00Z',
                  'reporting_started_at': '2026-11-02T10:00:00Z', 'reporting_month': '2026-11',
                  'ksbs': []}
        metrics = self.scope['metrics_from_records']([component, review], {})
        self.assertEqual(metrics['otjh']['actual'], 3.5)
        self.assertEqual(metrics['programme']['total'], 1)
        self.assertEqual(metrics['programme']['completed'], 1)
        self.query.return_value = []
        row = self.scope['rows_for'](self.owner, [review])[0]
        self.assertEqual(row['reporting_month'], '2026-11')
        self.assertEqual(row['actual_hours'], 2.5)
        self.assertTrue(row['accepted'])

    def test_untimed_completion_is_visible_for_review_without_awarding_hours(self):
        entry = {'id': 'subject:50:10', 'component_title': 'Synthetic reading',
                 'kind': 'component', 'completed': True, 'completion_only': True,
                 'accepted': False, 'actual_seconds': None, 'ksbs': [],
                 'reporting_month': '2026-10', 'reporting_started_at': '2026-10-12T10:00:00Z'}
        self.query.return_value = []
        row = self.scope['rows_for'](self.owner, [entry])[0]
        self.assertEqual(row['reporting_month'], '2026-10')
        self.assertEqual(row['activity_date'], '2026-10-12')
        self.assertFalse(row['actual_hours_recorded'])
        self.assertEqual(row['actual_hours'], 0)
        self.assertFalse(row['accepted'])
        self.assertEqual(self.scope['allocations'](entry), [])
        self.assertEqual(self.scope['metrics_from_records']([entry], {})['otjh']['actual'], 0)
        self.query.reset_mock()
        content = self.scope['content'](row, self.owner, entry)
        self.assertIn('without a recorded study duration', content['parts'][0]['html'])
        self.query.assert_not_called()

    def test_recorded_zero_duration_is_distinct_from_unavailable_duration(self):
        self.query.return_value = []
        entry = {'id': 1, 'accepted': True, 'actual_seconds': 0, 'ksbs': [],
                 'reporting_month': '2026-09', 'component_title': 'Synthetic zero duration'}
        row = self.scope['rows_for'](self.owner, [entry])[0]
        self.assertTrue(row['actual_hours_recorded'])
        self.assertEqual(row['actual_hours'], 0)

    def test_journal_date_corrects_an_import_timestamp_without_moving_hours(self):
        entry = {'id': 1, 'source_system': 'journal', 'accepted': True,
                 'actual_seconds': 2700, 'reporting_month': '2025-11', 'ksbs': [],
                 'reporting_started_at': '2026-08-20T13:07:44+00:00',
                 'reporting_timestamp_label': '13:07:44 - 13:52:44'}
        route = {'source_system': 'journal', 'month': '2025-11', 'activity_date': '2025-11-06'}
        self.query.side_effect = [[{'payload': entry, 'journal_routes': [route]}], []]
        loaded = self.scope['entries_for'](self.owner)
        result = self.scope['rows_for'](self.owner, loaded)[0]
        self.assertEqual(result['activity_date'], '2025-11-06')
        self.assertEqual(result['reporting_month'], '2025-11')
        self.assertEqual(result['actual_hours'], 0.75)
        self.assertTrue(result['accepted'])
        self.assertEqual(result['timestamp_label'], entry['reporting_timestamp_label'])
        self.assertEqual(loaded[0]['reporting_started_at'], entry['reporting_started_at'])
        self.assertEqual(loaded[0]['journal_routes'], [route])
        sql, params = self.query.call_args_list[0].args
        self.assertIn("'activity_date',j.activity_date", sql)
        self.assertIn('j.learner_id=p.learner_id', sql)
        self.assertNotIn('canonical_learner_id', sql)
        self.assertIn('s.learner_id=p.learner_id AND s.canonical_progress_id=p.id', sql)
        self.assertIn('progress.learner_id=ANY(%s)', sql)
        self.assertEqual(params, [[self.owner['id']]])

    def test_journal_date_does_not_guess_from_ambiguous_or_wrong_month_sources(self):
        route = {'source_system': 'journal', 'month': '2025-11', 'activity_date': '2025-11-06'}
        entry = {'id': 1, 'source_system': 'journal', 'accepted': True,
                 'actual_seconds': 300, 'reporting_month': '2025-11', 'ksbs': [],
                 'reporting_started_at': '2026-08-20T13:07:44+00:00'}
        self.query.return_value = []
        for routes in ([], [{**route, 'activity_date': None}],
                       [{**route, 'activity_date': '2025-11-31'}],
                       [{**route, 'month': '2026-08'}],
                       [{**route, 'activity_date': '2026-08-20'}],
                       [{**route, 'source_system': 'old_lms'}],
                       [route, {**route, 'activity_date': '2025-11-07'}]):
            with self.subTest(routes=routes):
                result = self.scope['rows_for'](self.owner, [{**entry, 'journal_routes': routes}])[0]
                self.assertEqual(result['activity_date'], '2026-08-20')
                self.assertEqual(result['reporting_month'], '2025-11')
        duplicate_routes = {**entry, 'journal_routes': [route, dict(route)]}
        self.assertEqual(self.scope['rows_for'](self.owner, [duplicate_routes])[0]['activity_date'], '2025-11-06')

    def test_journal_date_fills_a_missing_date_only_from_a_valid_link(self):
        entry = {'id': 1, 'source_system': 'journal', 'accepted': True,
                 'actual_seconds': 300, 'reporting_month': '2025-11', 'ksbs': [],
                 'journal_routes': [{'source_system': 'journal', 'month': '2025-11',
                                     'activity_date': '2025-11-06'}]}
        self.query.return_value = []
        result = self.scope['rows_for'](self.owner, [entry])[0]
        self.assertEqual(result['activity_date'], '2025-11-06')
        self.assertEqual(result['reporting_month'], '2025-11')
        self.assertEqual(result['actual_hours'], 300 / 3600)
        unlinked = {**entry, 'journal_routes': []}
        self.assertFalse(self.scope['rows_for'](self.owner, [unlinked])[0]['activity_date'])

    def test_journal_date_preserves_native_and_already_consistent_dates(self):
        route = {'source_system': 'journal', 'month': '2025-11', 'activity_date': '2025-11-06'}
        entry = {'id': 1, 'source_system': 'old_lms', 'accepted': True,
                 'actual_seconds': 300, 'reporting_month': '2025-11', 'ksbs': [],
                 'reporting_started_at': '2026-08-20T13:07:44+00:00', 'journal_routes': [route]}
        self.query.return_value = []
        self.assertEqual(self.scope['rows_for'](self.owner, [entry])[0]['activity_date'], '2026-08-20')
        consistent = {**entry, 'source_system': 'journal', 'reporting_started_at': '2025-11-20T13:07:44+00:00'}
        self.assertEqual(self.scope['rows_for'](self.owner, [consistent])[0]['activity_date'], '2025-11-20')
        boundary = {**entry, 'source_system': 'journal', 'reporting_month': '2026-09',
                    'reporting_started_at': '2026-08-31T23:30:00+00:00',
                    'journal_routes': [{**route, 'month': '2026-09', 'activity_date': '2026-09-15'}]}
        self.assertEqual(self.scope['rows_for'](self.owner, [boundary])[0]['activity_date'], '2026-09-01')

    def test_estimate_metadata_does_not_override_stored_hours_acceptance_or_month(self):
        entry = {'id': 1, 'accepted': True, 'actual_seconds': 3600,
                 'reporting_month': '2026-09', 'ksbs': [],
                 'source_payload': {'reconciliation': {'reporting_allocation': {
                     'estimated': True, 'method': 'historical_estimate'}}},
                 'segments': [{'id': 10, 'actual_seconds': 7200, 'reporting_month': '2026-08'}]}
        rejected = {**entry, 'id': 2, 'accepted': False}
        self.assertTrue(self.scope['counts_as_actual'](entry))
        self.assertFalse(self.scope['counts_as_actual'](rejected))
        self.assertEqual(self.scope['metrics_from_records']([entry, rejected], {})['otjh']['actual'], 1)
        self.query.return_value = []
        rows = self.scope['rows_for'](self.owner, [entry])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['actual_hours'], 1)
        self.assertEqual(rows[0]['reporting_month'], '2026-09')
        self.assertTrue(rows[0]['actual_estimated'])

    def test_material_preview_requires_exact_unique_activity_or_component_id(self):
        self.scope['__package__'] = 'learner_api'
        record = {'id': 20, 'actual_seconds': 9000,
                  'source_payload': {'original_source_ref': 'att:verified-session'}}
        self.scope['entries_for'] = Mock(return_value=[record])
        material = {'source_course_ref': '50', 'source_course_title': 'Course',
            'source_activity_id': 'material:10', 'source_activity_title': 'Same title',
            'curriculum_component_ref': 'COMP-10',
            'material_record_id': 100, 'material_title': 'Same title', 'backup_status': 'available',
            'material_blob_container': 'private', 'material_blob_name': 'hash',
            'material_blob_content_type': 'application/pdf'}
        sibling = {**material, 'source_activity_id': 'material:11',
                   'curriculum_component_ref': 'COMP-11', 'material_record_id': 101}
        self.query.return_value = [material, sibling]
        signer = Mock(return_value='https://materials.example/owned-file')
        item = {'id': 9, 'progress_id': 20, 'title': 'Same title', 'category': 'Attendance'}
        with patch.dict(sys.modules, {'django.conf': SimpleNamespace(settings=SimpleNamespace()),
                'learner_api.material_storage': SimpleNamespace(read_url=signer)}):
            self.assertEqual(self.scope['material_parts'](item, self.owner), [])
            signer.assert_not_called()
            self.assertEqual(self.query.call_count, 1)
            record['curriculum_component_ref'] = 'COMP-11'
            self.assertEqual([p['id'] for p in self.scope['material_parts'](item, self.owner)], [101])
            record['sources'] = [{'source_system': 'old_lms', 'source_course_ref': '50',
                                  'source_activity_id': 'material:10'}]
            self.assertEqual([p['id'] for p in self.scope['material_parts'](item, self.owner)], [100])
            record['sources'][0]['source_activity_id'] = 'quiz:10'
            self.assertEqual(self.scope['material_parts'](item, self.owner), [])
            record['sources'][0]['source_activity_id'] = 'material:10'
            record['sources'].append({**record['sources'][0], 'source_activity_id': 'material:11'})
            self.assertEqual(self.scope['material_parts'](item, self.owner), [])
            record['sources'] = [{**record['sources'][0], 'source_course_ref': '999'}]
            self.assertEqual(self.scope['material_parts'](item, self.owner), [])
            self.assertEqual(record['actual_seconds'], 9000)

    def test_monthly_material_redirect_checks_owner_month_row_and_material(self):
        row = {'id': 9, 'progress_id': 20}
        parts = [{'id': 100, 'url': 'https://materials.example/private?sig=test'}]
        scope = {'scope': Mock(return_value=({'id': 271, '_profile': self.owner}, 'learner')),
            'valid_month': lambda month: None,
            'canonical': SimpleNamespace(enabled=lambda _: True, content_row=Mock(return_value=(row, {'id': 20})), material_parts=Mock(return_value=parts),
                content=Mock(return_value={'id': 9, 'parts': [dict(parts[0])]})),
            'detail_data': Mock(return_value={'source': 'lms', 'rows': [row]}),
            'old': SimpleNamespace(ServiceError=ServiceError),
            'HttpResponseRedirect': lambda url: {'Location': url}, 'JsonResponse': lambda value: value}
        functions('monthly_logs.py', scope, {'canonical_material', 'material_response', 'content', 'content_response'})
        response = scope['canonical_material'](None, 271, '2026-08', 9, 100)
        self.assertEqual(response['Location'], parts[0]['url'])
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        payload = scope['content'](None, 271, '2026-08', 9)
        self.assertEqual(payload['parts'][0]['url'], '/learner_api/monthly-logs/271/2026-08/activities/9/materials/100/')
        with self.assertRaises(ServiceError):
            scope['canonical_material'](None, 271, '2026-08', 9, 999)
        scope['canonical'].content_row.side_effect = ServiceError('Missing row', 'not_found', 404)
        scope['canonical'].material_parts.reset_mock()
        with self.assertRaises(ServiceError):
            scope['canonical_material'](None, 271, '2026-09', 9, 100)
        scope['canonical'].material_parts.assert_not_called()
        scope['scope'].side_effect = ServiceError('Not allowed', 'forbidden', 403)
        scope['detail_data'].reset_mock()
        with self.assertRaises(ServiceError):
            scope['canonical_material'](None, 999, '2026-08', 9, 100)
        scope['detail_data'].assert_not_called()

    def test_monthly_content_uses_owned_azure_material_and_keeps_notes(self):
        self.scope['__package__'] = 'learner_api'
        self.scope['entries_for'] = Mock(return_value=[{'id': 20, 'accepted': True, 'actual_seconds': 60,
            'component_ref': 'journal:42',
            'journal_routes': [{'group_id': 50, 'activity_id': 10, 'source_ref': 'la:50:10'}],
            'source_payload': {'original_source_ref': 'la:50:10'}}])
        self.query.return_value = [{'source_course_ref': '50', 'source_course_title': 'Course',
            'source_activity_id': 'material:10', 'source_activity_title': 'PDF',
            'material_record_id': 100, 'material_title': 'Local PDF', 'backup_status': 'available',
            'material_blob_container': 'private', 'material_blob_name': 'hash',
            'material_blob_content_type': 'application/pdf'}]
        read_url = Mock(return_value='https://materials.blob.core.windows.net/private/hash?sig=test')
        item = {'id': 9, 'progress_id': 20, 'title': 'Activity', 'category': 'Reading',
                'completion_note': '<private note>'}
        with patch.dict(sys.modules, {'django.conf': SimpleNamespace(settings=SimpleNamespace()),
                'learner_api.material_storage': SimpleNamespace(read_url=read_url)}):
            result = self.scope['content'](item, self.owner)
            self.assertEqual(result['parts'][0]['url'], read_url.return_value)
            self.assertEqual(result['parts'][0]['content_type'], 'application/pdf')
            self.assertIn('&lt;private note&gt;', result['parts'][1]['html'])
            self.assertEqual(self.query.call_args_list[0].args[1], [self.owner['id']])
            self.assertNotIn('Last_audit', self.query.call_args_list[0].args[0])
            self.assertIn('m.material_id=a.source_material_id', self.query.call_args_list[0].args[0])
            read_url.reset_mock()
            self.query.return_value[0]['backup_status'] = 'pending'
            pending = self.scope['content'](item, self.owner)
            self.assertIsNone(pending['parts'][0]['url'])
            self.assertIn('not ready', pending['parts'][0]['html'])
            read_url.assert_not_called()
            self.query.return_value[0]['payload'] = {'text_body': '<p>Original reading</p>',
                'quiz_questions': [{'question_text': 'Question?'}]}
            combined = self.scope['content'](item, self.owner)['parts'][0]
            self.assertEqual(combined['html'], '<p>Original reading</p>')
            self.assertEqual(len(combined['quiz']['definition']['questions']), 1)
            self.assertIsNone(combined['url'])
            self.scope['entries_for'].return_value = []
            self.query.reset_mock()
            result = self.scope['content'](item, self.owner)
            self.assertIsNone(result['parts'][0]['url'])
            self.query.assert_not_called()
            read_url.assert_not_called()

    def test_content_row_reuses_records_and_rejects_other_month(self):
        records = [{'id': 20}]
        self.scope['entries_for'] = Mock(return_value=records)
        self.scope['rows_for'] = Mock(return_value=[{'id': 7, 'progress_id': 20, 'reporting_month': '2025-07'}])
        row, record = self.scope['content_row'](self.owner, '2025-07', 7)
        self.assertIs(record, records[0])
        self.scope['entries_for'].assert_called_once_with(self.owner)
        self.scope['rows_for'].assert_called_once_with(self.owner, records)
        self.query.return_value = []  # No verified historical alias in this fixture.
        with self.assertRaises(ServiceError):
            self.scope['content_row'](self.owner, '2025-08', 7)
        with self.assertRaises(ServiceError):
            self.scope['content_row'](self.owner, '2025-07', 99)

    def test_material_questions_exclude_grading_keys(self):
        from learner_api.source_material_content import material_quiz_definition
        definition = material_quiz_definition({'quiz_questions': [{'question_body': 'Question?',
            'correct_answer': 'Secret', 'options': [{'option_body': 'Option', 'is_correct': True}]}]})
        self.assertEqual(definition['questions'][0]['answer_options'], [{'option_text': 'Option'}])
        self.assertNotIn('correct', json.dumps(definition))
        self.assertIsNone(material_quiz_definition({'quiz_questions': []}))

    def test_local_quiz_reads_exact_component_and_saved_answers(self):
        item = {'id': 7, 'title': 'Quiz', 'category': 'Quiz'}
        record = {'id': 20, 'passed': True, 'attempt': 2}
        quiz = {'id': 50, 'title': 'Local quiz', 'short_description': None, 'show_correct_answer': False}
        question = {'question_id': 1, 'question_text': 'Question?', 'question_type': 'single_choice',
                    'answer_options': [{'option_id': 4, 'option_text': 'Selected'}, {'option_id': 5, 'option_text': 'Other'}]}
        self.query.side_effect = [[quiz], [{**question, 'answer_options': json.dumps(question['answer_options'])}], [], []]
        parts = self.scope['component_parts'](item, self.owner, record)
        self.assertEqual(len(parts[0]['quiz']['definition']['questions']), 1)
        self.assertIsInstance(parts[0]['quiz']['definition']['questions'][0]['answer_options'], list)
        self.assertIsNone(parts[0]['quiz']['attempt'])
        first_sql, first_params = self.query.call_args_list[0].args
        self.assertEqual(first_params, [20, self.owner['id']])
        self.assertIn('c.id=p.component_ref', first_sql)
        self.assertIn('q.id::text=p.quiz_ref', first_sql)
        self.query.side_effect = [[quiz], [{**question, 'answer_options': json.dumps(question['answer_options'])}], [{'question_ref': 1, 'chosen_answer_ref': 4,
            'is_correct': True, 'selected': [], 'correct': [4]}], []]
        saved = self.scope['component_parts'](item, self.owner, record)[0]['quiz']['attempt']
        self.assertEqual(saved['quiz_body']['questions'][0]['learner_selected_answers'], ['Selected'])
        self.assertEqual(saved['quiz_body']['questions'][0]['correct_answers'], [])
        self.query.side_effect = [[quiz], [{**question, 'answer_options': 'invalid json'}]]
        with self.assertRaises(ServiceError):
            self.scope['component_parts'](item, self.owner, record)
        self.query.side_effect = [[quiz, {**quiz, 'id': 51}], []]
        self.assertEqual(self.scope['component_parts'](item, self.owner, record), [])
        self.query.side_effect = [[], []]
        self.assertEqual(self.scope['component_parts'](item, self.owner, record), [])

    def test_imported_quiz_uses_explicit_quiz_id_and_never_related_file(self):
        item = {'id': 7, 'title': 'Quiz', 'category': 'Quiz'}
        self.query.return_value = [{'id': 100, 'payload': {'quiz_questions': [{'question_text': 'Original question'}]}}]
        self.scope['__package__'] = 'learner_api'
        part = self.scope['source_quiz_parts'](item, self.owner, {'id': 20})[0]
        self.assertIsNone(part['url'])
        self.assertEqual(len(part['quiz']['definition']['questions']), 1)
        sql, params = self.query.call_args.args
        self.assertIn("m.payload->>'quiz_id'", sql)
        self.assertEqual(params, [20, self.owner['id'], 20, self.owner['id'], self.owner['id']])
        self.query.return_value *= 2
        self.assertEqual(self.scope['source_quiz_parts'](item, self.owner, {'id': 20}), [])

    def setUp(self):
        # These ledger fixtures contain no live register evidence. The register's
        # real SQL, ownership and protected months have a separate SQLite suite.
        self.enterContext(patch('learner_api.attendance_otjh.read_bulk', side_effect=lambda owners, read, **kwargs:
            {int(o['id']): {'lectures': [], 'protected': {}, 'frozen_rows': []} for o in owners}))
        self.query = Mock()
        self.scope = adapter(self.query)
        self.owner = {'id': 510, 'enrolment_id': 271, 'aptem_id': 3582, 'programme_id': 'PROG-ME-L4', 'name': 'Synthetic learner',
                      'account_record_id': 271, 'email': 'learner@example.test',
                      'account_email': 'learner@example.test', 'account_aptem_id': '3582'}

    def test_training_facts_keep_authoritative_hours_completion_and_lineage(self):
        entry = {'id': 1, 'learner_id': 510, 'actual_basis': 'staff:module-progress',
                 'actual_seconds': 1800, 'accepted': True, 'module_ref': 'M1',
                 'feed_kind': 'attendance_confirmation', 'source_payload': {
                     'original_source_ref': 'la:20:30',
                     'course_display_placement': {'course_id': 20, 'section': 'introduction'}}}
        self.query.return_value = [{'payload': entry, 'ksbs': ['K1'],
                                    'segments': [{'id': 2}], 'sources': [],
                                    'historical_components': []}]
        compact = self.scope['entries_for'](self.owner, training_summary=True)
        compact_sql, params = self.query.call_args.args
        self.assertIn('progress.learner_id=ANY(%s)', compact_sql)
        self.assertEqual(params, [[self.owner['id']]])
        self.assertEqual(compact[0]['actual_seconds'], 1800)
        self.assertEqual(compact[0]['actual_basis'], 'staff:module-progress')
        self.assertTrue(self.scope['counts_as_completed'](compact[0]))
        self.assertEqual(compact[0]['ksbs'], ['K1'])
        self.assertEqual(compact[0]['source_payload'], entry['source_payload'])
        self.assertNotIn('SELECT progress.*', compact_sql)
        self.assertIn('progress.declared_completed_at', compact_sql)
        self.assertNotIn('to_jsonb(s) ORDER BY s.segment_order', compact_sql)
        self.assertNotIn('to_jsonb(h) ORDER BY h.id', compact_sql)
        self.assertIn('course_display_placement', compact_sql)
        self.assertIn('progress.feed_kind', compact_sql)
        legacy = self.scope['entries_for'](self.owner)
        legacy_sql, _ = self.query.call_args.args
        self.assertIn('SELECT progress.*', legacy_sql)
        self.assertIn('to_jsonb(h) ORDER BY h.id', legacy_sql)
        self.assertEqual(compact, legacy)

    def test_selected_catalogue_filters_owned_courses_before_activity_read(self):
        self.query.return_value = []
        self.scope['source_subjects'](271, lambda items: {'activities': items},
            owner=self.owner, records=[], include_totals=False,
            course_ids=[20], module_ids=['M1'])
        sql, params = self.query.call_args.args
        self.assertEqual(params, [510, ['20'], ['M1']])
        self.assertIn('m.learner_id=%s', sql)
        self.assertIn('c.source_course_ref=ANY(%s)', sql)
        self.assertIn('c.curriculum_module_ref=ANY(%s)', sql)
        self.assertEqual(self.query.call_count, 1)


    def test_current_completion_cannot_replace_ledger_hours_or_add_submissions(self):
        stored = [
            {'id': 1, 'accepted': True, 'actual_seconds': 1200, 'reporting_month': '2026-08', 'ksbs': []},
            {'id': 2, 'accepted': False, 'actual_seconds': None, 'reporting_month': '2026-09', 'ksbs': []},
            {'id': 3, 'accepted': True, 'actual_seconds': 1800, 'reporting_month': None, 'ksbs': []},
        ]
        current = [
            {**stored[0], 'actual_seconds': 9900, 'reporting_month': '2026-10', 'accepted': False,
             'completed': True, 'achieved_score': 80, 'total_score': 100},
            {**stored[1], 'actual_seconds': 3600, 'accepted': True, 'completed': True},
            {'id': 'reflection:4', 'accepted': True, 'actual_seconds': 7200, 'ksbs': []},
        ]
        result = self.scope['progress_records_with_completion'](stored, current)
        self.assertEqual([r['id'] for r in result], [1, 2, 3])
        self.assertEqual([r['actual_seconds'] for r in result], [1200, None, 1800])
        self.assertEqual([r['accepted'] for r in result], [True, False, True])
        self.assertEqual([r['reporting_month'] for r in result], ['2026-08', '2026-09', None])
        self.assertTrue(result[0]['completed'])
        self.assertEqual(result[0]['achieved_score'], 80)
        self.assertNotIn('completed', stored[0])
        self.assertEqual(self.scope['metrics_from_records'](result, {})['otjh']['actual'], .8333)

    def test_unsynchronised_direct_save_uses_projected_time_and_decision(self):
        stored = [
            {'id': 1, 'component_link_source': 'direct', 'source_system': '', 'accepted': True,
             'actual_seconds': None, 'reporting_month': '', 'segments': [], 'ksbs': []},
            {'id': 2, 'component_link_source': 'direct', 'source_system': '', 'accepted': True,
             'actual_seconds': None, 'reporting_month': '', 'segments': [], 'ksbs': [],
             'component_type': 'assignment'},
            {'id': 3, 'component_link_source': 'direct', 'source_system': '', 'accepted': True,
             'actual_seconds': 600, 'reporting_month': '2026-09', 'segments': [], 'ksbs': []},
        ]
        current = [
            {**stored[0], 'accepted': True, 'actual_seconds': 1800, 'reporting_month': '2026-10',
             'activity_status': 'Completed'},
            # An assignment awaiting tutor review is submitted, not accepted.
            {**stored[1], 'accepted': False, 'actual_seconds': 3600, 'reporting_month': '2026-10',
             'activity_status': 'Submitted'},
            {**stored[2], 'actual_seconds': 9900, 'reporting_month': '2026-10'},
        ]
        result = self.scope['progress_records_with_completion'](stored, current)
        self.assertEqual([r['actual_seconds'] for r in result], [1800, 3600, 600])
        self.assertEqual([r['accepted'] for r in result], [True, False, True])
        self.assertEqual([r['reporting_month'] for r in result], ['2026-10', '2026-10', '2026-09'])
        self.assertEqual(self.scope['metrics_from_records'](result, {})['otjh']['actual'], .6667)

    def test_legacy_extra_activity_never_supplements_canonical_actual_hours(self):
        from .test_current_learning_no_db import adapter as current_adapter
        merge = current_adapter()['merge_submissions']
        assignment = {'id': 1, 'accepted': True, 'actual_seconds': 3600,
                      'component_ref': 'assignment', 'expected_otjh': 2, 'ksbs': []}
        extra = {'id': 'extra', 'activity_type': 'extra_activity', 'actual_time_hours': '1',
                 'activity_month': '2026-09', 'submitted_at': '2026-10-23T13:00:00Z', 'ksb_codes': []}
        for status in ('draft', 'submitted_for_tutor_review', 'accepted', 'partial', 'referred', 'rejected'):
            with self.subTest(status=status):
                projected = merge([assignment], [{**extra, 'status': status}])
                records = self.scope['progress_records_with_completion']([assignment], projected)
                metrics = self.scope['metrics_from_records'](records, {'2026-09': 2})
                hours = metrics['otjh']
                self.assertEqual(hours['actual'], 1)
                self.assertEqual(hours['planned'], 2)
                self.assertEqual(assignment['actual_seconds'], 3600)
                self.assertEqual(metrics['programme']['total'], 1)
                self.assertEqual(len(records), 1)

    def test_single_reader_retains_distinct_accepted_rows_sharing_a_source_key(self):
        first = {'id': 1, 'canonical_activity_key': 'shared', 'accepted': True,
                 'actual_seconds': 1800, 'reporting_month': '2026-08'}
        second = {**first, 'id': 2, 'actual_seconds': 3600}
        self.query.return_value = [{'payload': r, 'ksbs': []} for r in (first, second)]
        self.scope['current_records'] = lambda owner, loaded: [
            {**loaded[0], 'actual_seconds': 99999},
            {'id': 'reflection:3', 'accepted': True, 'actual_seconds': 7200},
        ]
        result = self.scope['entries_for'](self.owner)
        self.assertEqual([r['id'] for r in result], [1, 2])
        self.assertEqual(self.scope['metrics_from_records'](result, {})['otjh']['actual'], 1.5)
        sql, params = self.query.call_args.args
        self.assertIn('progress.learner_id=ANY(%s)', sql)
        self.assertEqual(params, [[510]])
        self.assertIn('progress.deleted_at IS NULL', sql)
        self.assertNotIn('row_number()', sql)

    def test_bulk_reader_uses_stored_seconds_despite_segments_and_current_saves(self):
        self.query.side_effect = [
            [self.owner],
            [{'owner_id': 510, 'id': 1, 'accepted': True, 'actual_seconds': 3600,
              'reporting_month': '2026-08', 'source_payload': {}}],
            [],
            [{'progress_id': 1, 'payload': {'id': 10, 'actual_seconds': 9000, 'reporting_month': '2026-09'}}],
            [], [], [],
        ]
        self.scope['current_records_bulk'] = lambda owners, records: {
            271: [{**records[510][0], 'actual_seconds': 18000, 'reporting_month': '2026-10'},
                  {'id': 'reflection:7', 'accepted': True, 'actual_seconds': 3600, 'ksbs': []}]
        }
        result = self.scope['metrics_bulk']([271])
        self.assertEqual(result[271]['otjh']['actual'], 1)
        self.assertEqual(result[271]['programme']['total'], 1)
        sql, params = self.query.call_args_list[1].args
        self.assertEqual(params, [[510]])
        self.assertIn('p.deleted_at IS NULL', sql)
        self.assertNotIn('canonical_rank', sql)

    def test_unlinked_learner_does_not_guess_identity(self):
        self.query.return_value = []
        self.assertIsNone(self.scope['profile'](272))
        self.assertEqual(self.scope['entries'](272), [])
        self.assertEqual(self.scope['activity_rows'](272), [])
        self.assertTrue(all(call.args[1] == [272] for call in self.query.call_args_list))

    def test_metrics_fail_closed_when_the_ssot_identity_is_missing(self):
        self.query.return_value = []
        with self.assertRaises(ServiceError) as error:
            self.scope['metrics'](272)
        self.assertEqual(error.exception.code, 'ssot_identity_required')
        self.assertEqual(error.exception.status, 409)

    def test_rollout_is_not_limited_to_named_pilot_students(self):
        self.query.return_value = [{**self.owner, 'id': 700, 'enrolment_id': 500}]
        self.assertTrue(self.scope['enabled'](500))

    def test_second_pilot_keeps_identity_entries_and_documents_separate(self):
        owner = {'id': 536, 'enrolment_id': 234, 'aptem_id': 4691,
                 'programme_id': 'PROG-20260907141619067932',
                 'account_record_id': 234, 'email': 'other@example.test',
                 'account_email': 'other@example.test', 'account_aptem_id': '4691'}
        self.query.side_effect = [[owner], [{'payload': {'id': 99, 'kind': 'reading',
            'accepted': True, 'actual_seconds': 3600, 'reporting_month': '2026-08'}, 'ksbs': []}],
            [{'id': 8, 'progress_id': 99, 'display_name': 'Evidence.pdf', 'content_type': 'application/pdf'}]]
        rows = self.scope['activity_rows'](234)
        self.assertEqual(self.query.call_args_list[0].args[1], [234])
        self.assertIn('progress.learner_id=ANY(%s)', self.query.call_args_list[1].args[0])
        self.assertEqual(self.query.call_args_list[1].args[1], [[536]])
        self.assertEqual(self.query.call_args_list[2].args[1], [536])
        self.assertEqual(rows[0]['documents'][0]['url'], '/learner_api/monthly-logs/234/canonical-documents/8/')

    def test_metrics_use_final_records_and_accepted_hours_not_source_snapshots(self):
        self.scope['profile'] = Mock(return_value=self.owner)
        self.scope['entries_for'] = Mock(return_value=[
            {'id': 1, 'accepted': True, 'actual_seconds': 1800, 'ksbs': ['K1', 'K1']},
            {'id': 2, 'accepted': False, 'actual_seconds': 7200, 'ksbs': ['K1', 'S1']},
            {'id': 3, 'accepted': True, 'actual_seconds': None, 'ksbs': ['S1']},
        ])
        self.scope['targets_for'] = Mock(return_value={})
        result = self.scope['metrics'](271)
        self.assertEqual(result['programme']['total'], 3)
        self.assertEqual(result['programme']['completed'], 2)
        self.assertEqual(result['programme']['percent'], 66.67)
        self.assertEqual(result['otjh']['completed_actual'], 0.5)
        self.assertIsNone(result['otjh']['planned'])
        self.assertIsNone(result['aptem_planned_total'])
        self.assertEqual(result['ksb']['total'], 4)
        self.assertEqual(result['ksb']['completed'], 2)
        self.scope['targets_for'].return_value = {'2026-07': 12, '2026-08': 15}
        self.assertEqual(self.scope['metrics'](271)['otjh']['planned'], 27)

    def test_source_lineage_does_not_discard_an_accepted_canonical_row(self):
        self.scope['profile'] = Mock(return_value=self.owner)
        self.scope['entries_for'] = Mock(return_value=[
            {'id': 1, 'source_system': 'old_lms', 'accepted': True, 'actual_seconds': 10800, 'ksbs': []},
            {'id': 2, 'source_system': 'journal', 'accepted': True, 'actual_seconds': 1800, 'ksbs': []},
        ])
        self.scope['targets_for'] = Mock(return_value={})
        result = self.scope['metrics'](271)
        self.assertEqual(result['otjh']['actual'], 3.5)
        self.assertEqual(result['programme']['historicalCompleted'], 2)

        self.scope['entries_for'] = Mock(return_value=[
            {'id': 1, 'source_system': 'old_lms', 'accepted': True, 'actual_seconds': 10800,
             'reporting_month': '2026-08', 'source_payload': {}, 'ksbs': []},
        ])
        self.query.return_value = []
        row = self.scope['rows_for'](self.owner)[0]
        self.assertTrue(row['accepted'])  # preserve the stored decision for the detail view
        self.assertEqual(row['source_system'], 'old_lms')

    def test_progress_month_and_seconds_remain_authoritative_with_segments(self):
        entry = {'id': 1, 'accepted': True, 'actual_seconds': 7200, 'ksbs': ['K1'],
                 'reporting_month': '2026-09',
                 'segments': [{'id': 10, 'actual_seconds': 1800, 'reporting_month': '2026-07'},
                              {'id': 11, 'actual_seconds': 3600, 'reporting_month': '2026-08'}]}
        self.scope['profile'] = Mock(return_value=self.owner)
        self.scope['entries_for'] = Mock(return_value=[entry])
        self.scope['targets_for'] = Mock(return_value={})
        result = self.scope['metrics'](271)
        self.assertEqual(result['programme']['total'], 1)
        self.assertEqual(result['otjh']['actual'], 2)
        self.scope['entries_for'] = Mock(return_value=[entry])
        self.query.return_value = [{'id': 9, 'progress_id': 1, 'display_name': 'Evidence.pdf', 'content_type': 'application/pdf'}]
        rows = self.scope['rows_for'](self.owner)
        self.assertEqual([r['reporting_month'] for r in rows], ['2026-09'])
        self.assertEqual([r['actual_hours'] for r in rows], [2])
        self.assertEqual(rows[0]['progress_id'], 1)
        self.assertTrue(all(len(r['documents']) == 1 for r in rows))

    def test_typed_course_lineage_takes_precedence_over_legacy_payload(self):
        records = [{'id': 1, 'source_system': 'journal', 'actual_seconds': 3600,
                    'accepted': True, 'ksbs': [], 'source_payload': {'original_source_ref': 'la:50:10'},
                    'sources': [{'source_system': 'old_lms', 'source_course_ref': '51', 'source_activity_id': 'material:10'}]}]
        activities = [{'source_activity_id': 10, 'group_id': group} for group in (50, 51)]
        result = self.scope['overlay_subjects']({'activities': activities}, records, lambda items: {'activities': items})
        self.assertFalse(result['activities'][0]['completed'])
        self.assertTrue(result['activities'][1]['completed'])

    def test_quiz_id_does_not_match_a_material_with_the_same_number(self):
        records = [{'id': 1, 'source_system': 'old_lms', 'actual_seconds': 3600,
                    'accepted': True, 'ksbs': [], 'source_payload': {'component_id': 10},
                    'sources': [{'source_system': 'old_lms', 'source_course_ref': '50', 'source_activity_id': 'quiz:10'}]}]
        result = self.scope['overlay_subjects']({'activities': [{'source_activity_id': 10, 'group_id': 50}]},
                                              records, lambda items: {'activities': items})
        self.assertFalse(result['activities'][0]['completed'])

    def test_source_subjects_use_membership_and_canonical_status_only(self):
        self.scope['profile'] = Mock(return_value=self.owner)
        self.scope['entries_for'] = Mock(return_value=[{
            'id': 20, 'accepted': True, 'actual_seconds': 3600, 'ksbs': [],
            'sources': [{'source_system': 'old_lms', 'source_course_ref': '50', 'source_activity_id': 'material:10'}]}])
        self.scope['targets_for'] = Mock(return_value={'2026-08': 10})
        self.query.side_effect = [[{'id': 3, 'source_course_ref': '50', 'source_course_title': 'Synthetic course'}],
            [{'id': 5, 'source_course_ref': '50', 'source_course_id': 3, 'source_activity_id': 'material:10',
              'source_activity_kind': 'material', 'source_activity_title': 'Reading', 'source_activity_type': 'reading',
              'source_course_title': 'Synthetic course', 'curriculum_component_ref': 'COMP-1',
              'curriculum_module_ref': 'MOD-1'}], []]
        result = self.scope['source_subjects'](271, lambda items: {'activities': items})
        self.assertEqual(result['module_count'], 1)
        self.assertEqual(result['audit_tp_planned'], 10)
        self.assertEqual(result['activities'][0]['actual'], 1)
        self.assertTrue(result['activities'][0]['completed'])
        self.assertEqual(result['activity_sources']['COMP-1']['module_id'], 'MOD-1')
        self.assertIn('membership', self.query.call_args_list[0].args[0])
        self.assertIn('m.learner_id=%s', self.query.call_args_list[0].args[0])
        self.assertEqual(self.query.call_args_list[1].args[1], [[3]])

    def test_missing_account_and_conflicting_aptem_fail_closed(self):
        for changes in ({'account_record_id': None}, {'account_aptem_id': '9000'}):
            self.query.return_value = [{**self.owner, **changes}]
            with self.assertRaises(ServiceError):
                self.scope['profile'](271)

    def test_course_distribution_uses_exact_student_links_including_quizzes(self):
        courses = [{'id': 1, 'source_course_ref': '50', 'source_course_title': 'Course A'},
                   {'id': 2, 'source_course_ref': '60', 'source_course_title': 'Course B'},
                   {'id': 3, 'source_course_ref': '70', 'source_course_title': 'Empty history'}]
        definitions = [{'source_course_ref': c, 'source_activity_id': kind + ':10',
            'source_course_title': c, 'source_activity_title': kind} for c in ('50', '60') for kind in ('material', 'quiz')]
        def record(ident, course, kind, accepted=True):
            return {'id': ident, 'accepted': accepted, 'actual_seconds': 1080, 'ksbs': [],
                'sources': [{'source_system': 'old_lms', 'source_course_ref': course, 'source_activity_id': kind + ':10'}]}
        records = [record(1, '50', 'quiz'), record(2, '60', 'material'), record(3, '60', 'quiz', False),
            {'id': 4, 'accepted': True, 'actual_seconds': 99999, 'ksbs': [],
             'historical_components': [{'source_system': 'old_lms', 'source_course_ref': '50', 'source_activity_id': 'material:10'}]}]
        records[0]['sources'] *= 2
        items, subjects, _ = self.scope['recorded_course_items'](courses, definitions, records)
        self.assertEqual(len(items), 3)
        self.assertEqual([s['id'] for s in subjects], [50, 60])
        self.assertEqual([s['catalogue_count'] for s in subjects], [2, 2])
        self.assertEqual([s['accepted_hours'] for s in subjects], [0.3, 0.3])
        self.assertFalse(items[0]['can_open_material'])
        self.assertTrue(items[1]['can_open_material'])
        self.assertFalse(items[2]['completed'])
        self.assertEqual(len({i['activity_id'] for i in items}), 3)

    def test_duplicate_profiles_fail_closed(self):
        self.query.return_value = [self.owner, self.owner]
        with self.assertRaises(ServiceError):
            self.scope['profile'](271)

    def test_bulk_metrics_use_three_canonical_queries_for_many_learners(self):
        other = {**self.owner, 'id': 511, 'enrolment_id': 272,
                 'email': 'other@example.test', 'account_email': 'other@example.test',
                 'account_record_id': 272, 'aptem_id': 3583, 'account_aptem_id': '3583'}
        self.query.side_effect = [
            [self.owner, other],
            [],
            [{'learner_id': 510, 'report_month': '2026-08', 'target_hours': 12}],
        ]

        result = self.scope['metrics_bulk']([271, 272])

        self.assertEqual(self.query.call_count, 3)
        self.assertEqual(set(result), {271, 272})
        self.assertEqual(result[271]['otjh']['planned'], 12)
        self.assertIsNone(result[272]['otjh']['planned'])
        self.assertIn('l.enrolment_id=ANY(%s)', self.query.call_args_list[0].args[0])
        self.assertIn('p.learner_id=ANY(%s)', self.query.call_args_list[1].args[0])

    def test_bulk_metrics_load_related_progress_in_constant_queries(self):
        progress = {
            'owner_id': 510, 'id': 90, 'kind': 'component', 'component_ref': 'C1',
            'component_link_source': 'direct', 'source_system': 'canonical',
            'accepted': True, 'actual_seconds': 3600, 'passed': None,
            'source_payload': {}, 'submitted_at': None,
        }
        self.query.side_effect = [
            [self.owner],
            [progress],
            [{'progress_id': 90, 'ksb_code': 'K1'}],
            [],
            [],
            [],
            [],
        ]

        result = self.scope['metrics_bulk']([271])

        self.assertEqual(self.query.call_count, 7)
        self.assertEqual(result[271]['programme']['completed'], 1)
        self.assertEqual(result[271]['otjh']['actual'], 1)
        self.assertEqual(result[271]['ksb']['completed'], 1)

    def test_verified_journal_route_precedes_payload_without_repeating_progress(self):
        courses = [{'source_course_ref': '50', 'source_course_title': 'Course A'}]
        definitions = [{'source_course_ref': '50', 'source_activity_id': 'material:10',
            'source_course_title': 'Course A', 'source_activity_title': 'Reading'}]
        route = {'group_id': 50, 'activity_id': 10, 'source_ref': 'la:50:10'}
        record = {'id': 1, 'accepted': True, 'actual_seconds': 120,
            'source_payload': {'original_source_ref': 'la:99:10'}, 'journal_routes': [route, route]}
        items, _, _ = self.scope['recorded_course_items'](courses, definitions, [record])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['actual'], 120 / 3600)
        record['journal_routes'] = [route, {**route, 'activity_id': 11, 'source_ref': 'la:50:11'}]
        record['source_payload']['original_source_ref'] = 'la:50:10'
        merged, _, _ = self.scope['recorded_course_items'](courses, definitions, [record])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]['actual'], 120 / 3600)
        for bad in ({**route, 'group_id': 99}, {**route, 'source_ref': 'att:50:10'},
                    {**route, 'activity_id': None}):
            record['journal_routes'] = [route, bad]
            record['source_payload']['original_source_ref'] = 'la:50:10'
            self.assertEqual(self.scope['recorded_course_items'](courses, definitions, [record])[0], [])

    def test_journal_payload_routes_only_to_owned_material_and_preserves_hours(self):
        courses = [{'source_course_ref': '50', 'source_course_title': 'Course A'},
                   {'source_course_ref': '60', 'source_course_title': 'Course B'}]
        definitions = [{'source_course_ref': c, 'source_activity_id': 'material:10',
            'source_course_title': c, 'source_activity_title': 'Reading'} for c in ('50', '60')]
        records = [{'id': 1, 'source_system': 'journal', 'accepted': True,
            'actual_seconds': 120, 'source_payload': {'original_source_ref': 'la:50:10'}}]
        items, _, _ = self.scope['recorded_course_items'](courses, definitions, records)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['group_id'], 50)
        self.assertEqual(items[0]['actual'], 120 / 3600)
        for ref in (None, 42, '', 'la:99:10', 'la:50:999', 'quiz:50:10', 'att:50:10'):
            records[0]['source_payload']['original_source_ref'] = ref
            self.assertEqual(self.scope['recorded_course_items'](courses, definitions, records)[0], [])

    def test_direct_route_precedes_conflicting_journal_payload(self):
        courses = [{'source_course_ref': '50', 'source_course_title': 'Course A'}]
        definitions = [{'source_course_ref': '50', 'source_activity_id': 'material:10',
            'source_course_title': 'Course A', 'source_activity_title': 'Reading'}]
        record = {'id': 1, 'accepted': True, 'actual_seconds': 120,
            'source_payload': {'original_source_ref': 'la:50:10'},
            'sources': [{'source_system': 'old_lms', 'source_course_ref': '99', 'source_activity_id': 'material:10'}]}
        self.assertEqual(self.scope['recorded_course_items'](courses, definitions, [record])[0], [])
        record['sources'][0].update(source_course_ref='50', source_activity_id='quiz:10')
        self.assertEqual(self.scope['recorded_course_items'](courses, definitions, [record])[0], [])

    def test_monthly_scope_checks_owner_before_reading_canonical_identity(self):
        canonical = SimpleNamespace(require_profile=Mock(return_value=self.owner))
        scope = dict(canonical=canonical, old=SimpleNamespace(ServiceError=ServiceError))
        functions('monthly_logs.py', scope, {'scope'})
        request = SimpleNamespace(login_account=SimpleNamespace(role='learner', is_active=True,
            subject_type='learner', subject_id=99))
        with self.assertRaises(ServiceError) as error:
            scope['scope'](request, 271)
        self.assertEqual(error.exception.status, 404)
        canonical.require_profile.assert_not_called()

    def test_monthly_scope_allows_owner_and_rejects_unassigned_coach(self):
        owner = {**self.owner, 'programme': 'Synthetic programme', 'coach_email': 'coach@example.test'}
        old = SimpleNamespace(ServiceError=ServiceError, normalize=lambda v: str(v or '').strip().lower(),
                              coach_actor=lambda _: {'role': 'coach', 'email': 'other@example.test'})
        scope = dict(canonical=SimpleNamespace(require_profile=lambda _: owner), old=old)
        functions('monthly_logs.py', scope, {'scope'})
        request = SimpleNamespace(GET={}, method='GET', login_account=SimpleNamespace(
            role='learner', is_active=True, subject_type='learner', subject_id=271, email='learner@example.test'))
        with patch.dict(sys.modules, {'coach_api.auth': SimpleNamespace(_requested_view_as_email=lambda _: None)}):
            learner, role = scope['scope'](request, 271)
        self.assertEqual(learner['id'], 271)
        self.assertEqual(learner['_profile']['id'], 510)
        self.assertEqual(role, 'learner')
        request.login_account.role = 'staff'
        with self.assertRaises(ServiceError) as error:
            scope['scope'](request, 271)
        self.assertEqual(error.exception.status, 404)

    def test_identity_mismatch_fails_closed(self):
        self.query.return_value = [{**self.owner, 'account_email': 'different@example.test'}]
        with self.assertRaises(ServiceError):
            self.scope['profile'](271)
        self.assertEqual(self.query.call_args.args[1], [271])

    def test_final_rows_only_no_source_duplicates_and_uk_time(self):
        record = {'id': 1, 'component_title': 'Reading', 'kind': 'reading', 'accepted': True,
                  'actual_seconds': 1800, 'reporting_month': '2026-09',
                  'reporting_started_at': '2026-08-31T23:30:00+00:00', 'source_payload': {}}
        self.query.side_effect = [[self.owner], [{'payload': json.dumps(record), 'ksbs': '["K1"]'}],
                                 [{'id': 9, 'progress_id': 1, 'display_name': 'Evidence.pdf', 'content_type': 'application/pdf'},
                                  {'id': 10, 'progress_id': 2, 'display_name': 'Other.pdf', 'content_type': 'application/pdf'}]]
        rows = self.scope['activity_rows'](271)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['actual_hours'], .5)
        self.assertEqual(rows[0]['activity_date'], '2026-09-01')
        self.assertEqual(rows[0]['ksb_codes'], ['K1'])
        self.assertEqual(len(rows[0]['documents']), 1)
        sql, params = self.query.call_args_list[1].args
        self.assertIn('progress.deleted_at IS NULL', sql)
        self.assertNotIn('row_number()', sql)
        self.assertNotIn('canonical_rank=1', sql)
        self.assertIn('progress_ksbs AS', sql)
        self.assertIn('reporting_segments AS', sql)
        self.assertIn('activity_sources AS', sql)
        self.assertIn('journal_routes AS', sql)
        self.assertNotIn('coalesce((SELECT', sql)
        self.assertIn('progress.learner_id=ANY(%s)', sql)
        self.assertEqual(params, [[510]])
        self.assertIn('s.canonical_progress_id=p.id', sql)

    def test_otjh_activity_log_uses_accepted_progress_seconds_and_keeps_ksbs(self):
        records = [{
            'id': 7, 'kind': 'component', 'component_ref': 'COMP-7',
            'component_title': 'Reading', 'component_type': 'reading',
            'accepted': True, 'actual_seconds': 10800, 'expected_otjh': 2,
            'reporting_started_at': '2026-09-02T09:00:00Z',
            'ksbs': ['K1'], 'segments': [
                {'id': 70, 'actual_seconds': 1800, 'reporting_started_at': '2026-08-01T09:00:00Z'},
                {'id': 71, 'actual_seconds': 3600, 'reporting_started_at': '2026-09-01T09:00:00Z'},
            ],
        }, {'id': 8, 'accepted': False, 'actual_seconds': 7200, 'ksbs': []}]
        rows = self.scope['otjh_activities'](records)
        self.assertEqual([row['actualSeconds'] for row in rows], [10800])
        self.assertEqual(rows[0]['id'], '7:0')
        self.assertEqual(rows[0]['expectedOtjh'], 2)
        self.assertEqual(rows[0]['submittedAt'], '2026-09-02T10:00:00+01:00')
        self.assertEqual(rows[0]['ksbs'], ['K1'])

    def test_missing_timestamp_is_not_invented_and_rejection_is_preserved(self):
        self.query.side_effect = [[self.owner], [{'payload': {'id': 2, 'kind': 'assignment',
            'reporting_month': '2026-08', 'actual_seconds': None, 'accepted': False}, 'ksbs': []}], []]
        row = self.scope['activity_rows'](271)[0]
        self.assertEqual(row['activity_date'], '')
        self.assertEqual(row['reporting_month'], '2026-08')
        self.assertFalse(row['actual_hours_recorded'])
        self.assertFalse(row['accepted'])

    def test_monthly_projection_includes_history_without_legacy_union(self):
        canonical = SimpleNamespace(enabled=lambda _: True,
            activity_rows=lambda _: [{'reporting_month': '2025-07', 'source_ref': 'a'}, {'reporting_month': '2026-09', 'source_ref': 'b'}, {'reporting_month': '2026-12', 'source_ref': 'c'}],
            targets=lambda _: {'2026-08': 2})
        scope = dict(canonical=canonical, defaultdict=defaultdict,
                     attendance_rows=lambda _: [{'reporting_month': '2026-09', 'source_ref': 'd'}, {'reporting_month': '2026-12', 'source_ref': 'e'}],
                     timezone=SimpleNamespace(localdate=lambda: date(2026, 9, 24)))
        functions('monthly_logs.py', scope, {'current_months', 'additional_attendance'})
        grouped = scope['current_months']({'id': 271}, include_open=True)
        self.assertEqual(set(grouped), {'2025-07', '2026-08', '2026-09'})
        self.assertEqual(len(grouped['2025-07']), 1)
        self.assertEqual(len(grouped['2026-09']), 2)

    def test_subject_progress_uses_exact_lineage_and_never_matches_titles(self):
        activity = {'source_activity_id': 10, 'group_id': 50, 'activity': 'Same title', 'completed': False}
        records = [{'id': 1, 'source_system': 'journal', 'source_payload': {'original_source_ref': 'la:50:10'},
                    'accepted': True, 'actual_seconds': 1800, 'reporting_month': '2026-09', 'ksbs': ['K1'],
                    'activity_status': 'completed'},
                   {'id': 2, 'source_system': 'journal', 'source_payload': {'original_source_ref': 'la:51:10'},
                    'accepted': True, 'actual_seconds': 3600, 'reporting_month': '2026-09', 'ksbs': ['K2']}]
        summarize = lambda items: {'activities': items}
        result = self.scope['overlay_subjects']({'activities': [activity]}, records, summarize)
        self.assertEqual(result['activities'][0]['actual'], .5)
        self.assertTrue(result['activities'][0]['completed'])
        self.assertEqual(result['recorded_otjh_total'], 1.5)
        self.assertFalse(activity['completed'])

    def test_ambiguous_old_course_link_is_not_guessed(self):
        activities = [{'source_activity_id': 10, 'group_id': group} for group in (50, 51)]
        records = [{'id': 1, 'source_system': 'old_lms', 'source_payload': {'component_id': 10},
                    'accepted': True, 'actual_seconds': 1800, 'ksbs': []}]
        result = self.scope['overlay_subjects']({'activities': activities}, records, lambda items: {'activities': items})
        self.assertTrue(all(not item['has_result'] for item in result['activities']))

    def test_document_access_is_scoped_and_excludes_deleted_records(self):
        query = Mock(return_value=[])
        scope = dict(scope=Mock(), canonical=SimpleNamespace(profile=lambda _: self.owner),
                     old_repo=SimpleNamespace(query=query), old=SimpleNamespace(ServiceError=ServiceError))
        functions('monthly_logs.py', scope, {'canonical_document', 'canonical_document_response'})
        with self.assertRaises(ServiceError):
            scope['canonical_document'](object(), 271, 999)
        sql, params = query.call_args.args
        self.assertIn('p.learner_id=d.learner_id', sql)
        self.assertIn('d.deleted_at IS NULL', sql)
        self.assertEqual(params, [999, 510])

    def test_signing_pilot_writes_only_new_signature_table(self):
        report = {'snapshot_digest': 'digest', 'student_signature': None, 'coach_signature': None, 'rows': []}
        saved = []

        def query_rows(sql, params):
            if "current_setting('transaction_isolation')" in sql:
                return [{'isolation': 'read committed'}]
            if 'INSERT INTO' in sql:
                saved.append({'id': 1, 'signature_url': params[4], 'snapshot_digest': params[7]})
                return [{'id': 1}]
            if 'SELECT id,signature_url,snapshot_digest,capture_method' in sql:
                return saved
            return []

        query = Mock(side_effect=query_rows)
        from learner_api.monthly_programme_scope import signature_scope_sql, signature_programme_key
        scope = dict(signature_scope_sql=signature_scope_sql, signature_programme_key=signature_programme_key, canonical=SimpleNamespace(enabled=lambda _: True, profile=lambda _: self.owner,
                                               require_profile=lambda _: self.owner),
            scope=lambda *_: ({'id': 271, 'aptem_id': 3582}, 'learner'),
            connections={'enrolment': SimpleNamespace(vendor='postgresql')},
            storage=SimpleNamespace(sanitize=Mock(return_value=b'png')), valid_month=lambda _: None,
            require_closed_month=lambda _: None, transaction=SimpleNamespace(atomic=lambda **_: nullcontext()),
            old_repo=SimpleNamespace(query=query), old=SimpleNamespace(ServiceError=ServiceError),
            detail_data=lambda *a, **kw: report, lock_state=lambda *_: {'locked': False},
            lock_if_fully_signed=Mock(), JsonResponse=lambda value: value, json=json, base64=base64)
        functions('monthly_logs.py', scope, {'_canonical_signature_scope', '_confirmed_monthly_signature',
                                            '_same_monthly_signature', '_signature_conflict', 'sign'})
        request = SimpleNamespace(POST={'snapshot_digest': 'digest', 'confirmed': 'true', 'capture_method': 'draw'},
            FILES={'signature': object()}, GET={}, login_account=SimpleNamespace(display_name='Synthetic learner', email='', id=1))
        # Only the persisted actual-hours dependency is doubled. Execute the real
        # lock protocol, signature read, identity, capture and retry logic.
        with patch('learner_api.monthly_actual_cache.require_actuals_for_signing') as actuals:
            scope['sign'](request, 271, '2026-08')
            sql, params = query.call_args.args
            self.assertIn('"Learner".learner_monthly_signatures', sql)
            self.assertEqual(params[:3], [510, '2026-08', 'learner'])
            self.assertNotIn('monthly_audit_signoffs', sql)
            self.assertEqual(params[4], 'data:image/png;base64,cG5n')
            self.assertEqual(json.loads(params[5])['url'], params[4])
            self.assertEqual(params[7], 'digest')
            self.assertTrue(any('pg_advisory_xact_lock' in call.args[0] for call in query.call_args_list))
            actuals.assert_called_once_with(510, '2026-08')

            query.reset_mock()
            report['student_signature'] = {'signed_at': 'saved'}
            scope['sign'](request, 271, '2026-08')
            # Isolation check, month lock, owner lock and confirmed-signature
            # lookup are required on retry; none may overwrite the saved row.
            self.assertEqual(query.call_count, 4)
            self.assertTrue(all(call.args[0].lstrip().startswith('SELECT') for call in query.call_args_list))
            self.assertEqual(len(saved), 1)
            actuals.assert_called_once_with(510, '2026-08')

            query.reset_mock()
            scope['storage'].sanitize.return_value = b'different'
            with self.assertRaises(ServiceError) as conflict:
                scope['sign'](request, 271, '2026-08')
            self.assertEqual(conflict.exception.code, 'signature_conflict')
            self.assertEqual(conflict.exception.status, 409)
            self.assertTrue(all(call.args[0].lstrip().startswith('SELECT') for call in query.call_args_list))
            self.assertEqual(saved, [{'id': 1, 'signature_url': 'data:image/png;base64,cG5n', 'snapshot_digest': 'digest'}])


if __name__ == '__main__':
    unittest.main()
