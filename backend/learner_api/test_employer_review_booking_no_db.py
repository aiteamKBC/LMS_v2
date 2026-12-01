"""Scoped employer booking; storage and Graph are never contacted."""
import json
from contextlib import ExitStack
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.http import JsonResponse
from django.middleware.csrf import CsrfViewMiddleware
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve

from . import employer_review_booking as booking


class EmployerReviewBookingTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.url = '/learner_api/employer-portal/8/learner/apprenticeship/11/progress-reviews/imported-review%3A44/booking/'
        self.account = SimpleNamespace(role='employer', subject_id=8)
        self.learner = SimpleNamespace(pk=11, coach_email='coach@example.test')
        self.event = {'id': 'imported-review:44', 'eventKey': 'imported-review:44', 'source': 'progress-review',
                      'status': 'not-scheduled', 'targetDate': '2027-02-15', 'reviewId': '44',
                      'importedReview': {'id': '44', 'type': 'Progress Review', 'completedDate': None}}
        self.payload = {'scheduledDate': '2027-02-16', 'scheduledTime': '10:00', 'durationMinutes': 60,
                        'timezoneOffsetMinutes': 0, 'notes': 'Employer notes'}
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict('os.environ', {'LEARNER_API_REQUIRE_AUTH': '1'}))
        self.auth = self.stack.enter_context(patch('login.permissions.authenticate_request', side_effect=lambda _r: self.account))
        self.owned = self.stack.enter_context(patch.object(booking, '_owned_learner', return_value=(self.learner, None)))
        self.rows = self.stack.enter_context(patch.object(booking, '_employer_progress_review_rows', side_effect=lambda *_a, **_k: ([self.event], {}, None)))
        self.book = self.stack.enter_context(patch('learner_api.calendar.book_calendar_session', return_value=JsonResponse({'event': self.event})))

    def call(self, method='GET', data=None, kind='apprenticeship', csrf=True):
        request = getattr(self.factory, method.lower())(self.url, data=data if method == 'GET' else json.dumps(self.payload if data is None else data),
                                                        content_type='application/json')
        request._dont_enforce_csrf_checks = csrf
        request.login_account = self.account
        return booking.employer_review_booking(request, employer_id=8, kind=kind, learner_id=11, event_key=self.event['eventKey'])

    def test_route_resolves_source_qualified_key(self):
        match = resolve(self.url.replace('%3A', ':'))
        self.assertEqual(match.url_name, 'employer-review-booking')
        self.assertEqual(match.kwargs['event_key'], self.event['eventKey'])

    def test_context_contains_only_this_review_and_csrf_token(self):
        response = self.call()
        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([event['eventKey'] for event in payload['events']], [self.event['eventKey']])
        self.assertTrue(payload['csrfToken'])
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.book.assert_not_called()

    def test_native_and_imported_bookings_use_server_identity_for_both_kinds(self):
        for kind in ('apprenticeship', 'commercial'):
            for imported in (True, False):
                with self.subTest(kind=kind, imported=imported):
                    self.event = {**self.event, 'reviewId': '44' if imported else None,
                                  'importedReview': {'id': '44', 'type': 'Progress Review'} if imported else None,
                                  'source': 'progress-review' if imported else 'review'}
                    response = self.call('POST', kind=kind)
                    self.assertEqual(response.status_code, 200)
                    args, kwargs = self.book.call_args
                    self.assertEqual(args[1:], (kind, 11))
                    self.assertIs(args[0].login_account, self.account)
                    self.assertEqual(kwargs['payload']['eventKey'], self.event['eventKey'])
                    self.assertEqual(kwargs['payload']['sessionType'], self.event['source'])
                    self.assertEqual(kwargs['payload']['notes'], self.payload['notes'])
                    if imported:
                        self.assertEqual(kwargs['payload']['reviewId'], '44')
                        self.assertEqual(kwargs['payload']['assignmentMonth'], '2027-02')
                    else:
                        self.assertNotIn('reviewId', kwargs['payload'])

    def test_unauthenticated_learner_and_other_employer_cannot_book(self):
        for account, status in ((None, 401), (SimpleNamespace(role='learner', subject_id=11), 403),
                                (SimpleNamespace(role='employer', subject_id=9), 404)):
            with self.subTest(account=account):
                self.account = account
                self.assertEqual(self.call('POST').status_code, status)
        self.owned.assert_not_called()
        self.book.assert_not_called()

    def test_staff_and_admin_can_book_and_employer_cannot_use_general_learner_booking(self):
        for role in ('admin', 'staff'):
            self.account = SimpleNamespace(role=role, subject_id=99)
            self.assertEqual(self.call('POST').status_code, 200)
        from .calendar import learner_calendar_book
        self.account = SimpleNamespace(role='employer', subject_id=8)
        request = self.factory.post('/learner_api/calendar/apprenticeship/11/book/', data='{}', content_type='application/json')
        self.assertEqual(learner_calendar_book(request, kind='apprenticeship', pk=11).status_code, 403)

    def test_invalid_date_and_time_types_are_rejected_before_booking(self):
        for field in ('scheduledDate', 'scheduledTime'):
            for value in (None, {}, 42):
                with self.subTest(field=field, value=value):
                    self.assertEqual(self.call('POST', data={**self.payload, field: value}).status_code, 400)
        self.book.assert_not_called()

    def test_foreign_learner_and_hidden_review_are_rejected(self):
        self.owned.return_value = (None, JsonResponse({'error': 'Not found.'}, status=404))
        self.assertEqual(self.call('POST').status_code, 404)
        self.rows.assert_not_called()
        self.owned.return_value = (self.learner, None)
        self.rows.side_effect = None
        self.rows.return_value = ([], {}, None)
        self.assertEqual(self.call('POST').status_code, 404)
        self.book.assert_not_called()

    def test_forbidden_identity_fields_and_invalid_json_shapes_cannot_retarget_booking(self):
        for data in ([], None, 'text', {**self.payload, 'eventKey': 'foreign'}, {**self.payload, 'sessionType': 'mcr'},
                     {**self.payload, 'learnerId': 22}, {**self.payload, 'coachEmail': 'foreign@example.test'}):
            if data is None:
                continue
            with self.subTest(data=data):
                self.assertEqual(self.call('POST', data=data).status_code, 400)
        self.book.assert_not_called()

    def test_completed_started_cancelled_reserved_and_unsupported_reviews_cannot_be_booked(self):
        base = self.event.copy()
        variants = [{'status': state} for state in ('completed', 'awaiting-signature', 'in-progress', 'cancelled')]
        variants += [{'bookingReserved': True}, {'source': 'mcr'},
                     {'importedReview': {'type': 'Gateway Review'}},
                     {'importedReview': {'type': 'Progress Review', 'completedDate': '2026-10-01'}},
                     {'calendarEventKey': 'booking:44', 'status': 'scheduled', 'scheduledDate': '2027-02-16', 'scheduledTime': '10:00'}]
        for values in variants:
            with self.subTest(values=values):
                self.event = {**base, **values}
                self.assertEqual(self.call('POST').status_code, 409)
        self.book.assert_not_called()

    def test_source_plan_time_is_not_treated_as_a_confirmed_booking(self):
        self.event.update(status='scheduled', scheduledDate='2027-02-15', scheduledTime='09:00')
        self.assertEqual(self.call().status_code, 200)
        self.assertEqual(json.loads(self.call().content)['events'][0]['status'], 'not-scheduled')

    def test_slots_use_assigned_coach_and_uk_offset_without_excluding_arbitrary_meetings(self):
        with patch('learner_api.identity.learner_profile_for_source', return_value=SimpleNamespace()), \
             patch('learner_api.coach_availability.free_slots', return_value=['10:00']) as slots:
            response = self.call(data={'date': '2027-06-15', 'durationMinutes': 45, 'excludeEventKey': 'foreign'})
            self.assertEqual(json.loads(response.content), {'times': ['10:00']})
            slots.assert_called_once_with('coach@example.test', date(2027, 6, 15), -60, duration=45, review_hours=True)

    def test_availability_outage_and_invalid_dates_fail_closed(self):
        from .coach_availability import AvailabilityUnavailable
        with patch('learner_api.identity.learner_profile_for_source', return_value=SimpleNamespace()), \
             patch('learner_api.coach_availability.free_slots', side_effect=AvailabilityUnavailable('Calendar unavailable')) as slots:
            for day in ('invalid', '2027-02-14', '2027-12-27'):
                self.assertEqual(self.call(data={'date': day}).status_code, 400)
            slots.assert_not_called()
            self.assertEqual(self.call(data={'date': '2027-02-16'}).status_code, 503)

    def test_csrf_is_required_and_get_token_can_be_used_to_post(self):
        self.assertEqual(self.call('POST', csrf=False).status_code, 403)
        self.book.assert_not_called()
        response = self.call(csrf=False)
        token = json.loads(response.content)['csrfToken']
        request = self.factory.post(self.url, data=json.dumps(self.payload), content_type='application/json', HTTP_X_CSRFTOKEN=token)
        request.COOKIES['csrftoken'] = response.cookies['csrftoken'].value
        CsrfViewMiddleware(lambda _request: JsonResponse({})).process_request(request)
        self.assertEqual(booking.employer_review_booking(request, employer_id=8, kind='apprenticeship',
                                                        learner_id=11, event_key=self.event['eventKey']).status_code, 200)

    def test_conflict_and_partial_graph_sync_response_remain_visible(self):
        for status, result in ((409, {'error': 'Slot already booked.'}),
                               (200, {'event': self.event, 'warning': 'Invitation pending.'})):
            self.book.return_value = JsonResponse(result, status=status)
            response = self.call('POST')
            self.assertEqual(response.status_code, status)
            self.assertEqual(json.loads(response.content), result)
