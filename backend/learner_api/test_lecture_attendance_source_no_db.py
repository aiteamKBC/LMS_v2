"""Summary source routing without external attendance or write-side effects."""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from . import lecture_attendance_source as source


class LectureAttendanceSourceTests(SimpleTestCase):
    def test_canonical_history_and_native_evidence_use_existing_projector(self):
        learner = SimpleNamespace(id=11)
        history = [{'session_id': 'old', 'source': 'kbc-attendance'}]
        native = [{'session_id': 'native', 'source': 'live-register'}]
        with patch.object(source, 'historical_rows', return_value=history) as historical, \
             patch.object(source, 'combined_attendance_rows', return_value=native) as live, \
             patch.object(source, 'project_register', return_value=['projected']) as project:
            self.assertEqual(source.lecture_register(learner), ['projected'])
        historical.assert_called_once_with(learner)
        live.assert_called_once_with(learner, teams_only=True)
        project.assert_called_once_with(learner, records=history + native)

    def test_no_aptem_identity_never_falls_back_to_email_or_external_database(self):
        for aptem in (None, '', 'unknown', 0, -1):
            with self.subTest(aptem=aptem):
                self.assertEqual(source.historical_rows(SimpleNamespace(
                    id=11, aptem_id=aptem, email='shared@example.test')), [])
