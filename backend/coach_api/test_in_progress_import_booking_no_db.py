"""In-progress Aptem review booking rules without database or Graph calls."""
from contextlib import nullcontext
from datetime import date, time, timedelta
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from django.test import RequestFactory, SimpleTestCase
from django.utils import timezone

from .migrated_initialization import initialize_imported_review
from .migrated_rescheduling import can_reschedule
from .migrated_reviews import bookable_source_status
from .models import CoachCalendarEvent, ImportedReviewInstance, MigratedReviewTemplate


class InProgressImportBookingTests(SimpleTestCase):
    def test_only_active_source_statuses_are_bookable(self):
        self.assertEqual(bookable_source_status('In Progress'), 'in-progress')
        self.assertEqual(bookable_source_status('scheduled'), 'scheduled')
        self.assertEqual(bookable_source_status('not-scheduled'), 'not-scheduled')
        for status in ('completed', 'awaiting-signature', 'cancelled', 'unknown'):
            self.assertIsNone(bookable_source_status(status))

    def test_initializing_an_in_progress_progress_review_preserves_its_state(self):
        owner = 'coach@example.invalid'
        definition = {
            'canInitialize': True, 'readOnly': True, 'sourceStatus': 'In Progress',
            'historicalReview': {'id': 73, 'type': 'Progress Review'},
            'instance': {'id': 'imported-review:synthetic', 'learnerId': 42},
            'migratedProgrammeKey': 'id:synthetic',
        }
        template = MigratedReviewTemplate(definition_json={'sections': []})
        learner_query = Mock()
        learner_query.values_list.return_value.first.return_value = owner
        overlay_query = Mock()
        overlay_query.exclude.return_value.exists.return_value = False
        saved_defaults = {}

        def create_overlay(**kwargs):
            saved_defaults.update(kwargs['defaults'])
            # The model exposes learner_profile_id under its legacy learner_id name too.
            defaults = kwargs['defaults']
            return SimpleNamespace(**defaults, learner_id=defaults['learner_profile_id']), True

        with patch('coach_api.migrated_initialization.transaction.atomic', return_value=nullcontext()), \
                patch('coach_api.views.lock_learner_calendar'), \
                patch('learner_api.models.LearnerProfile.objects.filter', return_value=learner_query), \
                patch.object(ImportedReviewInstance.objects, 'filter', return_value=overlay_query), \
                patch.object(ImportedReviewInstance.objects, 'get_or_create', side_effect=create_overlay), \
                patch('coach_api.migrated_initialization.lock_template_family'), \
                patch('coach_api.migrated_initialization.resolve_template', return_value=template), \
                patch('coach_api.migrated_initialization.validate_definition'), \
                patch('coach_api.migrated_initialization._review_snapshot', return_value={'sections': [{}]}), \
                patch('coach_api.migrated_initialization.requirements_for_definition', return_value={}):
            overlay, created = initialize_imported_review(owner, definition)

        self.assertTrue(created)
        self.assertEqual(saved_defaults['status'], 'in-progress')
        self.assertEqual(overlay.status, 'in-progress')
        self.assertEqual(saved_defaults['source_review_id'], 73)
        self.assertEqual(saved_defaults['answers'], {})

    def test_in_progress_review_can_reschedule_its_unstarted_confirmed_meeting(self):
        overlay = SimpleNamespace(status='in-progress', completed_at=None)
        future_date = timezone.now().astimezone(ZoneInfo('Europe/London')).date() + timedelta(days=30)
        record = SimpleNamespace(
            status=CoachCalendarEvent.STATUS_SCHEDULED,
            graph_event_id='synthetic-meeting', meeting_link='https://example.invalid/meeting',
            graph_web_link='', scheduled_date=future_date, scheduled_time=time(10),
            sync_state=CoachCalendarEvent.SYNC_SYNCED,
            review_completed_at=None, manager_signed_at=None,
        )
        for family in ('MCM', 'PR', 'PR_SKILLS_RADAR'):
            self.assertTrue(can_reschedule(overlay, record, family=family))
        self.assertFalse(can_reschedule(overlay, record, family='PSP'))
        overlay.completed_at = date(2027, 1, 16)
        self.assertFalse(can_reschedule(overlay, record, family='PR'))
        overlay.completed_at = None
        record.manager_signed_at = date(2027, 1, 16)
        self.assertFalse(can_reschedule(overlay, record, family='PR'))

    def test_past_in_progress_booking_requires_no_learner_attendance(self):
        overlay = SimpleNamespace(status='in-progress', completed_at=None)
        record = SimpleNamespace(
            status=CoachCalendarEvent.STATUS_SCHEDULED,
            graph_event_id='synthetic-meeting', meeting_link='https://example.invalid/meeting',
            graph_web_link='', scheduled_date=date(2020, 1, 15), scheduled_time=time(10),
            sync_state=CoachCalendarEvent.SYNC_SYNCED,
            review_completed_at=None, manager_signed_at=None,
        )
        with patch('coach_api.review_rescheduling.learner_attended', return_value=True):
            self.assertFalse(can_reschedule(overlay, record, family='PR'))
        with patch('coach_api.review_rescheduling.learner_attended', return_value=False):
            self.assertTrue(can_reschedule(overlay, record, family='PR'))

    def test_aptem_progress_also_protects_a_locally_scheduled_review(self):
        overlay = SimpleNamespace(status='scheduled', completed_at=None)
        record = SimpleNamespace(
            status=CoachCalendarEvent.STATUS_SCHEDULED,
            graph_event_id='synthetic-meeting', meeting_link='https://example.invalid/meeting',
            graph_web_link='', scheduled_date=date(2020, 1, 15), scheduled_time=time(10),
            sync_state=CoachCalendarEvent.SYNC_SYNCED,
            review_completed_at=None, manager_signed_at=None,
        )
        with patch('coach_api.review_rescheduling.learner_attended', return_value=True):
            self.assertFalse(can_reschedule(overlay, record, family='PR',
                                            source_status='In Progress'))

    def test_previous_meeting_attendance_blocks_rescheduling_a_future_slot(self):
        overlay = SimpleNamespace(status='in-progress', completed_at=None)
        future_date = timezone.now().astimezone(ZoneInfo('Europe/London')).date() + timedelta(days=30)
        record = SimpleNamespace(
            status=CoachCalendarEvent.STATUS_SCHEDULED,
            graph_event_id='synthetic-meeting', meeting_link='https://example.invalid/meeting',
            graph_web_link='', scheduled_date=future_date, scheduled_time=time(10),
            sync_state=CoachCalendarEvent.SYNC_SYNCED,
            review_completed_at=None, manager_signed_at=None,
        )
        with patch('coach_api.review_rescheduling.previous_bookings', return_value=[object()]), \
                patch('coach_api.review_rescheduling.learner_attended', return_value=True):
            self.assertFalse(can_reschedule(overlay, record, family='PR'))

    def test_confirming_first_meeting_does_not_reset_an_in_progress_review(self):
        from .views import coach_review_instance_book

        owner = 'coach@example.invalid'
        source = {'id': 73, 'aptemReviewId': 'synthetic', 'type': 'Progress Review',
                  'status': 'in-progress', 'completedDate': None, 'modernVisibility': 'current'}
        definition = {
            'sourceStatus': 'In Progress', 'historicalReview': source,
            'migratedForm': True, 'readOnly': False, 'migratedProgrammeKey': 'id:synthetic',
            'instance': {'learnerId': 42, 'targetDate': '2030-01-15'},
            'booking': {'conflict': False},
        }
        overlay = SimpleNamespace(status='in-progress', save=Mock())
        learner = SimpleNamespace(id=42)
        event = {'reviewSource': 'aptem', 'learnerId': 42, 'source': 'progress-review',
                 'sequence': 1, 'learner': 'Example Learner', 'email': 'learner@example.invalid'}
        reserved = SimpleNamespace(pk=9)
        confirmed = SimpleNamespace(pk=9, sync_state=CoachCalendarEvent.SYNC_SYNCED,
                                    graph_event_id='synthetic-meeting', meeting_link='https://example.invalid/meeting')
        payload = {'scheduledDate': '2030-01-15', 'scheduledTime': '10:00',
                   'durationMinutes': 60, 'timezoneOffsetMinutes': 0}
        request = RequestFactory().post('/coach_api/review-instances/imported-review:synthetic/book/',
                                        data=payload, content_type='application/json')

        with patch('coach_api.views.authenticated_coach_email', return_value=owner), \
                patch('coach_api.views._imported_review_definition', return_value=definition), \
                patch('coach_api.views._owned_migrated_overlay', return_value=overlay), \
                patch('coach_api.views.snapshot_assignment_valid', return_value=True), \
                patch('coach_api.views.parse_json_body', return_value=payload), \
                patch('coach_api.views.find_generated_timetable_event', return_value=(event, 'Example Coach')), \
                patch('coach_api.views.fetch_caseload_dashboard_profiles', return_value=[learner]), \
                patch('coach_api.views.coach_learner_personal_calendar_conflicts', return_value=False), \
                patch('coach_api.views.transaction.atomic', return_value=nullcontext()), \
                patch('coach_api.views.lock_learner_calendar'), \
                patch('coach_api.views.england_non_delivery_reason', return_value=None), \
                patch('coach_api.views.ensure_coach_booking_available'), \
                patch('coach_api.views.ensure_learner_calendar_available'), \
                patch('coach_api.views.synchronize_reserved_calendar_event',
                      return_value=(confirmed, None, True)), \
                patch('coach_api.views.calendar_record_has_launch_url', return_value=True), \
                patch('coach_api.booking_availability.ensure_coach_review_slot_available'), \
                patch('coach_api.booking_hours.validate_review_interval'), \
                patch('coach_api.review_sources.booking_for_imported_review', return_value=None), \
                patch.object(CoachCalendarEvent.objects, 'create', return_value=reserved) as create_meeting:
            response = unwrap(coach_review_instance_book)(request, 'imported-review:synthetic')

        self.assertEqual(response.status_code, 200)
        create_meeting.assert_called_once()
        self.assertEqual(overlay.status, 'in-progress')
        overlay.save.assert_not_called()

    def test_completed_aptem_evidence_blocks_a_new_booking(self):
        from .views import coach_review_instance_book

        definition = {
            'sourceStatus': 'In Progress',
            'historicalReview': {'type': 'Progress Review', 'status': 'in-progress',
                                 'completedDate': '2027-01-15', 'modernVisibility': 'current'},
        }
        request = RequestFactory().post('/coach_api/review-instances/imported-review:synthetic/book/',
                                        data={}, content_type='application/json')
        with patch('coach_api.views.authenticated_coach_email', return_value='coach@example.invalid'), \
                patch('coach_api.views._imported_review_definition', return_value=definition), \
                patch.object(CoachCalendarEvent.objects, 'create') as create_meeting:
            response = unwrap(coach_review_instance_book)(request, 'imported-review:synthetic')
        self.assertEqual(response.status_code, 409)
        create_meeting.assert_not_called()

    def test_cancelled_imported_meeting_can_be_booked_with_fresh_graph_identity(self):
        from .views import coach_review_instance_book
        from uuid import uuid4

        owner = 'coach@example.invalid'
        old_operation = uuid4()
        record = SimpleNamespace(
            pk=9, event_key='imported-review:synthetic', idempotency_key='imported-review:synthetic',
            owner_email=owner, learner_id=42, event_type='progress-review',
            status=CoachCalendarEvent.STATUS_NOT_SCHEDULED,
            sync_state=CoachCalendarEvent.SYNC_CANCELLED,
            graph_event_id='old-meeting', graph_immutable_event_id='old-stable-id',
            graph_organizer_email=owner, graph_web_link='https://example.invalid/old-event',
            meeting_link='https://example.invalid/old-join', meeting_provider='teams',
            scheduled_date=None, scheduled_time=None,
            duration_minutes=60, operation_id=old_operation, save=Mock(),
        )
        source = {'id': 73, 'aptemReviewId': 'synthetic', 'type': 'Progress Review',
                  'status': 'in-progress', 'completedDate': None, 'modernVisibility': 'current'}
        definition = {
            'sourceStatus': 'In Progress', 'historicalReview': source,
            'migratedForm': True, 'readOnly': False, 'migratedProgrammeKey': 'id:synthetic',
            'instance': {'learnerId': 42, 'targetDate': '2030-01-15'},
            'booking': {'conflict': False, 'eventKey': record.event_key},
        }
        overlay = SimpleNamespace(status='in-progress', save=Mock())
        learner = SimpleNamespace(id=42)
        event = {'reviewSource': 'aptem', 'learnerId': 42, 'source': 'progress-review',
                 'sequence': 1, 'learner': 'Example Learner', 'email': 'learner@example.invalid'}
        confirmed = SimpleNamespace(pk=9, sync_state=CoachCalendarEvent.SYNC_SYNCED,
                                    graph_event_id='new-meeting', meeting_link='https://example.invalid/new')
        payload = {'scheduledDate': '2030-01-15', 'scheduledTime': '10:00',
                   'durationMinutes': 60, 'timezoneOffsetMinutes': 0}
        request = RequestFactory().post('/coach_api/review-instances/imported-review:synthetic/book/',
                                        data=payload, content_type='application/json')
        with patch('coach_api.views.authenticated_coach_email', return_value=owner), \
                patch('coach_api.views._imported_review_definition', return_value=definition), \
                patch('coach_api.views._owned_migrated_overlay', return_value=overlay), \
                patch('coach_api.views.snapshot_assignment_valid', return_value=True), \
                patch('coach_api.views.parse_json_body', return_value=payload), \
                patch('coach_api.views.find_generated_timetable_event', return_value=(event, 'Coach')), \
                patch('coach_api.views.fetch_caseload_dashboard_profiles', return_value=[learner]), \
                patch('coach_api.views.coach_learner_personal_calendar_conflicts', return_value=False), \
                patch('coach_api.views.transaction.atomic', return_value=nullcontext()), \
                patch('coach_api.views.lock_learner_calendar'), \
                patch('coach_api.views.england_non_delivery_reason', return_value=None), \
                patch('coach_api.views.ensure_coach_booking_available'), \
                patch('coach_api.views.ensure_learner_calendar_available'), \
                patch('coach_api.views.persist_calendar_sync_reservation', return_value=record), \
                patch('coach_api.views.synchronize_reserved_calendar_event',
                      return_value=(confirmed, None, True)), \
                patch('coach_api.views.calendar_record_has_launch_url', return_value=True), \
                patch('coach_api.booking_availability.ensure_coach_review_slot_available'), \
                patch('coach_api.booking_hours.validate_review_interval'), \
                patch('coach_api.review_sources.booking_for_imported_review', return_value=record), \
                patch.object(CoachCalendarEvent.objects, 'filter', return_value=Mock(first=Mock(return_value=record))), \
                patch.object(CoachCalendarEvent.objects, 'create') as create_meeting:
            response = unwrap(coach_review_instance_book)(request, record.event_key)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(record.status, CoachCalendarEvent.STATUS_SCHEDULED)
        self.assertNotEqual(record.operation_id, old_operation)
        self.assertEqual(record.graph_event_id, '')
        self.assertEqual(record.meeting_link, '')
        create_meeting.assert_not_called()
        overlay.save.assert_not_called()
