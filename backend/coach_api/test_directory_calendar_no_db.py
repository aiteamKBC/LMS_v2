"""Calendar overview regressions with database and Microsoft access mocked."""
import json
from contextlib import ExitStack
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import DatabaseError
from django.test import RequestFactory, SimpleTestCase

from . import directory_calendar as calendar, views

OWNER = 'coach@example.test'
OTHER = 'other@example.test'
START, END = date(2027, 5, 24), date(2027, 5, 30)
REFRESHED = datetime(2026, 11, 1, tzinfo=timezone.utc)


class MissingBookingTests(SimpleTestCase):
    def setUp(self):
        self.manager = MagicMock()
        self.manager.select_related.return_value = self.manager
        self.query = self.manager.annotate.return_value.filter.return_value
        self.query.exclude.return_value = self.query
        self.query.values_list.return_value = [(OWNER, 'booking-1', 1, 'operation-1')]
        self.record = SimpleNamespace(owner_key=OWNER, event_key='booking-1', pk=1,
            operation_id='operation-1', learner_profile_id=99, review_template_id='', owner_name='Coach')
        self.query.order_by.return_value = [self.record]
        profiles = MagicMock()
        profiles.filter.return_value.select_related.return_value.only.return_value = [SimpleNamespace(id=99)]
        self.profiles = profiles
        for target, value in [('learner_api.models.LearnerProfile.objects', profiles),
                              ('coach_api.views.review_type_fields_by_template', MagicMock(return_value={})),
                              ('coach_api.views.review_titles_by_template', MagicMock(return_value={}))]:
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.patch = patch.object(calendar.CoachCalendarEvent, 'objects', self.manager)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_past_and_future_bookings_use_requested_range_not_dashboard_horizon(self):
        for start, end in [(date(2026, 7, 1), date(2026, 7, 7)), (START, END)]:
            with self.subTest(start=start):
                self.assertEqual(calendar.missing_booking_owners({OWNER}, [], start, end), {OWNER})
                self.manager.annotate.return_value.filter.assert_called_with(
                    owner_key__in=[OWNER], scheduled_date__range=(start, end), scheduled_time__isnull=False)
        self.assertIn((('graph_event_id', ''),), [tuple(call.kwargs.items()) for call in self.query.exclude.call_args_list])
        self.query.exclude.assert_any_call(status='cancelled')
        self.query.exclude.assert_any_call(sync_state='cancelled')
        owner_key = self.manager.annotate.call_args.kwargs['owner_key']
        self.assertIn('owner_coach__email', str(owner_key))

    def test_reconciled_and_imported_identities_do_not_duplicate_bookings(self):
        for field, value in [('eventKey', 'booking-1'), ('calendarEventKey', 'booking-1'),
                             ('calendarEventId', '1'), ('operationId', 'operation-1')]:
            with self.subTest(field=field):
                rows = [(OWNER, REFRESHED, json.dumps({field: value}))]
                self.assertEqual(calendar.missing_booking_owners({OWNER}, rows, START, END), set())

    def test_another_coachs_event_does_not_hide_the_owners_booking(self):
        rows = [(OTHER, REFRESHED, {'eventKey': 'booking-1'})]
        self.assertEqual(calendar.missing_booking_owners({OWNER, OTHER}, rows, START, END), {OWNER})
        self.query.values_list.return_value = [(OTHER, 'booking-1', 1, 'operation-1')]
        self.assertEqual(calendar.missing_booking_owners({OWNER}, [], START, END), set())

    def test_missing_bookings_are_serialized_in_bulk_without_rebuilding_coach_timetables(self):
        event = {'eventKey': 'imported-review:17:8', 'calendarEventKey': 'booking-1',
                 'reviewSource': 'aptem', 'reviewId': '8', 'meetingLink': 'https://example.test/meeting'}
        with patch.object(views, 'collect_generated_timetable') as read, \
             patch.object(views, 'build_catchup_calendar_event', return_value=event) as serialize, \
             patch('coach_api.meeting_outcomes.annotate_meeting_outcomes') as outcomes:
            result = calendar.read_missing_bookings({OWNER, OTHER}, [], START, END)
            self.assertEqual(result, {OWNER: [event]})
            read.assert_not_called()
            serialize.assert_called_once()
            self.profiles.filter.assert_called_once_with(id__in=[99])
            outcomes.assert_called_once_with([event])

    def test_complete_preview_avoids_timetable_rebuild(self):
        with patch.object(views, 'collect_generated_timetable') as read:
            self.assertEqual(calendar.read_missing_bookings({OWNER},
                [(OWNER, REFRESHED, {'eventKey': 'booking-1'})], START, END), {})
            read.assert_not_called()

    def test_resolver_failure_remains_an_error(self):
        with patch.object(views, 'build_catchup_calendar_event', side_effect=DatabaseError('offline')):
            with self.assertRaises(DatabaseError):
                calendar.read_missing_bookings({OWNER}, [], START, END)


class DirectoryCalendarResponseTests(SimpleTestCase):
    def request(self, *, role='admin', access='super-admin', rows=(), snapshots=(OWNER,),
                current=None, error=None, method='get'):
        request = getattr(RequestFactory(), method)('/coach_api/coaches/calendar',
            {'start': START.isoformat(), 'end': END.isoformat()})
        staff = MagicMock()
        staff.annotate.return_value.filter.return_value.values_list.return_value = [OWNER, OTHER]
        data = {}
        for email in (OWNER, OTHER):
            events = calendar.merge_calendar_events([event for account, _, event in rows if account == email and event],
                                                   (current or {}).get(email, []))
            events.sort(key=lambda event: (event.get('date') or '', event.get('eventKey') or ''))
            data[email] = {'events': events, 'reviewGenerationIssues': []}
        with ExitStack() as stack:
            stack.enter_context(patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role=role)))
            stack.enter_context(patch('login.permissions._accesses_of', return_value={access}))
            stack.enter_context(patch('coach_api.identities.coach_identities', return_value=[
                SimpleNamespace(email=email, username='Synthetic Coach') for email in (OWNER, OTHER)]))
            stack.enter_context(patch('coach_api.services.dashboard.current.load_profiles', return_value=[]))
            stack.enter_context(patch.object(views.logger, 'exception'))
            read = stack.enter_context(patch('coach_api.services.dashboard.calendar.calendars', return_value=data, side_effect=error))
            response = views.coach_directory_calendar(request)
            return response, read

    def test_fills_missing_booking_and_preserves_live_sessions_without_duplicates(self):
        old = {'eventKey': 'booking-1', 'source': 'mcr', 'date': '2027-05-28'}
        live = {'eventKey': 'live-1', 'source': 'live-session', 'date': '2027-05-27'}
        fresh = {**old, 'scheduledTime': '10:00', 'meetingLink': 'https://example.test/meeting'}
        response, _ = self.request(rows=[(OWNER, REFRESHED, old), (OWNER, REFRESHED, live)],
                                   current={OWNER: [fresh]})
        self.assertEqual(response.status_code, 200)
        result = json.loads(response.content)
        self.assertEqual(result['calendars'][0]['events'], [live, fresh])
        self.assertEqual(result['missingCoaches'], [])

    def test_current_calendar_is_complete_without_any_dashboard_snapshot(self):
        response, _ = self.request(snapshots=(), current={OWNER: [{'eventKey': 'booking-1'}]})
        result = json.loads(response.content)
        self.assertEqual([row['email'] for row in result['calendars']], [OWNER, OTHER])
        self.assertEqual(result['calendars'][0]['events'], [{'eventKey': 'booking-1'}])
        # All current sources succeeded, including the other coach's empty week.
        self.assertEqual(result['missingCoaches'], [])

    def test_read_failure_returns_503_without_private_error_details(self):
        response, _ = self.request(error=DatabaseError('private database details'))
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('private database details', response.content.decode())

    def test_non_admin_roles_cannot_read_other_coaches_bookings(self):
        for role, access in [('learner', ''), ('employer', ''), ('staff', 'coach'), ('staff', 'curriculum')]:
            with self.subTest(role=role, access=access):
                response, read = self.request(role=role, access=access)
                self.assertEqual(response.status_code, 403)
                read.assert_not_called()

    def test_post_cannot_trigger_the_calendar_read(self):
        response, read = self.request(method='post')
        self.assertEqual(response.status_code, 405)
        read.assert_not_called()

    def test_known_empty_week_is_not_reported_as_a_failed_calendar(self):
        response, _ = self.request(snapshots=(OWNER, OTHER))
        payload = json.loads(response.content)
        self.assertEqual(payload['missingCoaches'], [])
        self.assertEqual([row['events'] for row in payload['calendars']], [[], []])

    def test_missing_booking_does_not_remove_other_imported_reviews(self):
        imported = {'eventKey': 'imported-review:99:8', 'calendarEventKey': 'booking-8', 'source': 'mcr'}
        extra = {'eventKey': 'booking-extra', 'source': 'student-support'}
        response, _ = self.request(rows=[(OWNER, REFRESHED, imported)], current={OWNER: [extra]})
        events = json.loads(response.content)['calendars'][0]['events']
        self.assertEqual({event['eventKey'] for event in events}, {'imported-review:99:8', 'booking-extra'})

    def test_merge_preserves_imported_review_identity_and_updates_its_booking_once(self):
        imported = {'eventKey': 'imported-review:99:8', 'calendarEventKey': 'booking-8',
                    'reviewSource': 'aptem', 'reviewId': '8', 'scheduledTime': '09:00'}
        result = calendar.merge_calendar_events([imported], [{'eventKey': 'booking-8', 'scheduledTime': '10:00'}])
        self.assertEqual(result, [{**imported, 'scheduledTime': '10:00'}])
