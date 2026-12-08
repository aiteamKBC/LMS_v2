"""Round 6 N4: learning progress must not depend on the external KBC register."""
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import psycopg
from django.test import SimpleTestCase

from . import attendance_lectures as lectures
from .live_session_progress import project_live_credits


class KbcProgressDependencyTests(SimpleTestCase):
    def _credit_register(self, kbc_result):
        source = SimpleNamespace(id=201, pk=201, email='', aptem_id='APT-201')
        start = datetime(2026, 1, 12, 9, tzinfo=timezone.utc)
        end = datetime(2026, 1, 12, 11, tzinfo=timezone.utc)
        scheduled = [{
            'session_id': 'occurrence-1',
            'occurrence_id': 'occurrence-1',
            'attendance_source_occurrence_id': 'occurrence-1',
            'live_session_id': 'session-1',
            'module_catalogue_id': 'module-1',
            'session_date': start.date(),
            'scheduled_start': start,
            'scheduled_end': end,
            'attendance_status': 'pending',
            'attendance_report_id': 'report-1',
            'source': 'microsoft-teams',
            'updated_at': None,
        }]
        saved_register = [{
            'learner_id': 201,
            'session_id': 'occurrence-1',
            'occurrence_id': 'occurrence-1',
            'module_catalogue_id': 'module-1',
            'attendance_status': 'present',
            'attended_seconds': 600,
            'attendance_report_id': 'report-1',
            'attendance_basis': 'teams',
            'source': 'live-register',
            'updated_at': None,
        }]
        preloaded = {
            'targets': {},
            'parallel_alternatives': [],
            'parallel_evidence': [],
            'parallel_assigned': [],
            'completed': set(),
            'confirmations': [],
        }
        with patch('learner_api.attendance.kbc_attendance_rows', side_effect=kbc_result) as kbc, \
             patch('learner_api.attendance._live_register_rows', return_value=saved_register), \
             patch('learner_api.shared_teams_attendance.apply_shared_attendance', side_effect=lambda rows, source: rows), \
             patch('learner_api.parallel_attendance.apply_parallel_attendance', side_effect=lambda rows, source, **kwargs: rows), \
             patch('learner_api.attendance_confirmation.apply_confirmations', side_effect=lambda rows, confirmations: rows), \
             patch('learner_api.recorded_attendance.apply_recorded_attendance', side_effect=lambda rows, source, **kwargs: rows):
            rows = lectures.lecture_register(
                source,
                scheduled=scheduled,
                preloaded=preloaded,
                credit_projection=True,
                apply_adjustments=False,
            )
        kbc.assert_not_called()
        credits = project_live_credits([{
            'componentId': 'component-1',
            'moduleId': 'module-1',
            'title': 'Canonical live session',
            'type': 'live_session',
            'teamsOccurrenceId': 'occurrence-1',
        }], rows, now=datetime(2026, 1, 13, tzinfo=timezone.utc))
        return rows, credits

    def test_available_kbc_rows_do_not_change_canonical_credit_projection(self):
        historical = [{
            'learner_id': 201,
            'session_id': 'legacy-1',
            'session_date': date(2026, 1, 12),
            'attendance_status': 'present',
            'source': 'kbc-attendance',
        }]
        rows, credits = self._credit_register(historical)
        self.assertEqual([row['attendance_status'] for row in rows], ['present'])
        self.assertEqual([credit['componentId'] for credit in credits], ['component-1'])

    def test_unavailable_kbc_database_does_not_fail_canonical_credit_projection(self):
        rows, credits = self._credit_register(
            psycopg.OperationalError('external database unavailable'))
        self.assertEqual([row['attendance_status'] for row in rows], ['present'])
        self.assertEqual([credit['componentId'] for credit in credits], ['component-1'])

    def test_kbc_connection_timeout_does_not_fail_canonical_credit_projection(self):
        rows, credits = self._credit_register(
            TimeoutError('external database connection timed out'))
        self.assertEqual([row['attendance_status'] for row in rows], ['present'])
        self.assertEqual([credit['componentId'] for credit in credits], ['component-1'])
