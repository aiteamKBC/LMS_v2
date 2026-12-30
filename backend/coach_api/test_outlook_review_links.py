"""Calendar association against disposable SQLite with Microsoft and caseload fixtures."""
from copy import deepcopy
from datetime import date, time
from inspect import unwrap
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import DEFAULT, patch

from django.db import connections, transaction
from django.db.backends.sqlite3.base import DatabaseWrapper
from django.test import RequestFactory, override_settings

from . import outlook_review_links as links, views
from learner_api.models import LearnerProfile, PlacementCoach, PlacementProgramme, PlacementCohort, PlacementGroup
from .models import CoachCalendarEvent, CoachCalendarSequence, CoachingRecordingJob, ImportedReviewInstance, MigratedReviewTemplate, ReviewBookingReschedule, ReviewMeetingEvidenceLink


class OutlookReviewLinkTests(TestCase):
    owner = 'coach@example.invalid'
    key = 'planned-review-2'

    def setUp(self):
        self.enterContext(override_settings(DATABASE_ROUTERS=[]))
        config = deepcopy(connections['default'].settings_dict)
        self.assertEqual(config['ENGINE'], 'django.db.backends.sqlite3')
        config['NAME'] = ':memory:'
        db = DatabaseWrapper(config, 'default')
        # Django keeps in-memory SQLite connections alive on DatabaseWrapper.close().
        self.addCleanup(lambda: db.connection.close() if db.connection is not None else None)
        self.enterContext(patch.object(connections._connections, 'default', db))
        models = (PlacementProgramme, PlacementCohort, PlacementGroup, PlacementCoach, LearnerProfile,
                  CoachCalendarEvent, CoachCalendarSequence, CoachingRecordingJob, MigratedReviewTemplate,
                  ImportedReviewInstance, ReviewBookingReschedule, ReviewMeetingEvidenceLink)
        for model in models:
            self.enterContext(patch.object(model._meta, 'db_table', 'outlook_test_' + model._meta.model_name))
            for field in model._meta.local_fields:
                if field.is_relation and hasattr(field, 'db_constraint'):
                    self.enterContext(patch.object(field, 'db_constraint', False))
        # Canonical booking references are nullable before a review is linked.
        for name in ('review_template_id', 'review_instance_id'):
            self.enterContext(patch.object(CoachCalendarEvent._meta.get_field(name), 'null', True))
        with db.schema_editor() as editor:
            for model in models:
                editor.create_model(model)
        PlacementCoach.objects.create(pk='synthetic-coach', email=self.owner, name='Test coach', status='active')
        LearnerProfile._base_manager.bulk_create([
            LearnerProfile(pk=7, full_name='Jamie H (Test)', email='learner@example.invalid', enrolment_id=70,
                           coach_id='synthetic-coach', learner_type='apprenticeship', lifecycle_status='active'),
        ])
        self.enterContext(patch('socket.socket', side_effect=AssertionError('Unexpected network access')))
        self.graph = self.enterContext(patch.object(views, 'microsoft_graph_request'))
        self.enterContext(patch('coach_api.recordings_jobs.start_workers', return_value=False))
        self.enterContext(patch.object(links, 'lecture_occurrences', return_value=[]))
        self.enterContext(patch(
            'coach_api.reviews.application.outlook_review_linking.lecture_occurrences', return_value=[]))
        self.enterContext(patch.object(views, 'require_native_review_creation'))
        # The linking code reads it from its owner, which views does not forward to.
        self.enterContext(patch(
            'coach_api.reviews.infrastructure.review_sources.require_native_review_creation'))
        self.enterContext(patch('coach_api.imported_meeting_ownership.enabled_for', return_value=False))
        self.profile = SimpleNamespace(pk=7, id=7, full_name='Jamie H (Test)', email='learner@example.invalid',
                                       enrolment_id=70, aptem_id=None, coach_email=self.owner, learner_type='apprenticeship')
        self.personal = self.enterContext(patch('learner_api.calendar_connections.booking_conflicts', return_value=False))
        enrolments = self.enterContext(patch('learner_api.models.EnrolmentUser.all_learners'))
        self.enrolment_kind = enrolments.using.return_value.filter.return_value.values_list.return_value.first
        self.enrolment_kind.return_value = (70, None)
        self.enterContext(patch('curriculum_api.catalogue.infrastructure.catalogue_sources.get_holiday_rows_safe', return_value=[]))
        profiles = self.enterContext(patch('learner_api.models.LearnerProfile.objects'))
        profiles.using.return_value.select_for_update.return_value.filter.return_value.first.return_value = self.profile
        profiles.using.return_value.filter.return_value.first.return_value = self.profile
        profiles.using.return_value.filter.return_value.select_for_update.return_value.first.return_value = self.profile
        self.base = dict(eventKey=self.key, learnerId='7', source='progress-review', status='not-scheduled',
                         reviewTemplateId='template-1', occurrenceNumber=2, sequence=2, targetDate='2099-04-08')
        self.enterContext(patch.object(views, 'find_generated_timetable_event', return_value=(self.base, 'Test coach')))
        def attach(record, _base):
            record.review_instance_id = 'review-instance'
            record.save(update_fields=['review_instance_id'])
        self.enterContext(patch.object(views, 'ensure_review_instance_for_calendar_record', side_effect=attach))
        def instance(*args, **kwargs):
            return dict(id='review-instance', calendar_event_id=CoachCalendarEvent.objects.get().pk, learner_id=7,
                        coach_email=self.owner, review_template_id='template-1', status='scheduled')
        self.enterContext(patch.object(views.review_infrastructure_instance_rows, 'get_review_instance', side_effect=instance))
        self.event = dict(id='immutable', iCalUId='occurrence-uid', subject='Progress review - Jamie H (Test)',
                          start={'dateTime': '2099-04-08T09:00:00Z'}, end={'dateTime': '2099-04-08T10:00:00Z'},
                          organizer={'emailAddress': {'address': 'bookings@example.invalid'}}, isOrganizer=False,
                          attendees=[{'emailAddress': {'address': self.profile.email}}],
                          onlineMeeting={'joinUrl': 'https://teams.microsoft.com/l/meetup-join/synthetic'})
        self.context = links.event_context(self.owner, {**self.event, 'id': 'regular'})
        self.graph.return_value = self.event
        def graph_read(method, path, **options):
            if '/calendarView?' in path:
                self.assertEqual(method, 'GET')
                self.assertIn('IdType="ImmutableId"', options['extra_headers']['Prefer'])
                return {'value': [self.event]}
            return DEFAULT
        self.graph.side_effect = graph_read

    def link(self):
        links.link_review(self.owner, 7, self.key, self.context, self.event, self.owner)

    def assert_availability_read(self):
        self.assertEqual(self.graph.call_count, 1)
        method, path = self.graph.call_args.args
        self.assertEqual(method, 'GET')
        self.assertIn('/calendarView?', path)

    def manage(self, version, action='release', **changes):
        body = dict(action=action, reviewKey=self.key, learnerId=7, bookingVersion=version, **changes)
        request = RequestFactory().post('/coach_api/coach/timetable/booking/manage', body, content_type='application/json')
        with patch.object(links, 'authenticated_coach_email', return_value=self.owner), \
             patch.object(views.review_application_instance_lifecycle, 'mark_review_instance_not_scheduled', return_value=True):
            return unwrap(links.manage_booking)(request)

    def test_guest_can_release_only_the_local_booking_and_old_version_cannot_release_a_new_booking(self):
        self.link()
        self.assert_availability_read()
        self.graph.reset_mock()
        row = CoachCalendarEvent.objects.get()
        version = views.booking_version(row)
        self.assertEqual(self.manage('old-version').status_code, 409)
        self.assertFalse(ReviewBookingReschedule.objects.exists())
        self.assertEqual(self.manage(version).status_code, 200)
        row.refresh_from_db()
        self.assertIsNone(row.scheduled_time)
        self.assertEqual(row.review_instance_id, 'review-instance')
        self.assertEqual(ReviewBookingReschedule.objects.get().graph_event_id, 'regular')
        self.graph.assert_not_called()
        self.link()
        self.assertEqual(self.manage(version).status_code, 409)
        self.assertEqual(CoachCalendarEvent.objects.get().scheduled_time, time(10))

    def test_replacement_rolls_back_on_conflict_then_adopts_only_the_verified_occurrence(self):
        self.link()
        self.assert_availability_read()
        self.graph.reset_mock()
        record = CoachCalendarEvent.objects.get()
        version = views.booking_version(record)
        new_event = {**self.event, 'id': 'new-immutable', 'iCalUId': 'uid-2',
                     'start': {'dateTime': '2099-04-08T14:00:00Z'}, 'end': {'dateTime': '2099-04-08T14:30:00Z'}}
        token = links.calendar_reference(links.event_context(self.owner, {**new_event, 'id': 'new-regular'}))
        self.graph.return_value = new_event
        self.enterContext(patch('coach_api.booking_availability.coach_outlook_busy_intervals', return_value=[]))
        with patch.object(views, 'ensure_coach_booking_available', side_effect=views.LearnerCalendarConflict('Busy')):
            self.assertEqual(self.manage(version, 'replace', reference=token).status_code, 409)
        record.refresh_from_db()
        self.assertEqual((record.graph_event_id, record.scheduled_time), ('regular', time(10)))
        self.assertFalse(ReviewBookingReschedule.objects.exists())
        response = self.manage(version, 'replace', reference=token)
        self.assertEqual(response.status_code, 200, response.content)
        record.refresh_from_db()
        self.assertEqual((record.graph_event_id, record.scheduled_time), ('new-regular', time(15)))
        from .review_rescheduling import historical_record, evidence_manifests
        from .migrated_session_scope import booking_fingerprint
        archived = ReviewBookingReschedule.objects.get()
        self.assertEqual(booking_fingerprint(historical_record(record, archived)), archived.booking_fingerprint)
        self.assertEqual(evidence_manifests(record, [archived]), [])
        self.assertEqual([call.args[0] for call in self.graph.call_args_list], ['GET', 'GET'])

    def test_relink_disputed_personal_support_plan_keeps_started_form_and_same_review(self):
        self.key = 'imported-review:psp-test'
        self.base.update(eventKey=self.key, source='progress-review', reviewSource='aptem',
                         importedReviewType='Personal Support Plan', reviewTemplateId=None)
        source = dict(id='100', aptemReviewId='psp-test', type='Personal Support Plan', status='In Progress')
        definition = dict(instance={'id': self.key, 'learnerId': 7}, historicalReview=source,
                          readOnly=True, booking={'canBook': True})
        self.enterContext(patch.object(views, '_imported_review_definition', return_value=definition))
        self.enterContext(patch.object(views, 'fetch_caseload_dashboard_profiles', return_value=[self.profile]))
        overlay = ImportedReviewInstance.objects.create(event_key=self.key, learner_id=7, owner_email=self.owner,
            source_review_id=100, status='in-progress', answers={'saved': 'answer'})
        row = CoachCalendarEvent.objects.create(event_key=self.key, target_date='2099-04-08', learner_id=7,
            owner_email=self.owner, event_type='progress-review', status='scheduled', sync_state='reconciliation',
            graph_event_id='old-regular', scheduled_date='2020-01-15', scheduled_time='11:00', duration_minutes=30)
        row.refresh_from_db()
        self.enterContext(patch('coach_api.booking_availability.coach_outlook_busy_intervals', return_value=[]))
        response = self.manage(views.booking_version(row), 'replace', reference=links.calendar_reference(self.context))
        self.assertEqual(response.status_code, 200, response.content)
        row.refresh_from_db()
        overlay.refresh_from_db()
        self.assertEqual((row.graph_event_id, row.scheduled_time, row.review_instance_id), ('regular', time(10), None))
        self.assertEqual((overlay.status, overlay.answers), ('in-progress', {'saved': 'answer'}))
        self.assertEqual(ReviewBookingReschedule.objects.get().graph_event_id, 'old-regular')

    def post_as_staff(self, access, *, selected_coach=None, staff_id=21, learner_id=7, context=None,
                      release_version=None, purpose=None):
        actor_email = self.owner if access == 'coach' else 'staff@example.invalid'
        actor = SimpleNamespace(id=staff_id, pk=staff_id, username='Synthetic staff', email=actor_email, access=access, access_extra='')
        coach = SimpleNamespace(id=31, pk=31, username='Test coach', email=self.owner, access='coach', access_extra='')
        body = {'reference': links.calendar_reference(context or self.context), 'learnerId': learner_id,
                'reviewKey': self.key, 'linkedByAdminStaffId': 999}
        if selected_coach:
            body['viewAsCoach'] = selected_coach
        if purpose:
            body['purpose'] = purpose
        if release_version is not None:
            body.update(action='release', bookingVersion=release_version)
        path = '/booking/manage' if release_version is not None else '/outlook/link'
        request = RequestFactory().post('/coach_api/coach/timetable' + path, body, content_type='application/json')
        request.login_account = SimpleNamespace(subject_type='staff', subject_id=actor.id,
                                                role='admin' if access == 'super-admin' else 'staff')
        # Inject directory records, keeping the real access and ownership gates.
        def directory(*, staff_id=None, email=None, **kwargs):
            if email is not None:
                return [coach] if email == self.owner else []
            return [actor] if access == 'coach' and staff_id == actor.id else []
        with patch('coach_api.identities.coach_identities', side_effect=directory), \
             patch('login.permissions.authenticate_request', return_value=request.login_account), \
             patch('learner_api.models.StaffUser.objects') as staff, \
             patch('coach_api.dashboard_cache.invalidate_coach_dashboard_cache'), \
             patch('coach_api.dashboard_refresh.schedule_coach_dashboard_refresh'):
            staff.filter.return_value.only.return_value.first.return_value = actor
            staff.annotate.return_value.filter.return_value.only.return_value = [coach] if selected_coach == self.owner else []
            return links.manage_booking(request) if release_version is not None else links.link(request)

    def test_view_as_and_different_learner_cannot_release_the_coachs_reservation(self):
        self.link()
        version = views.booking_version(CoachCalendarEvent.objects.get())
        self.assertEqual(self.post_as_staff('super-admin', selected_coach=self.owner, release_version=version).status_code, 403)
        self.assertEqual(self.post_as_staff('coach', learner_id=8, release_version=version).status_code, 409)
        self.assertFalse(ReviewBookingReschedule.objects.exists())
        self.assertEqual(CoachCalendarEvent.objects.get().scheduled_time, time(10))

    def test_super_admin_links_in_selected_workspace_and_retry_keeps_the_original_actor(self):
        for admin_id in (21, 22):
            response = self.post_as_staff('super-admin', selected_coach=self.owner, staff_id=admin_id)
            self.assertEqual(response.status_code, 200, response.content)
        booking = CoachCalendarEvent.objects.get()
        operation = CoachingRecordingJob.objects.get().context
        self.assertEqual((booking.owner_email, booking.learner_id), (self.owner, 7))
        self.assertEqual((operation['record'], operation['linkedByAdminStaffId']), (booking.pk, 21))
        self.assertEqual([call.args[0] for call in self.graph.call_args_list], ['GET', 'GET', 'GET'])
        self.assertEqual(sum('/calendarView?' in call.args[1] for call in self.graph.call_args_list), 1)

    def test_coach_links_their_own_meeting_without_accepting_a_supplied_admin_identity(self):
        response = self.post_as_staff('coach')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(CoachCalendarEvent.objects.get().owner_email, self.owner)
        self.assertNotIn('linkedByAdminStaffId', CoachingRecordingJob.objects.get().context)

    def test_official_outlook_booking_is_available_as_evidence_from_its_review(self):
        from .review_meeting_evidence import review_evidence

        self.link()
        for params in ({'reviewKey': self.key}, {'instanceId': 'review-instance'}):
            request = RequestFactory().get('/review-meeting-evidence', params)
            request.coach_email = self.owner
            data = json.loads(unwrap(review_evidence)(request).content)
            self.assertEqual(data, {'link': None, 'booking': {
                'eventKey': self.key, 'startsAt': self.context['start'],
            }})
        self.assertFalse(ReviewMeetingEvidenceLink.objects.exists())
        request = RequestFactory().get('/review-meeting-evidence', {'reviewKey': self.key})
        request.coach_email = 'other@example.invalid'
        self.assertEqual(json.loads(unwrap(review_evidence)(request).content), {'link': None})

    def test_completed_source_review_links_historical_evidence_without_opening_a_form_or_booking(self):
        from .review_meeting_evidence import review_evidence

        self.key = 'imported-review:historical'
        self.base.update(eventKey=self.key, source='review', status='completed', reviewSource='aptem')
        self.base.pop('reviewTemplateId')
        public_event = {**self.event, 'id': 'regular'}
        for field, stamp in [('start', '2024-04-08T09:00:12Z'), ('end', '2024-04-08T10:00:12Z')]:
            public_event[field] = self.event[field] = {'dateTime': stamp}
        self.context = links.event_context(self.owner, public_event)
        for actor in (21, 22):
            response = self.post_as_staff('super-admin', selected_coach=self.owner, staff_id=actor, purpose='evidence')
            self.assertEqual(response.status_code, 200, response.content)
        attachment = ReviewMeetingEvidenceLink.objects.get()
        self.assertEqual((attachment.review_key, attachment.linked_by_admin_id), (self.key, 21))
        self.assertEqual(CoachingRecordingJob.objects.get(kind='review-evidence').context, self.context)
        self.assertFalse(CoachCalendarEvent.objects.exists())
        self.assertFalse(ImportedReviewInstance.objects.exists())
        self.assertEqual([call.args[0] for call in self.graph.call_args_list], ['GET', 'GET'])

        request = RequestFactory().get('/outlook', {'start': '2024-04-08', 'end': '2024-04-08'})
        request.coach_email = self.owner
        with patch.object(links, 'load_coach_calendar', return_value=[public_event]):
            event, = json.loads(unwrap(links.calendar_feed)(request).content)['events']
        self.assertEqual((event['evidenceLinked'], event['reference'], event['eventKey']), (True, None, None))

        for param in ('reviewKey', 'instanceId'):
            request = RequestFactory().get('/review-meeting-evidence', {param: self.key})
            request.coach_email = self.owner
            result = json.loads(unwrap(review_evidence)(request).content)['link']
            self.assertEqual(result['eventKey'], attachment.calendar_key)
            self.assertEqual(links.read_reference(result['reference']), self.context)
            request.coach_email = 'other@example.invalid'
            self.assertIsNone(json.loads(unwrap(review_evidence)(request).content)['link'])

    def test_evidence_attachment_preserves_a_review_awaiting_signature_and_cannot_be_reused(self):
        self.key = 'imported-review:submitted'
        self.base.update(eventKey=self.key, status='awaiting-signature', reviewSource='aptem')
        overlay = ImportedReviewInstance.objects.create(event_key=self.key, learner_id=7, owner_email=self.owner,
            source_review_id=100, status='awaiting-signature', answers={'meeting:summary': 'Saved by the coach'})
        snapshot = ImportedReviewInstance.objects.values().get(pk=overlay.pk)
        self.assertEqual(self.post_as_staff('coach', purpose='evidence').status_code, 200)
        self.assertEqual(ImportedReviewInstance.objects.values().get(pk=overlay.pk), snapshot)

        self.key = 'another-review'
        self.base.update(eventKey=self.key, status='not-scheduled')
        for purpose in ('evidence', 'booking'):
            self.assertEqual(self.post_as_staff('coach', purpose=purpose).status_code, 409)
        self.assertFalse(CoachCalendarEvent.objects.exists())
        self.assertEqual(ReviewMeetingEvidenceLink.objects.count(), 1)

    def test_native_custom_review_resolves_an_attachment_by_manual_occurrence_after_form_creation(self):
        from .review_meeting_evidence import review_evidence

        self.key = 'review:7:template-1:manual:addition-1'
        self.base.update(eventKey=self.key, source='review', status='completed')
        self.assertEqual(self.post_as_staff('coach', purpose='evidence').status_code, 200)
        request = RequestFactory().get('/review-meeting-evidence', {'instanceId': 'custom-instance'})
        request.coach_email = self.owner
        instance = dict(id='custom-instance', learner_id=7, coach_email=self.owner,
                        review_template_id='template-1', occurrence_ref='manual:addition-1')
        with patch('curriculum_api.review_management.infrastructure.instance_rows.get_review_instance', return_value=instance), \
             patch('coach_api.reconciliation_links.for_native', return_value=None):
            data = json.loads(unwrap(review_evidence)(request).content)
        self.assertEqual(links.read_reference(data['link']['reference']), self.context)

    def test_background_worker_fetches_then_reuses_exact_historical_transcript(self):
        from django.utils import timezone
        from . import recordings_api, recordings_jobs, recordings_transcripts
        from .recordings_calendar_media import calendar_record
        from .recordings_evidence import saved_evidence

        self.event.update(start={'dateTime': '2024-04-08T09:00:00Z'}, end={'dateTime': '2024-04-08T10:00:00Z'})
        self.context = links.event_context(self.owner, {**self.event, 'id': 'regular'})
        self.base.update(status='completed')
        self.assertEqual(self.post_as_staff('coach', purpose='evidence').status_code, 200)
        with patch.object(recordings_api, '_coaches', return_value=[{'email': self.owner}]):
            recordings_jobs.execute_job(recordings_jobs.claim_job(('review-evidence',)))
            source = CoachingRecordingJob.objects.get(kind='evidence')
            self.assertEqual(source.context, CoachingRecordingJob.objects.get(kind='attendance').context)
            self.assertEqual(source.context, self.context)
            source.result = {'base': 'users/test-organizer/onlineMeetings/meeting-id'}
            source.save(update_fields=['result'])
            CoachingRecordingJob.objects.filter(kind='review-evidence').update(next_run_at=timezone.now())
            transcript = {'content': 'WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nSynthetic text', 'source': 'microsoft'}
            with patch.object(recordings_transcripts, 'microsoft_transcript', return_value={'transcript': transcript}) as fetch:
                recordings_jobs.execute_job(recordings_jobs.claim_job(('review-evidence',)))
            self.assertEqual(fetch.call_args.args[0].event_key, calendar_record(self.context).event_key)
            self.assertEqual(fetch.call_args.args[1].pk, source.pk)
        self.assertIsNone(CoachingRecordingJob.objects.get(kind='review-evidence').next_run_at)
        with patch('coach_api.recordings_evidence.source_evidence', return_value={'state': 'not-found', 'transcript': None}), \
             patch('coach_api.recordings_evidence.local_transcript', return_value=None), \
             patch('coach_api.recordings_bunny.saved_transcript', return_value=None):
            self.assertEqual(saved_evidence(calendar_record(self.context), source)['transcript'], transcript)
            other = {**self.context, 'start': '2024-04-08T10:00:00+00:00', 'end': '2024-04-08T11:00:00+00:00'}
            self.assertIsNone(saved_evidence(calendar_record(other), source)['transcript'])

    def test_attributed_link_requires_authorized_role_selected_coach_and_matching_occurrence(self):
        for role, selected, status in [('curriculum', self.owner, 403), ('tenant-admin', self.owner, 403),
                                       ('coach', 'other-coach@example.invalid', 403), ('super-admin', None, 403),
                                       ('super-admin', 'unknown@example.invalid', 403)]:
            with self.subTest(role=role, selected=selected):
                self.assertEqual(self.post_as_staff(role, selected_coach=selected).status_code, status)
        other_meeting = {**self.context, 'owner': 'different@example.invalid'}
        self.assertEqual(self.post_as_staff('super-admin', selected_coach=self.owner, context=other_meeting).status_code, 404)
        self.graph.assert_not_called()
        self.assertFalse(CoachCalendarEvent.objects.exists())
        self.assertFalse(CoachingRecordingJob.objects.exists())

    def test_super_admin_cannot_link_a_learner_outside_the_selected_caseload(self):
        from learner_api.models import LearnerProfile
        assigned = LearnerProfile.objects.using.return_value.select_for_update.return_value.filter
        assigned.return_value.first.return_value = None
        self.assertEqual(self.post_as_staff('super-admin', selected_coach=self.owner, learner_id=92).status_code, 409)
        assigned.assert_called_with(pk=92, coach_email__iexact=self.owner, lifecycle_status='active')
        self.assertFalse(CoachCalendarEvent.objects.exists())
        self.assertFalse(CoachingRecordingJob.objects.exists())

    def test_guest_occurrence_is_linked_once_and_keeps_original_meeting(self):
        self.link()
        self.link()
        row = CoachCalendarEvent.objects.get()
        self.assertTrue(links.guest_booking(row))
        self.assertEqual((row.learner_id, row.sequence, row.scheduled_time, row.status), (7, 2, time(10), 'scheduled'))
        self.assertEqual(row.meeting_link, self.event['onlineMeeting']['joinUrl'])
        self.assertEqual(row.graph_event_id, 'regular')
        self.assertEqual(CoachingRecordingJob.objects.count(), 1)
        from learner_api.calendar import _serialize_event, _verified_native_review_booking
        instance = views.review_infrastructure_instance_rows.get_review_instance(row.review_instance_id)
        learner = SimpleNamespace(pk=70)
        self.assertTrue(_verified_native_review_booking(learner, self.profile, row, instance, {self.profile.email}))
        self.assertFalse(_verified_native_review_booking(learner, SimpleNamespace(id=8), row, instance, {self.profile.email}))
        projection = _serialize_event(row, review_types_by_template={'template-1': {'code': 'progress_review'}},
            templates_by_id={'template-1': {'name': 'Progress review'}}, compact=True, include_meeting_link=True)
        self.assertEqual((projection['id'], projection['status'], projection['scheduledTime'], projection['meetingLink']),
                         (self.key, 'scheduled', '10:00', row.meeting_link))
        self.assertTrue(projection['organizerManaged'])
        with self.assertRaisesRegex(ValueError, 'managed by its Outlook organizer'):
            views.persist_calendar_sync_reservation(row)
        self.assert_availability_read()

    def test_new_outlook_time_updates_exact_record_and_preserves_original_target(self):
        self.link()
        self.assert_availability_read()
        self.graph.reset_mock()
        context = CoachingRecordingJob.objects.get().context
        self.event.update(start={'dateTime': '2099-04-09T14:00:00Z'}, end={'dateTime': '2099-04-09T14:30:00Z'})
        links.refresh_booking(context)
        row = CoachCalendarEvent.objects.get()
        self.assertEqual((row.scheduled_date.isoformat(), row.scheduled_time, row.duration_minutes),
                         ('2099-04-09', time(15), 30))
        self.assertEqual(row.target_date.isoformat(), '2099-04-08')
        self.assertEqual([call.args[0] for call in self.graph.call_args_list], ['GET', 'GET'])

    def test_overlapping_outlook_meeting_preserves_original_booking(self):
        self.link()
        self.event.update(start={'dateTime': '2099-04-09T14:00:00Z'}, end={'dateTime': '2099-04-09T14:30:00Z'})
        other = {**self.event, 'id': 'another-occurrence', 'showAs': 'busy'}
        self.graph.side_effect = lambda method, path, **opts: (
            {'value': [self.event, other]} if '/calendarView?' in path else self.event)
        links.refresh_booking(CoachingRecordingJob.objects.get().context)
        row = CoachCalendarEvent.objects.get()
        self.assertEqual((row.scheduled_time, row.sync_state), (time(10), 'reconciliation'))
        self.assertFalse(ReviewBookingReschedule.objects.exists())

    def test_first_link_ignores_only_the_selected_coach_occurrence(self):
        other = {**self.event, 'id': 'different-meeting', 'showAs': 'busy'}
        self.graph.side_effect = lambda *args, **kwargs: {'value': [self.event, other]}
        with self.assertRaises(views.LearnerCalendarConflict):
            self.link()
        self.assertFalse(CoachCalendarEvent.objects.exists())

    def test_weekend_link_is_refused_and_weekend_move_preserves_the_weekday_booking(self):
        original = self.event.copy()
        self.event.update(start={'dateTime': '2099-04-11T09:00:00Z'}, end={'dateTime': '2099-04-11T10:00:00Z'})
        weekend = links.event_context(self.owner, self.event)
        with self.assertRaisesRegex(ValueError, 'Monday to Friday'):
            links.link_review(self.owner, 7, self.key, weekend, self.event, self.owner)
        self.graph.assert_not_called()
        self.event.update(original)
        self.link()
        self.event.update(start={'dateTime': weekend['start']}, end={'dateTime': weekend['end']})
        links.refresh_booking(CoachingRecordingJob.objects.get().context)
        row = CoachCalendarEvent.objects.get()
        self.assertEqual((row.scheduled_date, row.sync_state), (date(2099, 4, 8), 'reconciliation'))
        self.assertFalse(ReviewBookingReschedule.objects.exists())

    def test_bank_holiday_is_not_a_bookable_outlook_review(self):
        holiday = {'source': 'gov.uk', 'date': '2099-04-08', 'title': 'Test holiday'}
        with patch('curriculum_api.catalogue.infrastructure.catalogue_sources.get_holiday_rows_safe', return_value=[holiday]), \
                self.assertRaisesRegex(ValueError, 'bank holiday'):
            self.link()
        self.assertFalse(CoachCalendarEvent.objects.exists())
        self.graph.assert_not_called()

    def test_connected_learner_conflict_uses_enrolment_identity_and_keeps_the_old_booking(self):
        self.personal.return_value = True
        with self.assertRaisesRegex(ValueError, 'conflicting calendar booking'):
            self.link()
        self.personal.assert_called_once_with('apprenticeship', 70, date(2099, 4, 8), time(10), 60,
                                              outlook_uid='occurrence-uid')
        self.assertFalse(CoachCalendarEvent.objects.exists())
        self.enrolment_kind.return_value = (70, 'commercial')
        self.personal.return_value = False
        self.link()
        self.assertEqual(self.personal.call_args.args[:2], ('commercial', 70))
        self.personal.return_value = True
        self.event.update(start={'dateTime': '2099-04-09T14:00:00Z'}, end={'dateTime': '2099-04-09T14:30:00Z'})
        links.refresh_booking(CoachingRecordingJob.objects.get().context)
        row = CoachCalendarEvent.objects.get()
        self.assertEqual((row.scheduled_date, row.scheduled_time, row.sync_state),
                         (date(2099, 4, 8), time(10), 'reconciliation'))

    def test_imported_booking_without_form_follows_outlook_until_source_completes(self):
        self.link()
        row = CoachCalendarEvent.objects.get()
        row.event_key = 'imported-review:test-mcm'
        row.event_type, row.review_instance_id, row.review_template_id = 'mcr', '', ''
        row.save()
        with connections['default'].cursor() as cursor:
            cursor.execute('ATTACH DATABASE \':memory:\' AS "Learner"')
            cursor.execute('CREATE TABLE "Learner".reviews (id INTEGER PRIMARY KEY, learner_id INTEGER, '
                           'aptem_review_id TEXT, review_type TEXT, status TEXT, completed_date TEXT, review_data TEXT)')
            cursor.execute('INSERT INTO "Learner".reviews VALUES (100, 7, %s, %s, %s, NULL, %s)',
                           ['test-mcm', 'Monthly Coaching Meeting', 'Planned', '{}'])
        job = CoachingRecordingJob.objects.get().context
        self.event.update(start={'dateTime': '2099-04-09T10:00:00Z'}, end={'dateTime': '2099-04-09T11:00:00Z'})
        links.refresh_booking(job)
        row.refresh_from_db()
        self.assertEqual((row.scheduled_date, row.scheduled_time, row.sync_state), (date(2099, 4, 9), time(11), 'synced'))
        self.assertFalse(ImportedReviewInstance.objects.exists())
        ImportedReviewInstance.objects.create(event_key=row.event_key, learner_id=7, owner_email=self.owner,
                                              source_review_id=100, status='scheduled')
        with connections['default'].cursor() as cursor:
            cursor.execute('UPDATE "Learner".reviews SET status = %s WHERE id = 100', ['Finished'])
        self.event.update(start={'dateTime': '2099-04-09T14:00:00Z'}, end={'dateTime': '2099-04-09T15:00:00Z'})
        links.refresh_booking(job)
        row.refresh_from_db()
        self.assertEqual((row.scheduled_time, row.sync_state), (time(11), 'reconciliation'))
        self.assertEqual(ReviewBookingReschedule.objects.count(), 1)

    def test_lms_bookings_follow_outlook_with_calendar_closed(self):
        from .booking_availability import ensure_coach_calendar_available
        from .recordings_jobs import execute_job

        def graph_success(record, _base):
            record.graph_organizer_email = self.owner
            record.graph_event_id, record.graph_immutable_event_id = 'regular', self.event['id']
            record.meeting_link = self.event['onlineMeeting']['joinUrl']
            return ''

        self.event['organizer']['emailAddress']['address'] = self.owner
        with patch.object(views, 'sync_calendar_event_to_graph', side_effect=graph_success), \
                patch('coach_api.recordings_api._coaches', return_value=[{'email': self.owner}]):
            for kind in ('mcr', 'progress-review'):
                with self.subTest(kind=kind):
                    row = CoachCalendarEvent.objects.create(event_key=self.key, event_type=kind,
                        review_template_id='template-1', review_instance_id='review-instance',
                        owner_email=self.owner, learner_id=7, learner_email=self.profile.email,
                        target_date='2099-04-08', scheduled_date='2099-04-08', scheduled_time='11:00',
                        duration_minutes=60, status='scheduled')
                    views.synchronize_reserved_calendar_event(row.pk, self.base)
                    job = CoachingRecordingJob.objects.get(kind='review-link')
                    links.register_lms_review_bookings()
                    self.assertEqual(CoachingRecordingJob.objects.count(), 1)
                    self.event.update(start={'dateTime': '2099-04-08T13:00:00Z'},
                                      end={'dateTime': '2099-04-08T14:00:00Z'})
                    execute_job(job)
                    row.refresh_from_db()
                    self.assertEqual((row.scheduled_time, row.sync_state), (time(14), 'synced'))
                    ensure_coach_calendar_available(self.owner, row.scheduled_date, time(11), 60)
                    with self.assertRaises(views.LearnerCalendarConflict):
                        ensure_coach_calendar_available(self.owner, row.scheduled_date, time(14), 60)
                    CoachingRecordingJob.objects.all().delete()
                    row.delete()

    def test_worker_registers_legacy_bookings_only_after_verifying_the_occurrence(self):
        self.link()
        row = CoachCalendarEvent.objects.get()
        row.idempotency_key, row.graph_organizer_email = 'old-request', self.owner
        row.graph_immutable_event_id = ''
        row.save()
        CoachingRecordingJob.objects.all().delete()
        links.register_lms_review_bookings()
        legacy = CoachingRecordingJob.objects.get().context
        self.assertEqual(legacy['legacyEvent'], row.graph_event_id)
        self.assertEqual(links.refresh_booking(legacy), 300)  # Different organizer.
        row.refresh_from_db()
        self.assertEqual((row.graph_immutable_event_id, row.scheduled_time), ('', time(10)))
        self.event['organizer']['emailAddress']['address'] = self.owner
        from .graph_transport import GraphRequestError
        self.graph.side_effect = [
            GraphRequestError('Old ID after a move', status=404),
            {'value': [{'sourceId': row.graph_event_id, 'targetId': self.event['id']}]},
            self.event,
        ]
        self.assertIsNone(links.refresh_booking(legacy))
        links.register_lms_review_bookings()
        self.assertEqual(CoachingRecordingJob.objects.filter(context__existing='immutable').count(), 1)

    def _legacy_booking(self):
        self.link()
        row = CoachCalendarEvent.objects.get()
        row.idempotency_key, row.graph_organizer_email = 'legacy-booking', self.owner
        row.graph_immutable_event_id = ''
        row.save()
        CoachingRecordingJob.objects.all().delete()
        links.register_lms_review_bookings()
        self.graph.reset_mock()
        return row, CoachingRecordingJob.objects.get()

    @patch.dict('os.environ', {'LMS_GRAPH_RECONCILE': 'true'})
    def test_repeated_missing_legacy_id_defers_only_the_failed_link_and_can_recover(self):
        from datetime import timedelta
        from django.utils import timezone
        from . import recordings_jobs as jobs
        from .graph_transport import GraphRequestError
        from .outlook_review_reconciliation import REVIEW_REQUIRED

        booking, job = self._legacy_booking()
        original = (booking.graph_event_id, booking.meeting_link, booking.scheduled_date, booking.scheduled_time)
        self.enterContext(patch('coach_api.recordings_api._coaches', return_value=[{'email': self.owner}]))
        for attempt, status in enumerate((404, 410, 404), start=1):
            missing = {'sourceId': booking.graph_event_id, 'errorDetails': {'code': 'ErrorItemNotFound'}}
            self.graph.side_effect = [GraphRequestError('gone', status=status), {'value': [missing] if attempt == 3 else []}]
            CoachingRecordingJob.objects.filter(pk=job.pk).update(next_run_at=timezone.now())
            before = timezone.now()
            self.assertEqual(jobs.run_one(('review-link',)), 'failed')
            job.refresh_from_db()
            booking.refresh_from_db()
            self.assertEqual(job.error_code, 'review-link_unavailable')
            self.assertEqual(job.attempts, attempt)
            self.assertEqual((booking.status, booking.sync_state, booking.last_graph_sync_error),
                             ('scheduled', 'reconciliation', REVIEW_REQUIRED))
            self.assertEqual((booking.graph_event_id, booking.meeting_link, booking.scheduled_date,
                              booking.scheduled_time), original)
            if attempt < 3:
                self.assertLess(job.next_run_at, before + timedelta(minutes=5))
            else:
                self.assertGreaterEqual(job.next_run_at, before + timedelta(hours=4))
                self.assertLessEqual(job.next_run_at, timezone.now() + timedelta(hours=4))
                self.assertIsNone(jobs.run_one(('review-link',)))
        self.assertEqual([c.args[0] for c in self.graph.call_args_list], ['GET', 'POST'] * 3)
        self.assertTrue(all('/translateExchangeIds' in c.args[1]
                            for c in self.graph.call_args_list if c.args[0] == 'POST'))
        jobs.ensure_jobs([('review-link', job.context)], refresh=True)
        self.event['organizer']['emailAddress']['address'] = self.owner
        self.graph.side_effect = [GraphRequestError('moved', status=404),
                                  {'value': [{'sourceId': booking.graph_event_id, 'targetId': self.event['id']}]},
                                  self.event]
        self.assertEqual(jobs.run_one(('review-link',)), 'complete')
        booking.refresh_from_db()
        self.assertEqual(booking.graph_immutable_event_id, self.event['id'])
        self.assertEqual((booking.status, booking.scheduled_time), ('scheduled', original[3]))

    @patch.dict('os.environ', {'LMS_GRAPH_RECONCILE': 'true'})
    def test_missing_legacy_lookup_respects_provider_pause_and_propagates_outages(self):
        from .graph_transport import GraphRequestError

        _, job = self._legacy_booking()
        paused = GraphRequestError('retry later', status=404, retry_after=72000)
        self.graph.side_effect = [paused]
        with self.assertRaises(GraphRequestError) as caught:
            links.refresh_booking(job.context)
        self.assertIs(caught.exception, paused)
        self.graph.assert_called_once()
        outage = GraphRequestError('unavailable', status=503)
        self.graph.side_effect = [GraphRequestError('gone', status=410), outage]
        with self.assertRaises(GraphRequestError) as caught:
            links.refresh_booking(job.context)
        self.assertIs(caught.exception, outage)

    def test_matched_exchange_not_found_is_unresolved_even_on_http_success(self):
        from .graph_transport import UnresolvedOutlookIdentity
        self.graph.return_value = {'value': [{'sourceId': 'legacy', 'errorDetails': {'code': 'NotFound'}}]}
        with self.assertRaises(UnresolvedOutlookIdentity):
            views.translate_outlook_event_id(self.owner, 'legacy', 'restId', 'restImmutableEntryId')

    def test_unrelated_or_temporary_translation_errors_do_not_classify_a_missing_booking(self):
        from .graph_transport import UnresolvedOutlookIdentity
        for value in (None, [{'sourceId': 'other', 'errorDetails': {'code': 'ErrorItemNotFound'}}],
                      [{'sourceId': 'source', 'errorDetails': {'code': 'ErrorServerBusy'}}],
                      [{'sourceId': 'source', 'targetId': target} for target in ('one', 'two')]):
            with self.subTest(value=value):
                self.graph.return_value = {'value': value}
                with self.assertRaises(RuntimeError) as caught:
                    views.translate_outlook_event_id(self.owner, 'source', 'restId', 'restImmutableEntryId')
                self.assertNotIsInstance(caught.exception, UnresolvedOutlookIdentity)

    def test_verified_external_cancellation_releases_only_the_booking(self):
        self.link()
        self.assert_availability_read()
        self.graph.reset_mock()
        self.event['isCancelled'] = True
        with patch.object(views.review_application_instance_lifecycle, 'mark_review_instance_not_scheduled', return_value=True), \
             patch('coach_api.reconciliation_links.for_calendar', return_value=None), \
             patch('coach_api.imported_meeting_ownership.required_for_record', return_value=False):
            links.refresh_booking(CoachingRecordingJob.objects.get().context)
        row = CoachCalendarEvent.objects.get()
        self.assertEqual((row.status, row.review_instance_id, row.scheduled_date), ('not-scheduled', 'review-instance', None))
        self.assertEqual([call.args[0] for call in self.graph.call_args_list], ['GET'])

    def test_different_learner_or_private_meeting_never_creates_a_booking(self):
        self.base['learnerId'] = '8'
        with self.assertRaisesRegex(ValueError, 'unbooked'):
            self.link()
        self.base['learnerId'] = '7'
        self.event['sensitivity'] = 'private'
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            self.link()
        self.assertFalse(CoachCalendarEvent.objects.exists())

    def test_imported_monthly_review_uses_existing_form_and_organizer_event(self):
        self.key = 'imported-review:monthly-test'
        self.base.update(eventKey=self.key, source='mcr', reviewSource='aptem')
        self.event['isOrganizer'] = True
        self.event['organizer']['emailAddress']['address'] = self.owner
        overlay = ImportedReviewInstance.objects.create(event_key=self.key, learner_id=7, owner_email=self.owner,
            source_review_id=100, template_snapshot={'sections': [{'name': 'agenda'}]}, status='not-scheduled')
        source = dict(id='100', aptemReviewId='monthly-test', type='Monthly Coaching Meeting', status='Planned')
        definition = dict(instance={'id': self.key, 'learnerId': 7}, historicalReview=source, readOnly=False)
        with patch.object(views, '_imported_review_definition', return_value=definition):
            self.link()
        overlay.refresh_from_db()
        row = CoachCalendarEvent.objects.get()
        self.assertEqual((row.event_key, row.event_type, overlay.status), (self.key, 'mcr', 'scheduled'))
        self.assertFalse(links.guest_booking(row))
        self.assert_availability_read()

    def test_scheduled_imported_mcm_adopts_existing_invitation_and_preserves_the_draft(self):
        from .automatic_review_sessions import eligible_bookings

        self.key = 'imported-review:scheduled-mcm'
        self.base.update(eventKey=self.key, source='mcr', reviewSource='aptem', status='scheduled',
                         scheduledDate='2099-04-08', scheduledTime='10:00')
        answers = {'agenda:summary': 'Draft saved by the coach'}
        overlay = ImportedReviewInstance.objects.create(event_key=self.key, learner_id=7, owner_email=self.owner,
            source_review_id=100, template_snapshot={'sections': [{'name': 'agenda'}]}, status='scheduled', answers=answers)
        source = dict(id='100', aptemReviewId='scheduled-mcm', type='Monthly Coaching Meeting', status='scheduled')
        definition = dict(instance={'id': self.key, 'learnerId': 7}, historicalReview=source, readOnly=False)

        with patch.object(views, '_imported_review_definition', return_value=definition):
            self.link()
            operation_id = CoachCalendarEvent.objects.get().operation_id
            self.link()

        overlay.refresh_from_db()
        row = CoachCalendarEvent.objects.get()
        self.assertEqual((overlay.status, overlay.answers), ('scheduled', answers))
        self.assertEqual((row.event_key, row.learner_id, row.event_type), (self.key, 7, 'mcr'))
        self.assertEqual((row.graph_event_id, row.graph_immutable_event_id, row.meeting_link),
                         ('regular', self.event['id'], self.event['onlineMeeting']['joinUrl']))
        self.assertEqual((row.scheduled_date, row.scheduled_time, row.duration_minutes), (date(2099, 4, 8), time(10), 60))
        self.assertEqual(row.operation_id, operation_id)
        self.assertTrue(eligible_bookings().filter(pk=row.pk).exists())
        self.assert_availability_read()

    def test_scheduled_imported_mcm_can_link_before_its_form_is_opened(self):
        from learner_api.models import LearnerProfile

        self.key = 'imported-review:scheduled-mcm'
        self.base.update(eventKey=self.key, source='mcr', reviewSource='aptem', status='scheduled')
        source = dict(id='100', aptemReviewId='scheduled-mcm', type='Monthly Coaching Meeting', status='scheduled')
        template = MigratedReviewTemplate.objects.create(scope='GLOBAL', review_family='MCM', name='Monthly Coaching Meeting',
            is_active=True, definition_json={'sections': [{'key': 'agenda', 'title': 'Agenda', 'fields': [
                {'key': 'agenda:summary', 'title': 'Meeting Summary', 'aptemType': 13},
            ]}]})
        LearnerProfile.objects.filter.return_value.values_list.return_value.first.return_value = self.owner
        definition = dict(instance={'id': self.key, 'learnerId': 7}, historicalReview=source,
                          sourceStatus='scheduled', migratedProgrammeKey='id:synthetic-programme')
        with patch.object(views, '_imported_review_definition', side_effect=[
            {**definition, 'canInitialize': True, 'readOnly': True},
            {**definition, 'canInitialize': False, 'readOnly': False},
        ]):
            self.link()

        overlay = ImportedReviewInstance.objects.get(event_key=self.key)
        self.assertEqual((overlay.status, overlay.source_review_id, overlay.migrated_template), ('scheduled', 100, template))
        self.assertEqual(CoachCalendarEvent.objects.get(event_key=self.key).sync_state, 'synced')
        self.assert_availability_read()

    def test_scheduled_link_does_not_replace_an_existing_mcm_reservation(self):
        self.key = 'imported-review:scheduled-mcm'
        self.base.update(eventKey=self.key, source='mcr', reviewSource='aptem', status='scheduled', bookingReserved=True)
        with patch.object(views, '_imported_review_definition') as definition:
            with self.assertRaisesRegex(ValueError, 'unbooked MCM'):
                self.link()
        definition.assert_not_called()
        self.assertFalse(CoachCalendarEvent.objects.exists())

    def test_other_coach_cannot_consume_a_signed_occurrence(self):
        request = RequestFactory().post('/link', {'learnerId': 7, 'reviewKey': self.key,
            'reference': links.calendar_reference(self.context)}, content_type='application/json')
        request.coach_email = 'another-coach@example.invalid'
        self.assertEqual(unwrap(links.link)(request).status_code, 404)
        self.graph.assert_not_called()

    def test_existing_lms_booking_tracks_the_proven_organizer_event_without_adopting_a_new_key(self):
        self.link()
        row = CoachCalendarEvent.objects.get()
        row.idempotency_key, row.graph_organizer_email = 'existing-booking-request', self.owner
        row.save()
        self.event['organizer']['emailAddress']['address'] = self.owner
        request = RequestFactory().get('/outlook', {'start': '2099-04-08', 'end': '2099-04-08'})
        request.coach_email = self.owner
        with patch.object(links, 'load_coach_calendar', return_value=[{**self.event, 'id': row.graph_event_id}]):
            response = unwrap(links.calendar_feed)(request)
        self.assertEqual(json.loads(response.content)['events'][0]['eventKey'], self.key)
        job = CoachingRecordingJob.objects.get(context__existing='immutable')
        self.event.update(start={'dateTime': '2099-04-09T15:00:00Z'}, end={'dateTime': '2099-04-09T16:00:00Z'})
        links.refresh_booking(job.context)
        row.refresh_from_db()
        self.assertEqual((row.scheduled_time, row.idempotency_key), (time(16), 'existing-booking-request'))

    @patch.dict('os.environ', {'LMS_GRAPH_RECONCILE': 'true'})
    def test_stable_outlook_version_can_skip_unchanged_detailed_reads(self):
        from curriculum_api.lecture_notifications import fingerprint
        self.link()
        row = CoachCalendarEvent.objects.get()
        row.idempotency_key, row.graph_organizer_email = 'existing-booking-request', self.owner
        row.save()
        self.event['organizer']['emailAddress']['address'] = self.owner
        self.event['changeKey'] = 'outlook-stamp'
        context = {**CoachingRecordingJob.objects.get().context, 'existing': 'immutable'}
        checked = {}
        self.assertEqual(links.refresh_booking(context, checked=checked), 14400)
        self.assertEqual(checked, {'version': fingerprint('outlook-stamp', row.updated_at.isoformat())})
        self.event['onlineMeeting'] = {'joinUrl': 'https://example.invalid/different'}
        checked.clear()
        self.assertEqual(links.refresh_booking(context, checked=checked), 14400)
        self.assertEqual(checked, {})

    def test_outlook_conflict_preserves_existing_time_and_submitted_answers(self):
        self.link()
        CoachCalendarEvent.objects.update(review_responses={'saved': 'answer'})
        self.event.update(start={'dateTime': '2099-04-09T14:00:00Z'}, end={'dateTime': '2099-04-09T14:30:00Z'})
        links.refresh_booking(CoachingRecordingJob.objects.get().context)
        row = CoachCalendarEvent.objects.get()
        self.assertEqual((row.scheduled_time, row.sync_state, row.review_responses), (time(10), 'reconciliation', {'saved': 'answer'}))

    def test_inviting_a_different_caseload_learner_requires_manual_review(self):
        self.link()
        self.event['attendees'] = [{'emailAddress': {'address': 'other-learner@example.invalid'}}]
        from learner_api.models import LearnerProfile
        lookup = LearnerProfile.objects.using.return_value.filter.return_value.annotate.return_value
        lookup.filter.return_value.exists.return_value = True
        links.refresh_booking(CoachingRecordingJob.objects.get().context)
        row = CoachCalendarEvent.objects.get()
        self.assertEqual((row.learner_id, row.sync_state), (7, 'reconciliation'))

    def test_feed_shows_private_and_subminute_events_without_exposing_private_details(self):
        private = {**self.event, 'sensitivity': 'private', 'start': {'dateTime': '2099-04-08T09:00:30Z'}}
        request = RequestFactory().get('/outlook', {'start': '2099-04-08', 'end': '2099-04-08'})
        request.coach_email = self.owner
        with patch.object(links, 'load_coach_calendar', return_value=[self.event, private]):
            response = unwrap(links.calendar_feed)(request)
        public, hidden = json.loads(response.content)['events']
        self.assertTrue(public['reference'])
        self.assertEqual((hidden['title'], hidden['reference'], hidden['meetingLink']), ('Busy', None, ''))

    def test_feed_keeps_appointments_visible_without_the_evidence_table(self):
        with connections['default'].schema_editor() as editor:
            editor.delete_model(ReviewMeetingEvidenceLink)
        request = RequestFactory().get('/outlook', {'start': '2099-04-08', 'end': '2099-04-08'})
        request.coach_email = self.owner
        request.coach_view_as = True
        with patch.object(links, 'load_coach_calendar', return_value=[self.event]), transaction.atomic():
            with self.assertLogs(links.log, level='WARNING'):
                response = unwrap(links.calendar_feed)(request)
        self.assertEqual(response.status_code, 200)
        result = json.loads(response.content)
        self.assertFalse(result['evidenceLinksAvailable'])
        appointment, = result['events']
        self.assertEqual(appointment['id'], self.event['id'])
        self.assertIsNone(appointment['reference'])
        self.assertFalse(appointment['bookingLinkAllowed'])

    def test_feed_classifies_catchups_without_linking_a_learner_or_matching_staff_meetings(self):
        from learner_api.models import LearnerProfile
        def event(key, subject, address, sensitivity='normal'):
            return {**self.event, 'id': key, 'iCalUId': key, 'subject': subject, 'sensitivity': sensitivity,
                    'attendees': [{'emailAddress': {'address': address}}]}
        events = [
            event('learner', 'Catch-up session', self.profile.email.upper()),
            event('staff', 'Team catch-up', 'staff@example.invalid'),
            event('private', 'Learner catch-up', self.profile.email, 'private'),
            event('admin', '4-PR report preparation', self.profile.email),
            event('pr', 'Progress Review Meeting', self.profile.email),
            event('support', 'Learner support session', self.profile.email),
        ]
        roster = LearnerProfile.objects.using.return_value.filter.return_value.annotate.return_value.filter.return_value
        roster.values_list.return_value = [self.profile.email]
        request = RequestFactory().get('/outlook', {'start': '2099-04-08', 'end': '2099-04-08'})
        request.coach_email = self.owner
        with patch.object(links, 'load_coach_calendar', return_value=events):
            result = json.loads(unwrap(links.calendar_feed)(request).content)['events']
        self.assertEqual([row['category'] for row in result], ['CATCH_UP', 'OTHER', 'OTHER', 'OTHER', 'PR', 'SUPPORT'])
        self.assertTrue(all(row['eventKey'] is None for row in result))
        LearnerProfile.objects.using.return_value.filter.assert_called_with(coach_email__iexact=self.owner, lifecycle_status='active')
        roster.values_list.assert_called_once()
        self.assertFalse(CoachCalendarEvent.objects.exists())

    def test_matched_booking_supplies_its_type_even_if_outlook_has_a_different_title(self):
        self.link()
        booking = CoachCalendarEvent.objects.get()
        CoachCalendarEvent.objects.update(event_type='catch-up')
        request = RequestFactory().get('/outlook', {'start': '2099-04-08', 'end': '2099-04-08'})
        request.coach_email = self.owner
        with patch.object(links, 'load_coach_calendar', return_value=[{**self.event, 'id': booking.graph_event_id}]):
            row, = json.loads(unwrap(links.calendar_feed)(request).content)['events']
        self.assertEqual((row['eventKey'], row['category']), (self.key, 'CATCH_UP'))


class ConnectedCalendarOccurrenceTests(TestCase):
    def setUp(self):
        from learner_api import calendar_connections as calendars
        self.calendars = calendars
        self.cursor = self.enterContext(patch.object(calendars, '_db')).return_value.cursor.return_value.__enter__.return_value
        self.row = self.enterContext(patch.object(calendars, '_row'))
        self.enterContext(patch.object(calendars, '_refresh_token', return_value='synthetic'))
        self.cache = self.enterContext(patch.object(calendars, '_sync_connection_busy'))
        self.addCleanup(self.cache.assert_not_called)

    def conflicts(self, provider):
        self.cursor.fetchall.return_value = [(provider,)]
        self.row.return_value = {'provider': provider}
        return self.calendars.booking_conflicts('commercial', 42, date(2099, 4, 8), time(10), 60,
                                                outlook_uid='selected')

    def test_microsoft_ignores_own_invitation_and_preserves_a_second_meeting_at_the_same_time(self):
        own = dict(start={'dateTime': '2099-04-08T09:00:00'}, end={'dateTime': '2099-04-08T10:00:00'},
                   showAs='busy', iCalUId='selected')
        with patch.object(self.calendars.httpx, 'get') as get:
            get.return_value.json.return_value = {'value': [own]}
            self.assertFalse(self.conflicts('microsoft'))
            second_page = 'https://graph.microsoft.com/v1.0/me/calendarView?$skip=1'
            get.return_value.json.side_effect = [
                {'value': [own], '@odata.nextLink': second_page},
                {'value': [{**own, 'iCalUId': 'other'}]},
            ]
            self.assertTrue(self.conflicts('microsoft'))
            self.assertEqual(get.call_args.args, (second_page,))

    def test_google_aggregate_conflict_and_unverified_availability_do_not_release_a_slot(self):
        with patch.object(self.calendars.httpx, 'post') as post:
            post.return_value.json.return_value = {'calendars': {'primary': {'busy': [
                {'start': '2099-04-08T09:00:00Z', 'end': '2099-04-08T10:00:00Z'}]}}}
            self.assertTrue(self.conflicts('google'))
            post.return_value.json.return_value = {'calendars': {'primary': {'errors': [{}]}}}
            with self.assertRaisesRegex(RuntimeError, 'Could not verify'):
                self.conflicts('google')

    def test_calendar_feed_excludes_only_the_selected_occurrence(self):
        event = 'BEGIN:VEVENT\nUID:selected\nDTSTART:20990408T090000Z\nDTEND:20990408T100000Z\nEND:VEVENT\n'
        start = self.calendars._as_utc('2099-04-08T09:00:00Z')
        end = self.calendars._as_utc('2099-04-08T10:00:00Z')
        options = dict(outlook_uid='selected', occurrence_start=start, occurrence_end=end)
        self.assertEqual(self.calendars._ics_busy(event, **options), [])
        self.assertEqual(len(self.calendars._ics_busy(event + event.replace('selected', 'other'), **options)), 1)
        with self.assertRaisesRegex(ValueError, 'verify'):
            self.calendars._ics_busy(event.replace('UID:selected', 'UID:selected\nRRULE:FREQ=WEEKLY'), **options)
