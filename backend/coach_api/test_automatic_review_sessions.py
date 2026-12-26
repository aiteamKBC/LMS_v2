"""Exercise the real background queue and review scoping with synthetic providers."""
from copy import deepcopy
from datetime import datetime, time, timedelta, timezone
from inspect import unwrap
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from django.conf import settings
from django.db import connections
from django.test import RequestFactory
from django.utils import timezone as clock

from . import automatic_review_sessions as sessions, recordings_jobs as jobs, views
from learner_api.models import PlacementCoach, LearnerProfile, PlacementProgramme, PlacementCohort, PlacementGroup
from .models import CoachCalendarEvent, CoachingRecordingJob, ImportedReviewInstance, MigratedReviewTemplate


NOW = datetime(2026, 12, 16, 10, 20, tzinfo=timezone.utc)
OWNER = 'coach@example.invalid'
MEETING = 'synthetic-online-meeting'
TEXT = 'The learner will bring two examples next month.'
TRANSCRIPT = {'artifact_type': 'transcript', 'graph_artifact_id': 'transcript',
              'created_datetime': NOW.replace(hour=9, minute=1).isoformat(),
              'end_datetime': NOW.replace(hour=9, minute=58).isoformat(), 'metadata': {'meetingId': MEETING},
              'transcript_text': TEXT, 'transcript_vtt': 'WEBVTT'}
RECORDING = {'artifact_type': 'recording', 'graph_artifact_id': 'recording', 'metadata': {'meetingId': MEETING}}
REPORT = {'id': 'report', 'meetingId': MEETING, 'meetingStartDateTime': NOW.replace(hour=9, minute=0).isoformat(),
          'meetingEndDateTime': NOW.replace(hour=10, minute=0).isoformat(), 'records': [], 'totalParticipantCount': 0}


class AutomaticReviewSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert settings.COACH_TEST_MODE
        assert all(config['ENGINE'] == 'django.db.backends.sqlite3' for config in settings.DATABASES.values())
        cls.alias = 'automatic_review_memory'
        config = deepcopy(connections['default'].settings_dict)
        config['NAME'] = ':memory:'
        connections.databases[cls.alias] = config
        cls.addClassCleanup(connections.databases.pop, cls.alias)
        cls.addClassCleanup(connections[cls.alias].close)
        assert connections[cls.alias].settings_dict['NAME'] == ':memory:'
        models = (PlacementProgramme, PlacementCohort, PlacementGroup, PlacementCoach, LearnerProfile, CoachCalendarEvent, CoachingRecordingJob, MigratedReviewTemplate, ImportedReviewInstance)
        for model in models:
            original_table = model._meta.db_table
            cls.addClassCleanup(setattr, model._meta, 'db_table', original_table)
            model._meta.db_table = f'automatic_review_test_{model._meta.model_name}'
            for field in model._meta.local_fields:
                if field.is_relation and hasattr(field, 'db_constraint'):
                    cls.addClassCleanup(setattr, field, 'db_constraint', field.db_constraint)
                    field.db_constraint = False
        for name in ('review_template_id', 'review_instance_id'):
            field = CoachCalendarEvent._meta.get_field(name)
            cls.addClassCleanup(setattr, field, 'null', field.null)
            field.null = True
        with connections[cls.alias].schema_editor() as editor:
            for model in models:
                editor.create_model(model)

    def setUp(self):
        self.now = self.enterContext(patch.object(clock, 'now', return_value=NOW))
        self.enterContext(clock.override('Europe/London'))
        self.enterContext(patch('socket.socket', side_effect=AssertionError('Live network is forbidden')))
        self.enterContext(patch.object(jobs.router, 'db_for_read', return_value=self.alias))
        self.enterContext(patch.object(jobs.router, 'db_for_write', return_value=self.alias))
        self.enterContext(patch.object(jobs, 'start_workers'))
        self.enterContext(patch('coach_api.recordings_api._coaches', return_value=[{'email': OWNER}]))
        self.enterContext(patch('coach_api.review_rescheduling.previous_bookings', return_value=[]))
        for model in (CoachCalendarEvent, CoachingRecordingJob, ImportedReviewInstance):
            model.objects.all()._raw_delete(self.alias)
        PlacementCoach.objects.get_or_create(pk='automatic-coach', defaults={'name': 'Synthetic coach', 'email': OWNER, 'status': 'active'})
        if not LearnerProfile.objects.filter(pk=101).exists():
            LearnerProfile._base_manager.bulk_create([LearnerProfile(pk=101, full_name='Synthetic learner', email='learner@example.invalid', enrolment_id=1001, coach_id='automatic-coach', learner_type='apprenticeship', lifecycle_status='active')])
        self.record = self.make_booking(event_key='imported-review:synthetic')
        self.overlay = ImportedReviewInstance.objects.create(
            event_key=self.record.event_key, owner_email=OWNER, learner_id=101, source_review_id=102,
            status='awaiting-signature', template_snapshot={'sections': ['synthetic template']},
            answers={'summary': 'Coach-written summary', 'signedAnswer': 'Saved answer'},
            meeting_intelligence={'signedContent': {'summary': 'Coach-written summary'}},
        )
        self.source = self.enterContext(patch.object(sessions, 'imported_context', return_value={
            'reviewKey': self.record.event_key, 'family': 'PR', 'overlayId': self.overlay.pk,
        }))
        self.saved = {'storage': {'stored': True}, 'artifacts': [], 'attendanceReports': []}
        self.enterContext(patch.object(views, 'stored_coach_meeting_snapshot', side_effect=lambda *a, **kw: deepcopy(self.saved)))
        self.enterContext(patch.object(views, 'stored_coach_meeting_transcript_for_summary', side_effect=self.read_transcript))
        self.persist = self.enterContext(patch.object(views, 'persist_coach_meeting_snapshots', side_effect=self.save_evidence))
        self.graph = self.enterContext(patch.object(sessions, 'fetch_verified_review_resources'))
        self.ai = self.enterContext(patch.object(views, 'openai_meeting_summary',
            return_value=({'title': 'Synthetic meeting', 'overview': TEXT}, 'synthetic-model')))

    def make_booking(self, **changes):
        return CoachCalendarEvent.objects.create(**{
            'owner_email': OWNER, 'learner_id': 101, 'event_type': 'progress-review',
            'status': 'awaiting-signature', 'sync_state': 'synced', 'scheduled_date': NOW.date(),
            'scheduled_time': time(9), 'duration_minutes': 60, 'target_date': NOW.date(),
            'meeting_link': 'https://teams.example.invalid/meeting', 'graph_event_id': 'synthetic-event',
            **changes,
        })

    def provide(self, *artifacts, reports=(), complete=True):
        snapshot = {'artifacts': list(artifacts), 'attendanceReports': list(reports),
                    'attendance': {'expectedAttendees': []}, 'transcriptCollectionComplete': complete}
        self.graph.side_effect = lambda *a, **kw: (deepcopy(snapshot), None, 200, SimpleNamespace(online_meeting_id=MEETING))

    def save_evidence(self, record, *, artifacts, attendance_reports, attendance_tracker, **options):
        self.assertTrue(options['calendar_locked'])
        merged = {row['graph_artifact_id']: row for row in [*self.saved['artifacts'], *artifacts]}
        self.saved.update(artifacts=list(merged.values()), attendanceReports=attendance_reports,
                          attendanceTracker=attendance_tracker)
        return {'stored': True}

    def read_transcript(self, record, *, artifact_ids):
        rows = [(row['graph_artifact_id'], row['transcript_text']) for row in self.saved['artifacts']
                if row['graph_artifact_id'] in artifact_ids and row.get('transcript_text')]
        return views.combine_coach_meeting_transcript_rows(rows)

    def tick(self):
        self.assertEqual(jobs.run_one((sessions.KIND,)), 'complete')
        return CoachingRecordingJob.objects.get(kind=sessions.KIND)

    def test_discovery_coalesces_current_booking_and_omits_non_reviews_and_out_of_window(self):
        self.make_booking(event_key='catch-up', event_type='catch-up')
        self.make_booking(event_key='future', scheduled_time=time(11))
        self.make_booking(event_key='cancelled', status='not-scheduled')
        self.make_booking(event_key='old', scheduled_date=NOW.date() - timedelta(days=2))
        self.make_booking(event_key='not-synced', sync_state='pending')
        sessions.register_due_reviews()
        sessions.register_due_reviews()
        self.assertEqual(list(CoachingRecordingJob.objects.values_list('context', flat=True)),
                         [sessions.job_context(self.record)])
        self.graph.assert_not_called()

    @patch.dict('os.environ', {'LMS_GRAPH_RECONCILE': 'true'})
    def test_defer_until_end_and_wake_only_exact_occurrence_on_early_call_end(self):
        from . import review_events
        from .recordings_calendar_media import calendar_context
        record = self.make_booking(event_key='early', scheduled_time=time(10), graph_event_id='early-event')
        sessions.register_due_reviews()
        session = CoachingRecordingJob.objects.get(context__calendarId=record.pk)
        start, end = sessions.booking_window(record)
        self.assertEqual(session.next_run_at, end + timedelta(minutes=1))
        self.graph.assert_not_called()
        ctx = calendar_context(OWNER, record.graph_event_id, start, end)
        other = {**ctx, 'event': 'other'}
        jobs.ensure_jobs([('evidence', ctx), ('evidence', other)], background=True,
                         due=lambda _: end + timedelta(minutes=1))
        self.assertEqual(review_events._wake(review_events.binding(record), NOW), 'queued')
        session.refresh_from_db()
        self.assertEqual(session.next_run_at, NOW)
        self.assertEqual(CoachingRecordingJob.objects.get(pk=jobs.job_key('evidence', ctx)).next_run_at, NOW)
        self.assertGreater(CoachingRecordingJob.objects.get(pk=jobs.job_key('evidence', other)).next_run_at, NOW)
        self.assertEqual(sessions.retry_seconds(NOW - timedelta(hours=1), NOW), 14400)
        self.assertIsNone(sessions.retry_seconds(NOW - timedelta(days=1), NOW))

    def test_late_transcript_generates_one_draft_and_keeps_signed_and_written_values(self):
        self.provide(RECORDING, reports=[REPORT])
        sessions.register_due_reviews()
        pending = self.tick()
        self.assertEqual(pending.result['resources']['attendanceStatus'], 'available')
        self.assertEqual(pending.result['resources']['recordingStatus'], 'available')
        self.ai.assert_not_called()

        self.now.return_value = pending.next_run_at
        self.provide(TRANSCRIPT)
        ready = self.tick()
        self.assertEqual(ready.result['resources']['transcriptStatus'], 'available')
        self.assertEqual(ready.result['resources']['attendanceStatus'], 'available')
        self.assertEqual(ready.result['resources']['recordingStatus'], 'available')
        self.assertIn(TEXT, ready.result['draft']['text'])
        self.assertEqual(self.ai.call_args.args[1], TEXT)

        self.now.return_value = ready.next_run_at
        self.provide({**TRANSCRIPT, 'transcript_text': '', 'transcript_fetch_error': 'Content is pending'})
        self.tick()
        self.ai.assert_called_once()
        session = sessions.session_for_coach(self.record, self.record.event_key)
        self.assertIn(TEXT, session['draft']['text'])
        self.assertNotIn('version', session['draft'])
        self.assertIsNone(sessions.session_for_coach(self.record, 'imported-review:different'))
        current = ImportedReviewInstance.objects.get(pk=self.overlay.pk)
        self.assertEqual((current.answers, current.meeting_intelligence, current.updated_at, current.status),
                         (self.overlay.answers, self.overlay.meeting_intelligence, self.overlay.updated_at, self.overlay.status))

    def test_subscribe_only_to_verified_booking_and_same_tenant(self):
        from . import review_events
        target = SimpleNamespace(booking_fingerprint=review_events.booking_fingerprint(self.record),
            online_meeting_id=MEETING, tenant_id='tenant')
        def resolve(record, identity_out, **kwargs):
            identity_out['target'] = target
            return 'verified', None
        with patch('coach_api.actual_session_resolution.review_meeting_target', side_effect=resolve), \
                patch.object(views, 'get_graph_settings', return_value={'tenant_id':'tenant'}), \
                patch.object(review_events, '_rebind') as rebind, \
                patch.object(review_events, '_sync') as sync:
            self.assertEqual(review_events._subscribe(None, self.record, 'callback', NOW), 'watching')
            self.assertEqual([c.args[4] for c in sync.call_args_list], ['transcripts', 'recordings'])
            target.tenant_id = 'other'
            self.assertEqual(review_events._subscribe(None, self.record, 'callback', NOW), 'unverified')
            self.assertEqual(sync.call_count, 2)
            rebind.assert_called_once_with(None, MEETING, review_events.binding(self.record))

    @patch.dict('os.environ', {'LMS_GRAPH_CALL_EVENTS': 'true'})
    def test_verified_call_subscription_continues_when_an_artifact_subscription_fails(self):
        from . import review_events
        target = SimpleNamespace(booking_fingerprint=review_events.booking_fingerprint(self.record),
                                 online_meeting_id=MEETING, tenant_id='tenant',
                                 join_url='https://teams.microsoft.com/meet/synthetic')

        def resolve(record, identity_out, **kwargs):
            identity_out['target'] = target
            return 'verified', None

        with patch('coach_api.actual_session_resolution.review_meeting_target', side_effect=resolve), \
                patch.object(views, 'get_graph_settings', return_value={'tenant_id': 'tenant'}), \
                patch.object(review_events, '_rebind'), \
                patch.object(review_events, '_sync', side_effect=[TimeoutError, None]) as artifacts, \
                patch('curriculum_api.graph_watches.watch_call') as calls:
            self.assertEqual(review_events._subscribe(None, self.record, 'callback', NOW), 'retry')
            self.assertEqual(artifacts.call_count, 2)
            self.assertEqual(calls.call_args.args[2:4], (review_events.binding(self.record), target.join_url))

    @patch.dict('os.environ', LMS_GRAPH_CALL_EVENTS='true', LMS_GRAPH_RECONCILE='true')
    def test_watch_schedule_preserves_shorter_artifact_retry_when_calls_are_blocked(self):
        from curriculum_api.watch_health import WatchDeferred, WatchSchedule
        from . import review_events
        from .graph_transport import GraphRequestError
        target = SimpleNamespace(booking_fingerprint=review_events.booking_fingerprint(self.record),
                                 online_meeting_id=MEETING, tenant_id='tenant',
                                 join_url='https://teams.microsoft.com/meet/synthetic')

        def resolve(record, identity_out, **kwargs):
            identity_out['target'] = target
            return 'verified', None

        with patch('coach_api.actual_session_resolution.review_meeting_target', side_effect=resolve), \
                patch.object(views, 'get_graph_settings', return_value={'tenant_id': 'tenant'}), \
                patch.object(review_events, '_rebind'), patch.object(review_events, '_sync') as artifacts, \
                patch('curriculum_api.graph_watches.watch_call', side_effect=GraphRequestError('denied', status=403)):
            for error, seconds in ((None, 14400), (TimeoutError(), 900),
                                   (GraphRequestError('slow', status=429, retry_after=7300), 7300),
                                   (WatchDeferred(NOW+timedelta(seconds=601)), 601)):
                with self.subTest(seconds=seconds):
                    schedule = WatchSchedule(NOW)
                    artifacts.side_effect = [None, error]
                    status = review_events._subscribe(None, self.record, 'callback', NOW, schedule=schedule)
                    self.assertEqual((status, schedule.seconds), ('retry', seconds))

    def test_wake_handles_replaced_booking_and_busy_claim_without_erasing_result(self):
        from . import review_events
        key = review_events.binding(self.record)
        self.assertEqual(review_events._wake(key, NOW), 'queued')
        job = CoachingRecordingJob.objects.get(kind=sessions.KIND)
        job.state, job.result = 'running', {'draft': {'text': 'Existing'}}
        job.save()
        self.assertIsNone(review_events._wake(key, NOW))
        job.refresh_from_db()
        self.assertEqual(job.state, 'running')
        self.assertEqual(job.result['draft']['text'], 'Existing')
        CoachCalendarEvent.objects.filter(pk=self.record.pk).update(graph_event_id='new-event')
        self.assertEqual(review_events._wake(key, NOW), 'replaced')
        self.assertEqual(review_events._wake('review:bad', NOW), 'invalid')
        self.assertEqual(CoachingRecordingJob.objects.count(), 1)

    def test_draft_changes_with_new_transcript_without_ending_call_or_writing_signatures(self):
        self.provide(TRANSCRIPT)
        sessions.register_due_reviews()
        first = self.tick()
        self.assertIn('draft', first.result)
        self.assertEqual(first.result['resources']['meetingEndStatus'], 'pending')
        self.now.return_value = first.next_run_at
        self.provide({**TRANSCRIPT, 'transcript_text': TEXT + ' Additional point.'})
        second = self.tick()
        self.assertNotEqual(first.result['draft']['version'], second.result['draft']['version'])
        self.assertEqual(self.ai.call_count, 2)
        current = ImportedReviewInstance.objects.get(pk=self.overlay.pk)
        self.assertEqual(current.meeting_intelligence, self.overlay.meeting_intelligence)
        self.assertEqual(current.answers, self.overlay.answers)

    def test_verified_saved_captions_and_wrong_meeting(self):
        from . import review_captions as captions
        from .migrated_session_scope import booking_window
        self.provide(RECORDING, reports=[REPORT])
        sessions.register_due_reviews()
        self.tick()
        context = captions.calendar_context(OWNER, self.record.graph_event_id, *booking_window(self.record))
        marker = dict(importId='one', videoId='video', libraryId='lib', state='ready')
        job = CoachingRecordingJob.objects.create(kind='evidence', key=jobs.job_key('evidence', context),
            owner_email=OWNER, context=context, result={'base': 'users/example/onlineMeetings/' + MEETING,
                'artifacts': [dict(graph_artifact_id='recording', lmsBunnyRecording=marker)]})
        scope = dict(graph_artifact_id='recording', context=context, microsoft_base=job.result['base'],
                     microsoft_captions_vtt='WEBVTT\n\n00:00:00.000 --> 00:00:04.000\nThe next step.')
        asset = SimpleNamespace(pk='one', scope=scope, video_id='video', library_id='lib')
        with patch.object(captions.CurriculumVideoImport.objects, 'filter', return_value=[asset]):
            self.assertIn('The next step', captions.recover(self.record, self.saved)['text'])
            scope['microsoft_base'] = 'users/example/onlineMeetings/other'
            self.assertIsNone(captions.recover(self.record, self.saved))
            self.assertIsNone(captions.recover(self.record, {**self.saved, 'partial': True}))

    def test_unverified_transcripts_never_go_to_ai(self):
        self.provide({**TRANSCRIPT, 'metadata': {'meetingId': 'other-meeting'}})
        sessions.register_due_reviews()
        result = self.tick().result
        self.assertNotIn('draft', result)
        self.ai.assert_not_called()
        self.assertEqual(self.saved['artifacts'], [])

    def test_imported_review_can_sync_before_its_form_is_initialized(self):
        ImportedReviewInstance.objects.all()._raw_delete(self.alias)
        self.source.return_value['overlayId'] = None
        self.provide(TRANSCRIPT)
        sessions.register_due_reviews()
        self.assertIn('draft', self.tick().result)
        self.assertEqual(ImportedReviewInstance.objects.count(), 0)

    def test_personal_support_booking_is_excluded_before_reading_teams(self):
        self.source.return_value['family'] = 'PSP'
        sessions.register_due_reviews()
        self.assertIsNone(self.tick().next_run_at)
        self.graph.assert_not_called()

    def test_reschedule_during_generation_discards_draft_for_replaced_booking(self):
        self.provide(TRANSCRIPT)
        sessions.register_due_reviews()

        def reschedule(*args, **kwargs):
            CoachCalendarEvent.objects.filter(pk=self.record.pk).update(scheduled_time=time(11))
            return {'title': 'Draft from previous appointment'}, 'synthetic-model'

        self.ai.side_effect = reschedule
        self.assertEqual(self.tick().result, {})
        self.record.refresh_from_db()
        self.assertNotIn('draft', sessions.session_for_coach(self.record, self.record.event_key))

    def test_native_mcm_uses_the_linked_review_and_keeps_evidence_on_summary_failure(self):
        CoachCalendarEvent.objects.filter(pk=self.record.pk).update(
            event_key='review:mcm', event_type='mcr', review_template_id='mcm-template', review_instance_id='mcm-instance')
        self.source.return_value = None
        self.enterContext(patch('curriculum_api.review_management.infrastructure.instance_rows.get_review_instance', return_value={
            'id': 'mcm-instance', 'learner_id': 101, 'coach_email': OWNER, 'calendar_event_id': self.record.pk,
            'review_template_id': 'mcm-template', 'definition_snapshot': {'reviewTypeCode': 'mcm'},
        }))
        self.provide(TRANSCRIPT, RECORDING, reports=[REPORT])
        self.ai.side_effect = RuntimeError('Synthetic generation failure')
        sessions.register_due_reviews()
        failed = self.tick()
        self.assertTrue(failed.result['generationFailed'])
        self.assertEqual(failed.result['resources']['transcriptStatus'], 'available')
        self.assertTrue(self.graph.call_args.kwargs['native'])

        self.now.return_value = failed.next_run_at
        self.ai.side_effect = None
        self.assertIn('draft', self.tick().result)

    def test_read_endpoint_checks_review_owner_before_reading_the_draft(self):
        self.provide(TRANSCRIPT)
        sessions.register_due_reviews()
        self.tick()
        self.enterContext(patch('coach_api.migrated_completion_views._coach_review', return_value=(OWNER, {'migratedForm': True})))
        self.enterContext(patch.object(views, '_owned_migrated_overlay', return_value=self.overlay))
        self.enterContext(patch('coach_api.review_sources.booking_for_overlay', return_value=self.record))
        request = RequestFactory().get('/unused')
        request.coach_email = 'another-coach@example.invalid'
        read = unwrap(views.coach_automatic_review_session)
        response = read(request, self.record.event_key)
        self.assertIsNone(json.loads(response.content)['session'])
        request.coach_email = OWNER
        response = read(request, self.record.event_key)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertIn(TEXT, json.loads(response.content)['session']['draft']['text'])
        self.ai.assert_called_once()
