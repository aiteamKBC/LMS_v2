"""Real old/new handlers and use cases; explicit synthetic transport doubles."""
from contextlib import ExitStack
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import patch

import psycopg
from django.db import DatabaseError
from django.test import RequestFactory, SimpleTestCase

from curriculum_api.attendance.api import history as api
from curriculum_api.attendance.application import history_queries as queries
from curriculum_api.attendance.infrastructure import kbc_reads as reads
from curriculum_api.attendance.tests.kbc_read_oracle import original_namespace
from login.api_gate import ApiSessionGateMiddleware


def record(key, day, source='kbc', learner='301', **extra):
    return dict(recordKey=key, learnerId=learner, sessionDate=day, attendance='present',
                moduleName='Synthetic', lectureName='Lecture 2', sessionNumber=2, source=source, **extra)


ROUTES = {
    'history': ('bulk_attendance_kbc_history', 'history_records', {'learner_id': '301'}, 'kbc-history'),
    'recent': ('bulk_attendance_kbc_recent', 'recent_records', {}, 'kbc-recent'),
    'month': ('bulk_attendance_kbc_month_records', 'month_records', {'month': '2026-10'}, 'kbc-month-records'),
    'day': ('bulk_attendance_day_learners', 'day_members', {'date': '2026-10-08'}, 'day-learners'),
}


class KbcReadParityTests(SimpleTestCase):
    def compare(self, kind, params=None, *, failure=None, error=DatabaseError, configured=True,
                method='get', warning=None, gate_role=False):
        symbol, use_case, default, route = ROUTES[kind]
        params = default if params is None else params
        responses, traces = [], []
        kbc = [record('K1', '2026-10-01'), record('K2', '2026-10-08'), record('K3', '2026-10-08'),
               record('K4', '2026-10-09'), record('K5', '2026-10-10'), record('K6', '2026-10-11')]
        live = {'301': [record('live:1', '2026-10-08', 'live'),
                        record('live:2', '2026-10-09', 'live', countsAsSession=False),
                        record('live:3', '2026-11-01', 'live')],
                '302': [record('live:4', '2026-10-05', 'live', learner='302')]}
        for old in (True, False):
            trace = []

            def port(name, result):
                def call(*args, **kwargs):
                    trace.append((name, deepcopy(args), deepcopy(kwargs)))
                    if name == failure:
                        raise error('synthetic private diagnostic')
                    return deepcopy(result(*args, **kwargs) if callable(result) else result)
                return call

            bindings = {
                'kbc_dsn': port('kbc_dsn', 'synthetic' if configured else ''),
                'read_kbc_attendance_history': port('history', kbc),
                'read_kbc_recent_attendance': port('recent', {'301': kbc}),
                'read_kbc_month_attendance': port('month', kbc),
                'read_kbc_day_learner_ids': port('day', {'301', '302'}),
                '_live_day_learner_ids': port('live_day', {'302', '303'}),
                '_live_register': port('live', (live, warning)),
                '_recorded_outcomes': port('recorded', lambda rows: [dict(row, syntheticEvidence=True) for row in rows]),
            }
            with ExitStack() as stack:
                for name, fn in bindings.items():
                    stack.enter_context(patch.object(reads, name, side_effect=fn))
                called = stack.enter_context(patch.object(queries, use_case, wraps=getattr(queries, use_case)))
                original = original_namespace()
                original.update(bindings)
                handler = original[symbol] if old else getattr(api, symbol)
                request = getattr(RequestFactory(), method)(
                    '/curriculum_api/curriculum/bulk-attendance/' + route + '/', params)
                if gate_role is not False:
                    import os
                    stack.enter_context(patch.dict(os.environ, {'API_REQUIRE_AUTH': '1'}))
                    gate = ApiSessionGateMiddleware(handler)
                    stack.enter_context(patch.object(gate, '_account', return_value=(
                        SimpleNamespace(role=gate_role) if gate_role else None)))
                    handler = gate
                try:
                    response = handler(request)
                    outcome = (response.status_code, response.content, dict(response.headers))
                except (DatabaseError, psycopg.Error, ValueError) as exc:
                    outcome = (type(exc), exc.args)
                responses.append(outcome)
                traces.append(trace)
                if not old:
                    if not trace or (kind == 'recent' and params.get('learner_ids') == ''):
                        # The existing empty-page shortcut only enriches an empty
                        # payload; it must never invoke the source-read use case.
                        called.assert_not_called()
                    else:
                        called.assert_called_once()
        self.assertEqual(responses[0], responses[1])
        self.assertEqual(traces[0], traces[1])
        return responses[1], traces[1]

    def test_history_order_email_normalization_merge_and_warning_match(self):
        outcome, trace = self.compare('history', {'learner_id': ' 301 ', 'learner_email': ' OLD@EXAMPLE.INVALID '}, warning='partial live read')
        self.assertEqual(outcome[0], 200)
        self.assertEqual(trace[1][1], ('synthetic', '301', 'old@example.invalid'))
        self.assertEqual(outcome[2]['Cache-Control'], 'private, no-store')

    def test_day_membership_is_sorted_union_without_recent_limit(self):
        outcome, _ = self.compare('day')
        self.assertEqual(json.loads(outcome[1])['learnerIds'], ['301', '302', '303'])

    def test_recent_page_empty_absent_and_live_only_keep_distinct_read_calls(self):
        for params in ({}, {'learner_ids': ' 302,301,301 '}, {'learner_ids': ''}, {'source': 'live'}):
            with self.subTest(params=params):
                outcome, trace = self.compare('recent', params)
                self.assertEqual(outcome[0], 200)
                if params.get('source') == 'live':
                    self.assertNotIn('kbc_dsn', [row[0] for row in trace])
                if params.get('learner_ids') == '':
                    self.assertEqual([r[0] for r in trace], ['recorded'])

    def test_month_scopes_and_duplicate_input_keep_original_order_and_boundaries(self):
        for params in ({'month': '2026-10'}, {'month': '2026-10', 'learner_ids': '301,301'},
                       {'month': '2026-12', 'learner_ids': '302'}):
            self.assertEqual(self.compare('month', params)[0][0], 200)

    def test_not_configured_and_live_only_history_preserve_source_requirement(self):
        for kind in ROUTES:
            self.assertEqual(self.compare(kind, configured=False)[0][0], 503)
        outcome, trace = self.compare('history', {'learner_id': '301', 'source': 'live'}, configured=False)
        self.assertEqual(outcome[0], 200)
        self.assertNotIn('kbc_dsn', [row[0] for row in trace])

    def test_error_mapping_and_uncaught_live_failures_match_each_existing_boundary(self):
        for kind in ROUTES:
            for failure in ('kbc_dsn', kind, 'live_day' if kind == 'day' else 'live', 'recorded'):
                for error in (DatabaseError, psycopg.OperationalError, ValueError):
                    with self.subTest(kind=kind, failure=failure, error=error):
                        self.compare(kind, failure=failure, error=error)

    def test_validation_and_non_get_methods_do_not_read(self):
        bad = [('history', {}), ('history', {'learner_id': '301', 'learner_email': 'bad'}),
               ('day', {'date': '2020-02-30'}), ('day', {'date': '20200102'}),
               ('month', {'month': '2026-13'}), ('month', {'month': '2026-10', 'learner_ids': 'x'}),
               ('recent', {'learner_ids': ','.join(str(i) for i in range(1001))})]
        for kind, params in bad:
            outcome, trace = self.compare(kind, params)
            self.assertEqual((outcome[0], trace), (400, []))
        for kind in ROUTES:
            for method in ('post', 'put', 'delete', 'head'):
                outcome, trace = self.compare(kind, method=method)
                self.assertEqual((outcome[0], trace), (405, []))

    def test_existing_api_role_gate_preserves_allowed_and_rejected_roles(self):
        for kind in ROUTES:
            for role, status in ((None, 401), ('learner', 403), ('employer', 403), ('staff', 200), ('admin', 200)):
                with self.subTest(kind=kind, role=role):
                    outcome, trace = self.compare(kind, gate_role=role)
                    self.assertEqual(outcome[0], status)
                    if status != 200:
                        self.assertEqual(trace, [])
