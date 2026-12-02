"""Employer MCM attendance parity without database or external-service access."""
import json
from contextlib import ExitStack
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from django.db import DatabaseError
from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase

from . import employer_portal


class EmployerMcmTimelineTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.account = SimpleNamespace(role='employer', subject_id=8)
        self.learner = SimpleNamespace(pk=11)
        self.profile = SimpleNamespace(id=22)
        self.event = {
            'id': 'native-mcm:9', 'eventKey': 'native-mcm:9', 'source': 'mcr',
            'title': 'Monthly coaching', 'sequence': 9, 'occurrenceNumber': 9,
            'status': 'scheduled', 'bookingStatus': 'scheduled',
            'date': '2026-11-27', 'targetDate': '2026-11-27',
            'scheduledDate': '2026-11-27', 'scheduledTime': '09:00',
            'meetingLink': 'https://example.test/private', 'notes': 'Private notes',
            'reviewResponses': {'answer': 'Private answer'},
        }
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict('os.environ', {'LEARNER_API_REQUIRE_AUTH': '1'}))
        self.stack.enter_context(patch('login.permissions.authenticate_request', side_effect=lambda _r: self.account))
        self.owned = self.stack.enter_context(patch.object(employer_portal, '_owned_learner', return_value=(self.learner, None)))
        self.stack.enter_context(patch('learner_api.calendar._calendar_profile', return_value=self.profile))
        self.events = self.stack.enter_context(patch('learner_api.calendar.coaching_events_for_learner', side_effect=lambda *_a, **_k: [self.event]))
        self.confirmations = self.stack.enter_context(patch('learner_api.attendance_confirmation.read_confirmations', return_value={}))

    def call(self, method='GET', kind='apprenticeship'):
        request = getattr(self.factory, method.lower())('/')
        return employer_portal.employer_portal_mcm_timeline(request, employer_id=8, kind=kind, learner_id=11)

    def test_confirmed_native_and_imported_meetings_match_student_for_both_kinds(self):
        for kind in ('apprenticeship', 'commercial'):
            for imported in (False, True):
                with self.subTest(kind=kind, imported=imported):
                    self.event.update(reviewSource='aptem' if imported else 'curriculum', reviewId='44')
                    meeting_id = 'imported-review:44' if imported else self.event['id']
                    self.confirmations.return_value = {f'meeting-attendance:11:{meeting_id}': {'seconds': 3600}}
                    before = deepcopy(self.event)
                    response = self.call(kind=kind)
                    self.assertEqual(response.status_code, 200)
                    row = json.loads(response.content)['events'][0]
                    self.assertEqual(row['reviewAttendance'], 'attended')
                    self.assertEqual(row['status'], 'scheduled')
                    self.assertEqual(row['scheduledDate'], '2026-11-27')
                    self.assertEqual(self.event, before)
                    self.confirmations.assert_called_with(11)
                    self.events.assert_called_with(self.learner, self.profile, only_sources={'mcr'}, dates_only=True, header_only=True)

    def test_no_confirmation_or_another_learner_or_meeting_does_not_imply_attendance(self):
        for saved in ({}, {'meeting-attendance:12:native-mcm:9': {'seconds': 3600}},
                      {'meeting-attendance:11:native-mcm:10': {'seconds': 3600}}):
            with self.subTest(saved=saved):
                self.confirmations.return_value = saved
                row = json.loads(self.call().content)['events'][0]
                self.assertIsNone(row['reviewAttendance'])

    def test_projection_exposes_only_dates_status_and_attendance_flag(self):
        response = self.call()
        row = json.loads(response.content)['events'][0]
        self.assertEqual(set(row), {'eventKey', 'sequence', 'occurrenceNumber', 'status', 'bookingStatus',
                                    'date', 'targetDate', 'scheduledDate', 'reviewAttendance'})
        self.assertEqual(response['Cache-Control'], 'private, no-store')

    def test_non_mcm_and_cancelled_rows_remain_hidden(self):
        for overrides in ({'source': 'progress-review'}, {'status': 'cancelled'},
                          {'bookingStatus': 'deleted'}, {'bookingStatus': 'superseded'}):
            with self.subTest(overrides=overrides):
                self.events.side_effect = None
                self.events.return_value = [{**self.event, **overrides}]
                self.assertEqual(json.loads(self.call().content)['events'], [])
        self.confirmations.assert_not_called()

    def test_unauthorized_accounts_and_unowned_learners_never_read_attendance(self):
        for account, expected in ((None, 401), (SimpleNamespace(role='learner', subject_id=11), 403),
                                  (SimpleNamespace(role='employer', subject_id=9), 404)):
            with self.subTest(account=account):
                self.account = account
                self.assertEqual(self.call().status_code, expected)
        self.owned.assert_not_called()
        self.account = SimpleNamespace(role='employer', subject_id=8)
        self.owned.return_value = (None, JsonResponse({'error': 'Not found.'}, status=404))
        self.assertEqual(self.call().status_code, 404)
        self.confirmations.assert_not_called()

    def test_attendance_read_failure_is_visible(self):
        self.confirmations.side_effect = DatabaseError('Synthetic read failure')
        with self.assertLogs(employer_portal.logger, level='ERROR'):
            response = self.call()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('events', json.loads(response.content))

    def test_writes_are_rejected_before_reading(self):
        self.assertEqual(self.call('POST').status_code, 405)
        self.events.assert_not_called()
        self.confirmations.assert_not_called()
