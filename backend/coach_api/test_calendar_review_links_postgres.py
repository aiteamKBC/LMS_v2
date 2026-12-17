"""Real FK/ORM and canonical reservation coverage on a disposable PostgreSQL DB.

Run via scripts/validate_calendar_review_links_postgres.py. External calendar
availability, source identity and definition rendering are synthetic adapters;
calendar INSERT/UPDATE, instance creation, linkage and lifecycle are real SQL.
"""
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
from datetime import date, time
from inspect import unwrap
import json
from types import SimpleNamespace
from threading import Barrier
from unittest import TestCase
from unittest.mock import Mock, patch

from django.conf import settings
from django.db import IntegrityError, connection, connections, transaction
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext

from .models import CoachCalendarEvent


class CalendarReviewLinksPostgresTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        config = connection.settings_dict
        if not (getattr(settings, 'MCM_LINKAGE_TEST', False)
                and config['HOST'] == '127.0.0.1' and config['NAME'] == 'lms_mcm_fk_test'):
            raise RuntimeError('Use the verified disposable PostgreSQL runner.')

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(transaction.atomic())
        self.stack.callback(transaction.set_rollback, True)

    def create(self, **values):
        defaults = dict(event_key='review:248:REV-SYNTHETIC:2', owner_coach_id='coach-synthetic',
            learner_profile_id=248, target_date=date(2026, 9, 1), event_type='mcr', sequence=2)
        defaults.update(values)
        return CoachCalendarEvent.objects.create(**defaults)

    def prepare_engine(self):
        from . import views
        # These adapters do not replace persistence or review linkage/lifecycle.
        for name in ('ensure_learner_calendar_available', 'ensure_coach_booking_available'):
            self.stack.enter_context(patch.object(views, name))
        self.stack.enter_context(patch('coach_api.review_sources.require_native_review_creation'))
        self.stack.enter_context(patch('coach_api.reconciliation_links.for_native', return_value=None))
        self.stack.enter_context(patch('coach_api.reconciliation_links.for_calendar', return_value=None))
        self.stack.enter_context(patch(
            'curriculum_api.catalogue.infrastructure.catalogue_sources.get_holiday_rows_safe', return_value=[]))
        self.stack.enter_context(patch(
            'curriculum_api.review_management.application.instance_creation.build_definition_snapshot',
            return_value={'name': 'Synthetic coaching', 'sections': []}))
        return views

    def reserve(self, row):
        views = self.prepare_engine()
        row.review_template_id = 'REV-SYNTHETIC'
        row.occurrence_number = 2
        row.scheduled_date = date(2026, 12, 17)
        row.scheduled_time = time(15)
        row.duration_minutes = 45
        row.status = 'scheduled'
        return views.persist_calendar_sync_reservation(row, review_event={'reviewTemplateId': 'REV-SYNTHETIC'})

    def test_absent_links_insert_as_null_for_native_and_direct_events(self):
        for number, source in enumerate(('mcr', 'catch-up', 'progress-review', 'review')):
            with self.subTest(source=source):
                row = self.create(event_key=f'synthetic-{number}', event_type=source)
                row.refresh_from_db()
                self.assertIsNone(row.review_instance_id)
                self.assertIsNone(row.review_template_id)

    def test_native_booking_creates_real_instance_and_preserves_it_on_retry(self):
        row = self.reserve(self.create())
        first_instance = row.review_instance_id
        self.assertTrue(first_instance)
        with connection.cursor() as cursor:
            cursor.execute('SELECT calendar_event_id, learner_id, status FROM curriculum.review_instances WHERE id=%s', [first_instance])
            self.assertEqual(cursor.fetchone(), (row.pk, 248, 'scheduled'))
        row = self.reserve(row)
        row.refresh_from_db()
        self.assertEqual(row.review_instance_id, first_instance)
        self.assertEqual(row.status, 'scheduled')
        self.assertEqual(row.scheduled_time, time(15))
        self.assertEqual(row.duration_minutes, 45)
        with connection.cursor() as cursor:
            cursor.execute('SELECT count(*) FROM curriculum.review_instances')
            self.assertEqual(cursor.fetchone()[0], 1)

    def test_nonexistent_instance_and_template_are_still_rejected_by_fk(self):
        for field in ('review_instance_id', 'review_template_id'):
            with self.subTest(field=field), self.assertRaises(IntegrityError), transaction.atomic():
                self.create(**{field: 'DOES-NOT-EXIST'})

    def test_concurrent_first_requests_keep_one_calendar_identity(self):
        barrier = Barrier(2)
        event_key = 'review:248:REV-SYNTHETIC:concurrent'

        def create():
            try:
                barrier.wait(timeout=10)
                row, created = CoachCalendarEvent.objects.get_or_create(event_key=event_key, defaults={
                    'owner_coach_id': 'coach-synthetic', 'learner_profile_id': 248,
                    'target_date': date(2026, 9, 1), 'event_type': 'mcr'})
                return row.pk, created, row.review_instance_id, row.review_template_id
            finally:
                connections.close_all()

        def cleanup():
            try:
                with connection.cursor() as cursor:
                    cursor.execute('DELETE FROM "Learner".coach_calendar_event WHERE event_key=%s', [event_key])
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            try:
                futures = [executor.submit(create) for _ in range(2)]
                results = [future.result(timeout=20) for future in futures]
                self.assertEqual(results[0][0], results[1][0])
                self.assertEqual(sum(result[1] for result in results), 1)
                self.assertTrue(all(result[2:] == (None, None) for result in results))
            finally:
                executor.submit(cleanup).result(timeout=20)

    def test_partial_update_preserves_link_owner_and_existing_meeting(self):
        row = self.reserve(self.create(graph_event_id='synthetic-graph-id', meeting_link='https://example.invalid/meeting'))
        instance = row.review_instance_id
        row = CoachCalendarEvent.objects.only('id', 'owner_coach_id', 'notes').get(pk=row.pk)
        row.notes = 'Updated synthetic note'
        row.save(update_fields=['notes'])
        row.refresh_from_db()
        self.assertEqual(row.review_instance_id, instance)
        self.assertEqual(row.review_template_id, 'REV-SYNTHETIC')
        self.assertEqual(row.owner_coach_id, 'coach-synthetic')
        self.assertEqual(row.graph_event_id, 'synthetic-graph-id')
        self.assertEqual(row.meeting_link, 'https://example.invalid/meeting')

    def test_audit_snapshot_preserves_identity_without_deferred_identity_queries(self):
        with patch('system_audit.writes.record_table_rows') as audit, CaptureQueriesContext(connection) as queries:
            self.create()
        snapshot = audit.call_args.args[1][0]
        self.assertEqual(snapshot['learner_id'], 248)
        self.assertEqual(snapshot['learner_name'], 'Synthetic learner')
        self.assertEqual(snapshot['learner_email'], 'learner@example.invalid')
        self.assertEqual(snapshot['owner_email'], 'canonical@example.invalid')
        self.assertEqual(snapshot['owner_name'], 'Synthetic coach')
        # The one post-save snapshot projects names/emails from canonical FKs.
        identity_reads = [row['sql'] for row in queries if row['sql'].startswith('SELECT')
            and ('FROM "Learner"."learners" WHERE' in row['sql']
                 or 'FROM "curriculum"."coaches" WHERE' in row['sql'])]
        self.assertEqual(identity_reads, [])

    def test_completed_review_is_not_regressed(self):
        from .views import LearnerCalendarConflict
        row = self.reserve(self.create())
        row.status = 'completed'
        row.save(update_fields=['status'])
        with self.assertRaises(LearnerCalendarConflict):
            self.reserve(row)

    def test_learner_endpoint_persists_booking_and_replay_with_real_review_links(self):
        from learner_api import calendar
        coach = self.prepare_engine()
        source = SimpleNamespace(pk=101, username='Synthetic learner', email='learner@example.invalid',
            coach_email='snapshot@example.invalid', coach_name='Snapshot coach', aptem_id=None)
        profile = SimpleNamespace(id=248, enrolment_id=101, full_name=source.username,
            username=source.username, email=source.email, coach_email='canonical@example.invalid',
            coach_name='Synthetic coach', programme='Synthetic programme', cohort='Synthetic cohort',
            learner_type='commercial', aptem_id=None)
        event = coach.build_generated_calendar_event(learner=profile,
            owner_email=profile.coach_email, owner_name=profile.coach_name, event_type='mcr', sequence=2,
            target_date=date(2026, 9, 1), review_template_id='REV-SYNTHETIC',
            review_type={'reviewTypeCode': 'mcm'}, review_title='Monthly Coaching Meeting')
        source_model = Mock()
        source_model.all_learners.filter.return_value.defer.return_value = source_model.all_learners.filter.return_value
        source_model.all_learners.filter.return_value.first.return_value = source
        self.stack.enter_context(patch.dict(calendar.SOURCE_MODELS, {'commercial': source_model}))
        self.stack.enter_context(patch.object(calendar, '_calendar_profile', return_value=profile))
        self.stack.enter_context(patch('learner_api.identity.learner_profile_for_source', return_value=profile))
        self.stack.enter_context(patch.object(calendar, 'booking_date_restriction', return_value=None))
        self.stack.enter_context(patch.object(calendar, 'require_native_review_creation'))
        self.stack.enter_context(patch.object(coach, 'collect_generated_timetable', return_value={
            'owner_name': profile.coach_name, 'events': [event]}))
        self.stack.enter_context(patch('learner_api.calendar_connections.booking_conflicts', return_value=False))
        self.stack.enter_context(patch('coach_api.booking_availability.ensure_coach_review_slot_available'))
        self.stack.enter_context(patch.object(coach, 'has_graph_credentials', return_value=True))
        graph = self.stack.enter_context(patch.object(coach, 'microsoft_graph_request', return_value={
            'id': 'synthetic-graph-event', 'webLink': 'https://example.invalid/calendar',
            'onlineMeeting': {'joinUrl': 'https://example.invalid/meeting'}}))
        self.stack.enter_context(patch.object(coach, 'apply_teams_meeting_options', return_value=(True, {}, [])))
        self.stack.enter_context(patch.object(calendar, 'review_type_rows_by_template', return_value={
            'REV-SYNTHETIC': {'id': 'TYPE-SYNTHETIC', 'code': 'mcm', 'name': 'Monthly coaching', 'is_system': True}}))
        payload = dict(sessionType='mcr', eventKey=event['eventKey'], scheduledDate='2026-12-17',
            scheduledTime='15:00', durationMinutes=45, timezoneOffsetMinutes=0)
        instance_id = None
        for status in (201, 200):
            request = RequestFactory().post('/learner_api/calendar/commercial/101/book/',
                json.dumps(payload), content_type='application/json')
            if getattr(settings, 'MCM_LINKAGE_PROFILE', False):
                from config.performance import PerformanceTimingMiddleware
                response = PerformanceTimingMiddleware(
                    lambda req: unwrap(calendar.learner_calendar_book)(req, 'commercial', 101))(request)
                print(json.dumps({'synthetic_status': response.status_code,
                    'server_timing': response.get('Server-Timing'), 'queries': response.get('X-DB-Query-Count')}), flush=True)
            else:
                response = unwrap(calendar.learner_calendar_book)(request, 'commercial', 101)
            self.assertEqual(response.status_code, status, response.content)
            body = json.loads(response.content)
            self.assertEqual(body['event']['status'], 'scheduled')
            instance_id = instance_id or body['event']['reviewInstanceId']
            self.assertEqual(body['event']['reviewInstanceId'], instance_id)
        self.assertTrue(instance_id)
        # The second identical booking keeps the already-created Graph event.
        graph.assert_called_once()
        self.assertEqual(CoachCalendarEvent.objects.count(), 1)
        with connection.cursor() as cursor:
            cursor.execute('SELECT count(*) FROM curriculum.review_instances WHERE status=%s', ['scheduled'])
            self.assertEqual(cursor.fetchone()[0], 1)
