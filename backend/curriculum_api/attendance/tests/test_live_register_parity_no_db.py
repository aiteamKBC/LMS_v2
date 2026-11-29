"""Actual old/new HTTP, orchestration and ORM-call parity with synthetic rows."""
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime, timezone as utc_timezone
import json
from unittest.mock import patch

from django.db import DatabaseError
from django.test import RequestFactory, SimpleTestCase
from django.utils import timezone

from curriculum_api.attendance.api import live_register as api
from curriculum_api.attendance.application import live_register_queries as queries
from curriculum_api.attendance.infrastructure import live_register_reads as reads
from curriculum_api.attendance.tests.read_boundary_oracle import original_handlers


class Query:
    def __init__(self, name, rows, trace):
        self.name, self.rows, self.trace = name, rows, trace

    def using(self, alias):
        self.trace.append((self.name, 'using', alias))
        return self

    @staticmethod
    def matches(row, conditions):
        for key, expected in conditions.items():
            field, _, operation = key.partition('__')
            value = row[field]
            if operation == 'in' and value not in expected:
                return False
            if operation == 'gte' and value < expected:
                return False
            if operation == 'lt' and value >= expected:
                return False
            if not operation and value != expected:
                return False
        return True

    def filter(self, **conditions):
        self.trace.append((self.name, 'filter', deepcopy(conditions)))
        return Query(self.name, [r for r in self.rows if self.matches(r, conditions)], self.trace)

    def exclude(self, **conditions):
        self.trace.append((self.name, 'exclude', deepcopy(conditions)))
        return Query(self.name, [r for r in self.rows if not self.matches(r, conditions)], self.trace)

    def values(self, *fields):
        self.trace.append((self.name, 'values', fields))
        return [{k: r[k] for k in fields} for r in self.rows]

    def values_list(self, field, *, flat):
        assert flat
        self.trace.append((self.name, 'values_list', field, flat))
        return [r[field] for r in self.rows]


def fixture():
    start = datetime(2026, 10, 25, 0, 30, tzinfo=utc_timezone.utc)
    end = datetime(2026, 10, 25, 2, 30, tzinfo=utc_timezone.utc)
    return {
        'sessions': [dict(id='S', module_catalogue_id='M', module_title=None,
                          status='active', repeat_pattern='weekly')],
        'occurrences': [dict(id='O2', live_session_id='S', scheduled_start=end, scheduled_end=end,
                             session_number=2, status='scheduled'),
                        dict(id='O1', live_session_id='S', scheduled_start=start, scheduled_end=end,
                             session_number=1, status='scheduled')],
        'register': [dict(id=i, occurrence_id=o, module_catalogue_id=m,
                          learner_profile_id=p, attendance_status=status)
                     for i, o, m, p, status in [(1, 'O1', 'M', 11, 'absent'), (2, 'O2', 'M', 11, 'present'),
                                                (3, 'O1', 'M', 12, 'absent'), (4, 'O1', 'OTHER', 11, 'present')]],
        'modules': [dict(module_catalogue_id='M', group_id='G', status='active')],
    }


class LiveRegisterParityTests(SimpleTestCase):
    def compare(self, kind, query, *, data=None, method='get', failure=None):
        data = fixture() if data is None else data
        untouched = deepcopy(data)
        results, traces = [], []
        symbol = 'bulk_attendance_live_' + kind + '_records'
        for original in (True, False):
            trace = []
            with ExitStack() as stack, timezone.override('Europe/London'):
                for model, key in ((reads.LiveSession, 'sessions'), (reads.LiveSessionOccurrence, 'occurrences'),
                                   (reads.LiveSessionLearnerAttendance, 'register'), (reads.ModuleAuthoringModule, 'modules')):
                    stack.enter_context(patch.object(model, 'objects', Query(key, deepcopy(data[key]), trace)))
                stack.enter_context(patch.object(reads.router, 'db_for_read', return_value='default'))

                def identity(ids):
                    trace.append(('identity', deepcopy(ids)))
                    if failure == 'identity':
                        raise DatabaseError('synthetic private database diagnostic')
                    return {11: '301'}

                def parallel(rows, **kwargs):
                    trace.append(('parallel', deepcopy(rows), kwargs))
                    if failure == 'parallel':
                        raise DatabaseError('synthetic private database diagnostic')
                    return ({(11, 'O1', 'M'): {'effectiveAttendance': 'present', 'recoveryOccurrenceId': 'RECOVERY'}},
                            {(11, 'O2', 'M'): {'countsAsSession': False, 'makeupForDate': '2026-10-24'}})

                def recorded(rows):
                    trace.append(('recorded', deepcopy(rows)))
                    if failure == 'recorded':
                        raise DatabaseError('synthetic private database diagnostic')
                    return rows

                for name, fn in (('aptem_ids_by_profile', identity), ('saved_parallel_links', parallel),
                                 ('apply_recorded_outcomes', recorded)):
                    stack.enter_context(patch.object(reads, name, side_effect=fn))
                use_case = stack.enter_context(patch.object(queries, kind + '_records', wraps=getattr(queries, kind + '_records')))
                view = original_handlers(reads)[symbol] if original else getattr(api, symbol)
                response = view(getattr(RequestFactory(), method)('/synthetic/', query))
                results.append((response.status_code, response.content, dict(response.headers)))
                traces.append(trace)
                if not original and response.status_code not in (400, 405):
                    use_case.assert_called_once()
            self.assertEqual(data, untouched)
        self.assertEqual(results[0], results[1])  # Includes bytes, key ordering and status/header contract.
        self.assertEqual(traces[0], traces[1])    # Same ORM clauses, field order, scopes and enrichment calls.
        payload = json.loads(results[1][1]) if results[1][1] else None
        return results[1][0], payload, traces[1]

    def test_daily_and_monthly_payload_identity_enrichment_and_order(self):
        for kind, query in [('day', {'date': '2026-10-25', 'module_catalogue_id': 'M'}),
                            ('month', {'month': '2026-10', 'module_catalogue_id': 'M'})]:
            with self.subTest(kind=kind):
                code, payload, _ = self.compare(kind, query)
                self.assertEqual(code, 200)
                self.assertEqual([r['recordKey'] for r in payload['records']], ['live:1', 'live:2'])
                self.assertEqual([r['learnerId'] for r in payload['records']], ['301', '301'])
                self.assertEqual(payload['records'][0]['attendance'], 'absent')
                self.assertEqual(payload['records'][0]['effectiveAttendance'], 'present')
                self.assertFalse(payload['records'][1]['countsAsSession'])
                if kind == 'month':
                    self.assertEqual([r['id'] for r in payload['occurrences']], ['O1', 'O2'])
                    self.assertEqual(payload['occurrences'][0]['moduleTitle'], '')

    def test_module_recurring_preference_and_group_one_offs(self):
        data = fixture()
        data['sessions'].append(dict(data['sessions'][0], id='EXTRA', repeat_pattern='none'))
        data['occurrences'].append(dict(data['occurrences'][0], id='ONE-OFF', live_session_id='EXTRA'))
        _, module, _ = self.compare('month', {'month': '2026-10', 'module_catalogue_id': 'M'}, data=data)
        _, group, _ = self.compare('month', {'month': '2026-10', 'group_id': 'G'}, data=data)
        self.assertEqual(len(module['occurrences']), 2)
        self.assertEqual(len(group['occurrences']), 3)

    def test_multiple_eligible_module_series_keep_conflict_without_more_reads(self):
        for pattern in ('weekly', 'none'):
            data = fixture()
            data['sessions'][0]['repeat_pattern'] = pattern
            data['sessions'].append(dict(data['sessions'][0], id='SECOND'))
            code, _, trace = self.compare('month', {'month': '2026-10', 'module_catalogue_id': 'M'}, data=data)
            self.assertEqual(code, 409)
            self.assertFalse(any(row[0] in ('occurrences', 'register', 'identity') for row in trace))

    def test_group_modules_and_supplied_memberships_are_unioned_in_order(self):
        data = fixture()
        data['modules'] += [dict(module_catalogue_id='INACTIVE', group_id='G', status='inactive')]
        _, _, trace = self.compare('month', {'month': '2026-10', 'group_id': 'G',
                                           'module_catalogue_ids': 'EXPLICIT,M,EXPLICIT'}, data=data)
        self.assertIn(('sessions', 'filter', {'module_catalogue_id__in': ['EXPLICIT', 'M']}), trace)

    def test_empty_session_occurrence_and_register_states_preserve_read_shortcuts(self):
        for key in ('sessions', 'occurrences', 'register'):
            for kind in ('day', 'month'):
                with self.subTest(empty=key, kind=kind):
                    data = fixture(); data[key] = []
                    code, payload, _ = self.compare(kind, {kind == 'day' and 'date' or 'month':
                        '2026-10-25' if kind == 'day' else '2026-10', 'module_catalogue_id': 'M'}, data=data)
                    self.assertEqual(code, 200)
                    self.assertEqual(payload['records'], [])

    def test_daily_and_monthly_status_predicates_remain_distinct(self):
        for status in ('active', 'completed', 'cancelled', 'canceled', 'failed', 'superseded'):
            data = fixture(); data['sessions'][0]['status'] = status
            self.compare('day', {'date': '2026-10-25'}, data=data)
            self.compare('month', {'month': '2026-10', 'group_id': 'G'}, data=data)
        for status in ('scheduled', 'cancelled', 'canceled', 'deleted', 'failed'):
            data = fixture(); data['occurrences'][0]['status'] = status
            self.compare('day', {'date': '2026-10-25'}, data=data)
            self.compare('month', {'month': '2026-10', 'group_id': 'G'}, data=data)

    def test_invalid_dates_bounds_and_missing_scope_keep_400_without_reads(self):
        cases = [('day', {}), ('day', {'date': '2026-10-25', 'module_catalogue_id': 'x'*129}),
                 ('month', {'month': '2026-10'}), ('month', {'month': '2026-13', 'group_id': 'G'}),
                 ('month', {'month': '2026-10', 'module_catalogue_ids': ','.join(['M']*201)})]
        for kind, query in cases:
            code, _, trace = self.compare(kind, query)
            self.assertEqual((code, trace), (400, []))

    def test_non_get_methods_keep_405_and_never_read(self):
        for kind in ('day', 'month'):
            for method in ('post', 'put', 'delete', 'head'):
                code, _, trace = self.compare(kind, {}, method=method)
                self.assertEqual((code, trace), (405, []))

    def test_dependency_errors_keep_specific_503_payloads_and_hide_details(self):
        for kind in ('day', 'month'):
            for failure in ('identity', 'parallel', 'recorded'):
                code, payload, _ = self.compare(kind, {'date': '2026-10-25', 'month': '2026-10',
                                                      'module_catalogue_id': 'M'}, failure=failure)
                self.assertEqual(code, 503)
                self.assertNotIn('private', payload['error'])

    def test_timezone_month_end_and_dst_use_the_same_local_boundaries(self):
        data = fixture()
        for ident, instant in [('BEFORE', '2026-09-30T22:59:59+00:00'),
                               ('FIRST', '2026-09-30T23:00:00+00:00'),
                               ('AFTER', '2026-11-01T00:00:00+00:00')]:
            data['occurrences'].append(dict(data['occurrences'][0], id=ident,
                                            scheduled_start=datetime.fromisoformat(instant)))
        _, payload, _ = self.compare('month', {'month': '2026-10', 'module_catalogue_id': 'M'}, data=data)
        self.assertEqual([r['id'] for r in payload['occurrences']], ['FIRST', 'O1', 'O2'])
        self.assertEqual(payload['occurrences'][0]['date'], '2026-10-01')
