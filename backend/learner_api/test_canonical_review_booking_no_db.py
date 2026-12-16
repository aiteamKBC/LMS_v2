"""Native calendar booking uses the same canonical coach as its occurrence.

Real booking endpoint and event resolver, synthetic storage and sync adapters.
No database or Microsoft access is permitted by the no-I/O runner.
"""
import json
from datetime import date
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase

from coach_api import views as coach
from coach_api.models import CoachCalendarEvent
from . import calendar, coach_availability


class CanonicalReviewBookingTests(SimpleTestCase):
    def setUp(self):
        self.source = SimpleNamespace(pk=101, username='Synthetic learner', email='learner@example.invalid',
            coach_email='snapshot@example.invalid', coach_name='Snapshot coach', aptem_id=None)
        self.profile = SimpleNamespace(id=248, enrolment_id=101, full_name=self.source.username,
            username=self.source.username, email=self.source.email, coach_email='canonical@example.invalid',
            coach_name='Canonical coach', programme='Synthetic programme', cohort='Synthetic cohort',
            learner_type='commercial', aptem_id=None)
        self.event = coach.build_generated_calendar_event(learner=self.profile,
            owner_email=self.profile.coach_email, owner_name=self.profile.coach_name,
            event_type=coach.review_event_type_for_type_code('mcm'), sequence=2,
            target_date=date(2026, 9, 1), review_template_id='REV-SYNTHETIC',
            review_type={'reviewTypeCode': 'mcm'}, review_title='Monthly Coaching Meeting')
        model = Mock()
        model.all_learners.filter.return_value.defer.return_value = model.all_learners.filter.return_value
        model.all_learners.filter.return_value.first.return_value = self.source
        self.enterContext(patch.dict(calendar.SOURCE_MODELS, {'commercial': model, 'apprenticeship': model}))
        self.enterContext(patch.object(calendar, '_calendar_profile', return_value=self.profile))
        self.enterContext(patch('learner_api.identity.learner_profile_for_source', return_value=self.profile))
        self.enterContext(patch.object(calendar, 'booking_date_restriction', return_value=None))
        self.lookup = self.enterContext(patch.object(coach, 'collect_generated_timetable', side_effect=lambda owner, **scope: {
            'owner_name': self.profile.coach_name,
            'events': [self.event] if owner == self.profile.coach_email else [],
        }))
        self.rows = {}
        self.enterContext(patch.object(CoachCalendarEvent.objects, 'filter')).return_value.first.return_value = None
        self.create = self.enterContext(patch.object(CoachCalendarEvent.objects, 'get_or_create', side_effect=self.get_or_create))
        self.enterContext(patch.object(calendar, 'require_native_review_creation'))
        self.template = self.enterContext(patch.object(coach, 'require_review_template_for_first_linkage'))
        self.personal = self.enterContext(patch('learner_api.calendar_connections.booking_conflicts', return_value=False))
        self.available = self.enterContext(patch('coach_api.booking_availability.ensure_coach_review_slot_available'))
        self.reserve = self.enterContext(patch.object(coach, 'persist_calendar_sync_reservation', side_effect=lambda row, **kw: row))
        self.sync = self.enterContext(patch.object(coach, 'synchronize_reserved_calendar_event', side_effect=lambda pk, event: (self.rows[event['eventKey']], '', True)))
        self.enterContext(patch.object(calendar, '_booking_response_event', side_effect=lambda row, event=None: {
            'eventKey': row.event_key, 'status': row.status, 'learnerId': str(row.learner_profile_id),
            'source': row.event_type, 'reviewTemplateId': row.review_template_id,
            'occurrenceNumber': row.occurrence_number,
        }))

    def get_or_create(self, *, event_key, defaults):
        created = event_key not in self.rows
        if created:
            self.rows[event_key] = CoachCalendarEvent(pk=len(self.rows) + 1, event_key=event_key, **defaults)
        return self.rows[event_key], created

    def book(self, kind='commercial', **changes):
        payload = dict(sessionType='mcr', eventKey=self.event['eventKey'], scheduledDate='2026-12-17',
                       scheduledTime='15:00', durationMinutes=45, timezoneOffsetMinutes=0)
        payload.update(changes)
        request = RequestFactory().post(f'/learner_api/calendar/{kind}/101/book/',
                                       json.dumps(payload), content_type='application/json')
        return unwrap(calendar.learner_calendar_book)(request, kind, 101)

    def test_generated_mcm_books_without_a_persisted_event_for_both_entry_points_and_kinds(self):
        for kind in ('commercial', 'apprenticeship'):
            for entry in ('Studio', 'Tab View'):
                with self.subTest(kind=kind, entry=entry):
                    self.rows.clear()
                    response = self.book(kind)
                    self.assertEqual(response.status_code, 201, response.content)
                    calendar.SOURCE_MODELS[kind].all_learners.filter.return_value.defer.assert_called_with(
                        'learning_plan', 'training_plan', 'free_courses', 'modules', 'weeks', 'components')
                    self.assertEqual(json.loads(response.content)['event'], {
                        'eventKey': 'review:248:REV-SYNTHETIC:2', 'status': 'scheduled', 'learnerId': '248',
                        'source': 'mcr', 'reviewTemplateId': 'REV-SYNTHETIC', 'occurrenceNumber': 2})
                    self.lookup.assert_called_with('canonical@example.invalid', learner_id=248,
                        include_live_sessions=False, include_scheduler_queues=False)
                    self.assertEqual(self.available.call_args.args[0], 'canonical@example.invalid')
                    row = self.rows[self.event['eventKey']]
                    self.assertEqual(row.owner_email, 'canonical@example.invalid')
                    self.assertEqual(row.duration_minutes, 45)
                    self.assertEqual(row.learner_profile_id, 248)
                    self.reserve.assert_called_with(row, review_event=self.event)
                    self.sync.assert_called_with(row.pk, self.event)
                    self.template.assert_called_with('REV-SYNTHETIC')
                    self.assertEqual(self.personal.call_args.kwargs['business_time_zone'], 'Europe/London')

    def test_replay_preserves_the_same_canonical_occurrence(self):
        self.assertEqual(self.book().status_code, 201)
        row = self.rows[self.event['eventKey']]
        row.review_instance_id = 'INSTANCE-SYNTHETIC'
        self.assertEqual(self.book().status_code, 200)
        self.assertEqual(len(self.rows), 1)
        self.assertEqual(row.review_instance_id, 'INSTANCE-SYNTHETIC')
        self.template.assert_called_once()

    def test_canonical_coach_unassigned_does_not_fall_back_to_snapshot(self):
        self.profile.coach_email = ''
        response = self.book()
        self.assertEqual(response.status_code, 400)
        self.assertIn('No coach', json.loads(response.content)['error'])
        self.lookup.assert_not_called()
        self.create.assert_not_called()
        self.sync.assert_not_called()

    def test_missing_foreign_or_wrong_type_event_still_fails_before_writes(self):
        for changes in ({'eventKey': 'review:999:REV-SYNTHETIC:2'}, {'learnerId': '999'}, {'source': 'progress-review'}):
            with self.subTest(changes=changes):
                original = self.event.copy()
                self.event.update(changes)
                response = self.book(eventKey=original['eventKey'])
                self.assertEqual(response.status_code, 404)
                self.event.clear()
                self.event.update(original)
        self.create.assert_not_called()
        self.sync.assert_not_called()

    def test_completed_or_busy_review_is_rejected(self):
        self.event['status'] = 'completed'
        self.assertEqual(self.book().status_code, 409)
        self.event['status'] = 'not-scheduled'
        self.personal.return_value = True
        self.assertEqual(self.book().status_code, 409)
        self.personal.return_value = False
        self.available.side_effect = coach.LearnerCalendarConflict('Busy')
        self.assertEqual(self.book().status_code, 409)
        self.create.assert_not_called()
        self.sync.assert_not_called()

    def test_mcm_type_code_is_not_a_booking_event_type(self):
        self.assertEqual(self.book(sessionType='mcm').status_code, 400)
        self.lookup.assert_not_called()
        self.create.assert_not_called()

    def test_cleared_enrolment_snapshot_does_not_remove_canonical_assignment(self):
        self.source.coach_email = ''
        self.source.coach_name = ''
        self.assertEqual(self.book().status_code, 201)
        self.lookup.assert_called_with('canonical@example.invalid', learner_id=248,
                        include_live_sessions=False, include_scheduler_queues=False)

    def test_sync_failure_remains_visible_without_changing_occurrence_identity(self):
        self.sync.side_effect = lambda pk, event: (self.rows[event['eventKey']], 'Microsoft calendar sync is unavailable.', False)
        response = self.book()
        self.assertEqual(response.status_code, 201)
        result = json.loads(response.content)
        self.assertTrue(result['warning'])
        self.assertEqual(result['event']['eventKey'], self.event['eventKey'])
        self.assertEqual(result['event']['status'], 'scheduled')
        self.assertEqual(len(self.rows), 1)

    def test_unassigned_native_review_slots_do_not_check_the_snapshot_mailbox(self):
        self.profile.coach_email = ''
        with patch.object(coach_availability, 'free_slots') as free:
            request = RequestFactory().get('/slots/', {'date': '2026-12-17', 'purpose': 'review'})
            response = unwrap(coach_availability.coach_available_slots)(request, 'commercial', 101)
        self.assertEqual(response.status_code, 400)
        free.assert_not_called()

    def test_native_review_slots_use_canonical_coach_and_preserve_imported_selection(self):
        free = self.enterContext(patch.object(coach_availability, 'free_slots', return_value=['15:00']))
        for imported, expected in ((False, 'canonical@example.invalid'), (True, 'snapshot@example.invalid')):
            for kind in ('commercial', 'apprenticeship'):
                with self.subTest(imported=imported, kind=kind):
                    self.source.aptem_id = '700' if imported else None
                    request = RequestFactory().get('/slots/', {'date': '2026-12-17', 'durationMinutes': 45, 'purpose': 'review'})
                    response = unwrap(coach_availability.coach_available_slots)(request, kind, 101)
                    self.assertEqual(response.status_code, 200, response.content)
                    self.assertEqual(free.call_args.args[0], expected)
                    self.assertTrue(free.call_args.kwargs['review_hours'])

    def test_other_native_review_types_share_canonical_owner_resolution(self):
        for source in ('progress-review', 'review'):
            with self.subTest(source=source):
                self.rows.clear()
                self.event['source'] = source
                self.assertEqual(self.book(sessionType=source).status_code, 201)
                self.lookup.assert_called_with('canonical@example.invalid', learner_id=248,
                        include_live_sessions=False, include_scheduler_queues=False)
