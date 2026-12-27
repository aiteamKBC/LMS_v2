"""Historical filter reads with mocked DB and authentication boundaries."""
import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.db import DatabaseError
from django.test import RequestFactory, SimpleTestCase

from curriculum_api import bulk_attendance_cohorts as views


class BulkAttendanceCohortTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.auth = self.enterContext(patch('login.permissions.authenticate_request',
                                           return_value=SimpleNamespace(role='staff')))
        connections = self.enterContext(patch.object(views, 'connections'))
        self.cursor = connections['enrolment'].cursor.return_value.__enter__.return_value
        self.cursor.fetchall.return_value = [
            ('C1', 'February 2026', 'P1', 'Example programme', date(2026, 2, 1), None, 'active', None, False),
            ('C2', 'February 2026', 'P2', 'Other programme', None, None, 'archived', None, False),
            ('C3', 'Test intake', 'P1', 'Example programme', None, None, 'archived', date(2026, 9, 1), True),
        ]

    def test_all_cohorts_are_read_without_restoring_or_filtering_names(self):
        response = views.bulk_attendance_cohorts(self.factory.get('/'))
        cohorts = json.loads(response.content)['cohorts']
        self.assertEqual([row['id'] for row in cohorts], ['C1', 'C2', 'C3'])
        self.assertEqual([row['historical'] for row in cohorts], [False, True, True])
        self.assertEqual(cohorts[0]['startDate'], '2026-02-01')
        self.assertEqual(cohorts[1]['programmeId'], 'P2')
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.cursor.execute.assert_called_once()
        self.assertTrue(self.cursor.execute.call_args.args[0].strip().startswith('SELECT'))

    def test_admin_can_read(self):
        self.auth.return_value.role = 'admin'
        self.assertEqual(views.bulk_attendance_cohorts(self.factory.get('/')).status_code, 200)

    def test_unauthenticated_and_learner_requests_cannot_read(self):
        for account, status in [(None, 401), (SimpleNamespace(role='learner'), 403)]:
            with self.subTest(status=status):
                self.auth.return_value = account
                self.assertEqual(views.bulk_attendance_cohorts(self.factory.get('/')).status_code, status)
        self.cursor.execute.assert_not_called()

    def test_post_cannot_restore_or_edit_a_cohort(self):
        self.assertEqual(views.bulk_attendance_cohorts(self.factory.post('/')).status_code, 405)
        self.cursor.execute.assert_not_called()

    def test_database_failure_is_visible_without_exposing_details(self):
        self.cursor.execute.side_effect = DatabaseError('private database details')
        response = views.bulk_attendance_cohorts(self.factory.get('/'))
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('private database details', response.content.decode())


class BulkLearnerCohortTests(SimpleTestCase):
    def test_cohort_labels_use_unambiguous_aptem_links(self):
        from curriculum_api.bulk_attendance_learners import enrolment_cohort_by_aptem

        self.assertEqual(enrolment_cohort_by_aptem([
            (101, ' October 2026 '), (101, 'october 2026'),
            (102, 'January 2026'), (102, 'March 2026'),
            (103, ''), (None, 'October 2026'),
        ]), {'101': 'October 2026'})

    def test_directory_returns_lms_cohort_even_without_a_curriculum_group(self):
        from curriculum_api import bulk_attendance_learners as directory

        with patch.object(directory, 'learner_directory_dsn', return_value='configured'), \
                patch.object(directory, 'read_learners', return_value=[{'id': '101', 'group': '', 'email': 'learner@example.invalid'}]), \
                patch.object(directory, '_enrolment_statuses', return_value={}), \
                patch.object(directory, '_enrolment_emails', return_value={}), \
                patch.object(directory, '_enrolment_attendance_modes', return_value={}), \
                patch.object(directory, '_enrolment_cohorts', return_value={'101': 'October 2026'}) as cohorts:
            response = directory.bulk_attendance_learners(RequestFactory().get('/'))
            payload = json.loads(response.content)
            self.assertEqual(payload['learners'][0]['cohort'], 'October 2026')
            self.assertEqual(payload['warnings'], [])
            cohorts.side_effect = DatabaseError('private connection details')
            failed = json.loads(directory.bulk_attendance_learners(RequestFactory().get('/')).content)
            self.assertEqual(failed['learners'][0]['cohort'], '')
            self.assertIn(directory.ENROLMENT_COHORT_WARNING, failed['warnings'])
