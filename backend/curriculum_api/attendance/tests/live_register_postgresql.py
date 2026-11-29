"""Read parity on disposable Phase 1F PostgreSQL only; never app test discovery.

Real ORM queries and response serialization are exercised. Registration bridging,
parallel recovery and recorded enrichment have their own tests and are injected
here so this fixture does not initialize their writers or provider dependencies.
"""
from contextlib import ExitStack
from datetime import datetime, timezone as utc_timezone
import json
import os
from pathlib import Path
import socket
import unittest
from unittest.mock import patch

from django.db import connection, transaction
from django.test import RequestFactory
from django.utils import timezone

from curriculum_api.attendance.api import live_register as api
from curriculum_api.attendance.application import live_register_queries as queries
from curriculum_api.attendance.infrastructure import live_register_reads as reads
from curriculum_api.attendance.infrastructure.shared_register import SHARED_SERIES_SQL
from curriculum_api.attendance.tests.read_boundary_oracle import original_handlers


class LiveRegisterPostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        assert [name for _, name in socket.if_nameindex()] == ['lo']
        assert len(Path('/proc/net/route').read_text().splitlines()) == 1
        assert not any(k in os.environ for k in ('DATABASE_URL', 'NEW_ENDPOINT_URL', 'DJANGO_SETTINGS_MODULE'))
        assert connection.vendor == 'postgresql'
        assert connection.settings_dict['HOST'] == '127.0.0.1'
        assert connection.settings_dict['NAME'] == 'phase1f'
        # This harness has already attested isolation before Django/schema startup.
        with connection.schema_editor() as editor:
            for model in (reads.LiveSession, reads.LiveSessionOccurrence, reads.LiveSessionLearnerAttendance):
                editor.create_model(model)
        # Shared-register SQL reads this physical column, which is not exposed
        # by ModuleAuthoringModule. Supply it only in this disposable fixture.
        with connection.cursor() as cursor:
            cursor.execute('ALTER TABLE curriculum.modules ADD COLUMN teams_shared_source_module_id text')

    def setUp(self):
        self.scope = transaction.atomic(using='default')
        self.scope.__enter__()
        self.addCleanup(self.rollback)
        self.now = datetime(2026, 10, 25, 0, 30, tzinfo=utc_timezone.utc)
        reads.ModuleAuthoringModule.objects.using('default').create(
            module_catalogue_id='READ-M', title='Synthetic module', group_id='READ-G', status='active')
        reads.LiveSession.objects.using('default').create(
            id='READ-S', module_catalogue_id='READ-M', module_title='Synthetic module',
            organizer_email='synthetic@example.invalid', repeat_pattern='weekly', status='active')
        for number in (2, 1):
            reads.LiveSessionOccurrence.objects.using('default').create(
                id=f'READ-O{number}', live_session_id='READ-S', session_number=number,
                scheduled_start=self.now, scheduled_end=self.now)
            for profile in (11, 12):
                reads.LiveSessionLearnerAttendance.objects.using('default').create(
                    occurrence_id=f'READ-O{number}', live_session_id='READ-S',
                    module_catalogue_id='READ-M', learner_profile_id=profile,
                    attendance_status='present', calculated_at=self.now)

    def rollback(self):
        transaction.set_rollback(True, using='default')
        self.scope.__exit__(None, None, None)

    def compare(self, kind, parameters):
        responses, traces = [], []
        symbol = 'bulk_attendance_live_' + kind + '_records'
        for old in (True, False):
            trace = []

            def select_only(execute, sql, params, many, context):
                self.assertTrue(sql.lstrip().upper().startswith('SELECT'), sql)
                trace.append((sql, params))
                return execute(sql, params, many, context)

            with ExitStack() as stack, timezone.override('Europe/London'):
                stack.enter_context(patch.object(reads.router, 'db_for_read', return_value='default'))
                stack.enter_context(patch.object(reads, 'aptem_ids_by_profile', return_value={11: '301'}))
                stack.enter_context(patch.object(reads, 'saved_parallel_links', return_value=({}, {})))
                stack.enter_context(patch.object(reads, 'apply_recorded_outcomes', side_effect=lambda rows: rows))
                use_case = stack.enter_context(patch.object(queries, kind + '_records', wraps=getattr(queries, kind + '_records')))
                view = original_handlers(reads)[symbol] if old else getattr(api, symbol)
                with connection.execute_wrapper(select_only):
                    response = view(RequestFactory().get('/synthetic/', parameters))
                if not old:
                    use_case.assert_called_once()
                responses.append((response.status_code, response.content, dict(response.headers)))
                traces.append(trace)
        self.assertEqual(responses[0], responses[1])
        self.assertEqual(traces[0], traces[1])
        self.assertGreater(len(traces[0]), 0)
        return responses[1][0], json.loads(responses[1][1]), traces[1]

    def test_day_and_month_match_original_sql_parameters_and_response_bytes(self):
        for kind in ('day', 'month'):
            status, payload, trace = self.compare(kind, {
                'date': '2026-10-25', 'month': '2026-10', 'module_catalogue_id': 'READ-M'})
            self.assertEqual(status, 200)
            self.assertEqual(len(payload['records']), 2)
            self.assertEqual({r['learnerId'] for r in payload['records']}, {'301'})
            self.assertEqual(len(trace), 3)
            if kind == 'month':
                self.assertEqual([r['id'] for r in payload['occurrences']], ['READ-O1', 'READ-O2'])

    def test_group_one_off_and_module_recurring_selection_match(self):
        reads.LiveSession.objects.using('default').create(id='READ-ONE', module_catalogue_id='READ-M',
            organizer_email='synthetic@example.invalid', repeat_pattern='none')
        reads.LiveSessionOccurrence.objects.using('default').create(id='READ-ONE-O', live_session_id='READ-ONE',
            session_number=3, scheduled_start=self.now, scheduled_end=self.now)
        _, module, _ = self.compare('month', {'month': '2026-10', 'module_catalogue_id': 'READ-M'})
        _, group, trace = self.compare('month', {'month': '2026-10', 'group_id': 'READ-G'})
        self.assertEqual(len(module['occurrences']), 2)
        self.assertEqual(len(group['occurrences']), 3)
        self.assertEqual(len(trace), 4)

    def test_ambiguous_module_preserves_409_and_single_query(self):
        reads.LiveSession.objects.using('default').create(id='READ-SECOND', module_catalogue_id='READ-M',
            organizer_email='synthetic@example.invalid', repeat_pattern='weekly')
        status, _, trace = self.compare('month', {'month': '2026-10', 'module_catalogue_id': 'READ-M'})
        self.assertEqual((status, len(trace)), (409, 1))

    def test_month_boundaries_and_empty_results_match_in_postgresql(self):
        for ident, instant in [('READ-BEFORE', '2026-09-30T22:59:59+00:00'),
                               ('READ-FIRST', '2026-09-30T23:00:00+00:00'),
                               ('READ-AFTER', '2026-11-01T00:00:00+00:00')]:
            point = datetime.fromisoformat(instant)
            reads.LiveSessionOccurrence.objects.using('default').create(id=ident, live_session_id='READ-S',
                session_number=0, scheduled_start=point, scheduled_end=point)
        _, payload, _ = self.compare('month', {'month': '2026-10', 'module_catalogue_id': 'READ-M'})
        self.assertEqual([r['id'] for r in payload['occurrences']], ['READ-FIRST', 'READ-O1', 'READ-O2'])
        _, empty, trace = self.compare('day', {'date': '2026-10-27', 'module_catalogue_id': 'READ-M'})
        self.assertEqual(empty, {'records': []})
        self.assertEqual(len(trace), 2)

    def test_inactive_target_link_and_owner_keep_current_shared_history_exclusion(self):
        for ident, source in [('READ-MIDDLE', 'READ-OWNER'), ('READ-OWNER', '')]:
            reads.ModuleAuthoringModule.objects.using('default').create(
                module_catalogue_id=ident, title=ident, status='active')
        with connection.cursor() as cursor:
            cursor.executemany('UPDATE curriculum.modules SET teams_shared_source_module_id=%s '
                               'WHERE module_catalogue_id=%s',
                               [('READ-MIDDLE', 'READ-M'), ('READ-OWNER', 'READ-MIDDLE')])
        reads.LiveSession.objects.using('default').filter(id='READ-S').update(module_catalogue_id='READ-OWNER')

        def history():
            with connection.cursor() as cursor:
                cursor.execute(SHARED_SERIES_SQL)
                return {row[0] for row in cursor.fetchall() if row[1] == 'READ-S'}

        self.assertEqual(history(), {'READ-M', 'READ-MIDDLE'})
        for ident in ('READ-M', 'READ-MIDDLE', 'READ-OWNER'):
            with self.subTest(inactive=ident):
                row = reads.ModuleAuthoringModule.objects.using('default').filter(module_catalogue_id=ident)
                row.update(status='inactive')
                self.assertNotIn('READ-M', history())
                row.update(status='active')
                self.assertIn('READ-M', history())
