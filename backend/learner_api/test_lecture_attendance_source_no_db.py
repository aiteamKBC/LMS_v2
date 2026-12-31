"""Summary source routing with mocked external attendance and no writes."""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from . import lecture_attendance_source as source


class LectureAttendanceSourceTests(SimpleTestCase):
    def test_current_history_wins_over_stale_import_and_keeps_native_evidence(self):
        learner = SimpleNamespace(id=11)
        history = [{'session_id': 'corrected', 'source': 'kbc-attendance', 'attendance_status': 'present'},
                   {'session_id': 'new', 'source': 'kbc-attendance', 'attendance_status': 'absent'}]
        stale = [{'session_id': 'corrected', 'source': 'kbc-attendance', 'attendance_status': 'absent'},
                 {'session_id': 'removed', 'source': 'kbc-attendance', 'attendance_status': 'present'}]
        native = [{'session_id': 'native', 'source': 'live-register'}]
        with patch.object(source, 'historical_rows', return_value=stale) as snapshot, \
             patch.object(source, 'kbc_attendance_rows', return_value=history) as historical, \
             patch.object(source, 'combined_attendance_rows', return_value=native) as live, \
             patch.object(source, 'project_register', side_effect=lambda learner, *, records: records) as project:
            self.assertEqual(source.lecture_register(learner), history + native)
        snapshot.assert_not_called()
        historical.assert_called_once_with(learner)
        live.assert_called_once_with(learner, teams_only=True)
        project.assert_called_once_with(learner, records=history + native)

    def test_live_history_failure_is_not_hidden_by_a_stale_snapshot(self):
        with patch.object(source, 'kbc_attendance_rows', side_effect=RuntimeError('Unavailable')), \
             patch.object(source, 'historical_rows', return_value=[]) as snapshot, \
             patch.object(source, 'combined_attendance_rows', return_value=[]), \
             patch.object(source, 'project_register') as project:
            with self.assertRaisesRegex(RuntimeError, 'Unavailable'):
                source.lecture_register(SimpleNamespace(id=11))
        snapshot.assert_not_called()
        project.assert_not_called()

    def test_no_aptem_identity_never_falls_back_to_email_or_external_database(self):
        for aptem in (None, '', 'unknown', 0, -1):
            with self.subTest(aptem=aptem):
                self.assertEqual(source.historical_rows(SimpleNamespace(
                    id=11, aptem_id=aptem, email='shared@example.test')), [])
