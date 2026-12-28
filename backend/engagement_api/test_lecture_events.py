"""Only synthetic meetings, simulated providers and the isolated PostgreSQL runner."""
from datetime import timedelta
import hmac
import importlib
import json
import os
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from django.conf import settings
from django.db import connection, transaction
from django.test import RequestFactory
from django.utils import timezone

from curriculum_api import lecture_events as events, lecture_notifications as hooks, lecture_subscriptions as subs
from . import lecture_attribution, lecture_clock
from .test_lecture_attribution import evidence


class DecisionTests(unittest.TestCase):
    def test_callback_exemption_is_exact_and_does_not_open_other_curriculum_routes(self):
        from login.api_gate import rule_for
        for path in (hooks.GRAPH_PATH, '/curriculum_api/lecture-events/bunny/', '/engagement_api/quality-ticket-events/'):
            self.assertIsNone(rule_for(path))
            self.assertIsNotNone(rule_for(path + 'another/'))

    def test_strong_overall_winner_with_short_cover(self):
        records, parts, teachers = evidence()
        cues = parts[1]['metadata']['lmsTranscriptTimeline']['cues']
        for cue in cues[-3:]:
            cue['speaker'] = 'Teacher One'
        value = lecture_attribution.decide(records, parts, teachers)
        self.assertEqual(value.name, 'Teacher Two')
        self.assertEqual(value.state, 'verified')

    def test_provider_validation_only_echoes_plain_text(self):
        request = RequestFactory().post('/?validationToken=hello%20world')
        response = hooks.graph(request)
        self.assertEqual(response.content, b'hello world')
        self.assertTrue(response['Content-Type'].startswith('text/plain'))
        self.assertEqual(hooks.graph(RequestFactory().get('/')).status_code, 405)
        self.assertEqual(hooks.graph(RequestFactory().post('/', data=b'{', content_type='application/json')).status_code, 400)


@unittest.skipUnless(getattr(settings, 'ATTENDEE_TEST_ISOLATED', False), 'Dedicated offline DB runner required')
class EventTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert connection.vendor == 'postgresql' and connection.settings_dict['NAME'].startswith('lms_attendee_')
        migration = importlib.import_module('engagement_api.migrations.0025_lecture_events')
        for _ in range(2):
            with connection.schema_editor() as editor:
                migration.install(None, editor)
        automation = importlib.import_module('coach_api.migrations.0043_review_automation')
        for _ in range(2):
            with connection.schema_editor() as editor:
                automation.install(None, editor)
        with connection.cursor() as cursor:
            cursor.execute("""CREATE TABLE curriculum.live_sessions(id text PRIMARY KEY,status text);
                CREATE TABLE curriculum.session_result_jobs(live_session_id text PRIMARY KEY,
                    state text DEFAULT 'queued',requested_at timestamptz DEFAULT now(),
                    next_attempt_at timestamptz DEFAULT now(), attempts int DEFAULT 0,force_refresh boolean DEFAULT false);
                CREATE TABLE public.curriculum_video_import(id uuid PRIMARY KEY,target_kind text, target_id text,
                    library_id text,video_id text,status text,lease_until timestamptz,scope jsonb)""")

    def sql(self, sql, args=None):
        with connection.cursor() as cursor:
            cursor.execute(sql, args)
            return cursor.fetchone() if cursor.description else None

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {'MICROSOFT_GRAPH_TENANT_ID': 'tenant',
            'BUNNY_LIVE_STREAM_LIBRARY_ID': '12', 'BUNNY_LIVE_STREAM_READ_ONLY_KEY': 'synthetic'}))
        self.series = str(uuid4())
        self.sid = str(uuid4())
        self.sql("INSERT INTO curriculum.live_sessions VALUES (%s,'active')", [self.series])
        self.sql("""UPDATE "Feedback".lecture_runtime SET mail_on=true, graph_on=true, events_on=true,
            next_sweep=now(), next_mail=now(), mail_owner=NULL,mail_lease=NULL""")
        self.sql("""INSERT INTO "Feedback".lecture_subscriptions VALUES
            (%s,%s,'recordings',%s,%s,now()+interval '1 day',now()+interval '6 hours')""",
            [hooks.fingerprint(self.series), self.series, self.sid, hooks.fingerprint('synthetic')])
        self.item = dict(tenantId='tenant', subscriptionId=self.sid, clientState='synthetic',
                         resource='meetings/example/recordings/one', changeType='created')

    def callback(self, **changes):
        body = {'value': [{**self.item, **changes}]}
        return hooks.graph(RequestFactory().post('/', body, content_type='application/json')).status_code

    def test_callback_uses_graph_client_tenant_precedence_and_fails_closed(self):
        with patch('coach_api.views.load_env_file'), patch.dict(os.environ, {
                'MICROSOFT_TENANT_ID': 'legacy', 'TENANTID': 'fallback'}):
            self.assertEqual(self.callback(tenantId='legacy'), 403)
            del os.environ['MICROSOFT_GRAPH_TENANT_ID']
            self.assertEqual(self.callback(tenantId='legacy'), 202)
            self.assertEqual(self.callback(tenantId='fallback'), 403)
            del os.environ['MICROSOFT_TENANT_ID']
            self.assertEqual(self.callback(tenantId='fallback'), 202)
            del os.environ['TENANTID']
            self.assertEqual(self.callback(tenantId=''), 403)
        events.drain('')

    def test_calendar_pilot_scopes_callbacks_to_existing_immutable_review_jobs(self):
        from hashlib import sha256
        from pathlib import Path
        from django.db import transaction

        sid = str(uuid4())
        owner = 'pilot@example.invalid'
        with transaction.atomic():
            self.enterContext(patch.dict(os.environ, {'FRONTEND_URL': 'https://example.invalid'}))
            self.sql("""UPDATE "Coach".review_automation SET graph_on=true,origin='https://example.invalid'""")
            self.sql((Path(__file__).resolve().parents[1] / 'sql/2026-12-18_coach_calendar_pilot.sql').read_text())
            self.sql("""CREATE TABLE "Coach".coaching_recording_job(
                key text PRIMARY KEY, kind text, owner_email text, context jsonb, state text,
                next_run_at timestamptz, updated_at timestamptz, claim uuid, lease_until timestamptz);
                CREATE TABLE "Coach".coach_calendar_event(
                id int PRIMARY KEY, operation_id uuid, owner_email text, graph_organizer_email text,
                graph_immutable_event_id text, status text, event_type text)""")
            self.sql("""INSERT INTO "Coach".calendar_notice_pilot(subscription_id,state_hash,owner_hash,expires_at)
                VALUES(%s,%s,%s,now()+interval '1 hour')""",
                [sid, hooks.fingerprint('synthetic'), sha256(owner.encode()).hexdigest()])
            for idx, address in enumerate([owner, 'other@example.invalid'], 1):
                op = str(uuid4())
                self.sql("""INSERT INTO "Coach".coach_calendar_event
                    VALUES(%s,%s,%s,%s,'booked','scheduled','mcr')""", [idx, op, address, address])
                ctx = dict(existing='booked', record=idx, operation=op, mailbox=address, owner=address)
                self.sql("""INSERT INTO "Coach".coaching_recording_job(key,kind,owner_email,context,state,next_run_at)
                    VALUES(%s,'review-link',%s,%s,'idle',now()+interval '5 minutes')""",
                    [str(idx), address, json.dumps(ctx)])
            def notify(event, **options):
                return self.callback(subscriptionId=sid, changeType='updated',
                                    resourceData={'id': event}, **options)
            totals = 'SELECT matched_count,wake_count FROM "Coach".calendar_notice_pilot'
            with patch.dict(os.environ, {'FRONTEND_URL': 'https://other.invalid'}):
                self.assertEqual(notify('booked'), 403)
            self.assertEqual(notify('booked', tenantId='wrong'), 403)
            self.assertEqual(notify('booked', clientState='wrong'), 403)
            self.assertEqual(notify('unrelated'), 202)
            self.assertEqual(self.sql(totals), (0, 0))
            self.assertEqual(notify('booked'), 202)
            self.assertEqual(notify('booked'), 202)
            self.assertEqual(self.sql(totals), (2, 1))
            self.assertEqual(self.sql("""SELECT key FROM "Coach".coaching_recording_job
                WHERE next_run_at<=now()"""), ('1',))
            self.sql("""UPDATE "Coach".coaching_recording_job SET state='running',
                next_run_at=now()+interval '5 minutes' WHERE key='1'""")
            self.assertEqual(notify('booked'), 202)
            self.assertEqual(self.sql(totals), (3, 1))
            self.assertEqual(notify('booked', lifecycleEvent='subscriptionRemoved'), 202)
            self.assertEqual(notify('booked'), 403)
            self.sql("""UPDATE "Coach".calendar_notice_pilot SET expires_at=now()-interval '1 hour'""")
            with self.assertLogs('observability') as logs:
                self.assertEqual(notify('booked'), 403)
            self.assertEqual(logs.records[0].reason, 'expired_pilot')
            transaction.set_rollback(True)

    def install_watches(self):
        from django.db import transaction
        self.enterContext(transaction.atomic())
        self.addCleanup(transaction.set_rollback, True)
        self.enterContext(patch.dict(os.environ, {'FRONTEND_URL': 'https://example.invalid',
            'LMS_GRAPH_CALL_EVENTS': 'true', 'LMS_GRAPH_CALENDAR_EVENTS': 'true'}))
        self.sql("""UPDATE "Coach".review_automation SET graph_on=true,origin='https://example.invalid'""")
        migration = importlib.import_module('engagement_api.migrations.0027_graph_watches')
        recovery = importlib.import_module('engagement_api.migrations.0029_graph_recovery')
        for _ in range(2):
            with connection.schema_editor() as editor:
                migration.install(None, editor)
                recovery.install(None, editor)
                importlib.import_module('engagement_api.migrations.0030_worker_clocks').install(None, editor)

    def recovery(self):
        self.install_watches()
        self.enterContext(patch.dict(os.environ, {'LMS_GRAPH_RECONCILE': 'true',
            'LMS_GRAPH_CURRICULUM_EVENTS': 'true', 'LMS_GRAPH_WAKEUPS': 'false'}))

    def test_portal_hints_require_signed_recent_ids_and_survive_backlog_and_failure(self):
        from . import quality_ticket_events as hints, quality_ticket_runtime as runtime, worker_clock
        self.recovery()
        key = 'synthetic-test-secret-for-quality-events'
        self.enterContext(patch.dict(os.environ, LMS_QUALITY_WEBHOOK_SECRET=key))
        self.enterContext(patch.object(hints.graph_wakeup, 'enabled', return_value=True))
        self.enterContext(patch.object(hints.time, 'time', return_value=1800000000))
        ticket, event = uuid4(), uuid4()
        data = f'{ticket}.{event}'.encode()

        def post(payload=data, stamp='1800000000', secret=key):
            signature = hmac.digest(secret.encode(), b'quality.v1.' + stamp.encode() + b'.' + payload, 'sha256')
            return hints.receive(RequestFactory().post('/', data=payload, content_type='application/octet-stream',
                HTTP_X_QUALITY_TIME=stamp, HTTP_X_QUALITY_SIGNATURE=signature.hex())).status_code

        self.assertEqual(hints.receive(RequestFactory().get('/')).status_code, 405)
        self.assertEqual(post(secret='wrong'), 403)
        self.assertEqual(post(stamp='1799999699'), 403)
        self.assertEqual(post(stamp='1800000301'), 403)
        self.assertEqual(post(b'{"status":"closed"}'), 403)
        self.assertEqual(post(b'x' * 73), 403)
        self.assertEqual(hints.pending(1), [])
        self.assertTrue(worker_clock.claim('portal').finish(21600))
        self.assertEqual(post(), 202)
        self.assertEqual(post(), 202)
        self.assertEqual(len(hints.pending(10)), 1)
        with patch.object(runtime, 'automation') as tickets:
            tickets.reconcile_closures.side_effect = TimeoutError
            runtime._portal_events()
            self.assertEqual(worker_clock.delay('portal'), 120)
            self.assertEqual(len(hints.pending(10)), 1)
            self.sql("""INSERT INTO "Feedback".quality_hints SELECT gen_random_uuid(),%s
                FROM generate_series(1,100)""", [ticket])
            worker_clock.expedite('portal')
            tickets.reconcile_closures.side_effect = None
            tickets.reconcile_closures.return_value = {'scanned': 0}
            runtime._portal_events()
            self.assertEqual(worker_clock.delay('portal'), 5)
            self.assertEqual(len(hints.pending(10)), 1)
            tickets.reconcile_legacy_closures.assert_called_once()
            worker_clock.expedite('portal')
            runtime._portal_events()
            self.assertEqual(post(), 202)
            self.assertEqual(hints.pending(1), [])
            self.assertEqual(worker_clock.delay('portal'), 21600)
        self.sql("""UPDATE "Feedback".quality_hints SET completed_at=now()-interval '2 days'""")
        hints.expire()
        self.assertEqual(self.sql('SELECT count(*) FROM "Feedback".quality_hints'), (0,))

    def test_quiet_quality_replicas_use_one_read_then_only_process_due_work(self):
        from django.test.utils import CaptureQueriesContext
        from . import quality_ticket_runtime as runtime, worker_clock
        self.recovery()
        names = ('quality', 'closures', 'portal')
        for name in names:
            self.assertTrue(worker_clock.claim(name).finish(5 * 3600))
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(runtime._scheduled(), 4 * 3600)
        self.assertEqual(len(queries), 1)
        worker_clock.expedite('quality')
        self.assertTrue(worker_clock.claim('quality').finish(300))
        worker_clock.expedite('portal')
        self.assertEqual(worker_clock.pending(*names)[0], {'portal'})
        with patch.object(runtime, 'automation_schema_ready', return_value=True), patch.object(
                runtime, '_closures') as sweep, patch.object(runtime.automation, 'retry_pending') as create, patch.object(
                runtime, '_portal_events', wraps=runtime._portal_events) as portal:
            self.assertAlmostEqual(runtime._scheduled(), 300, delta=1)
            portal.assert_called_once()
            sweep.assert_not_called()
            create.assert_not_called()
        with self.assertRaises(RuntimeError):
            worker_clock.pending('quality', 'missing')

    def test_deadlines_keep_new_work_during_lease_and_reject_expired_owner(self):
        from . import worker_clock
        self.recovery()
        first = worker_clock.claim('quality')
        self.assertIsNone(worker_clock.claim('quality'))
        worker_clock.expedite('quality')
        self.assertTrue(first.finish(900))
        second = worker_clock.claim('quality')
        self.assertIsNotNone(second)
        self.sql("""UPDATE "Feedback".worker_clock SET lease_until=now() WHERE name='quality'""")
        third = worker_clock.claim('quality')
        self.assertFalse(second.finish(900))
        self.assertTrue(third.finish(900))
        self.assertEqual(worker_clock.delay('quality'), 900)
        self.assertIsNone(worker_clock.claim('quality'))

    def test_quiet_session_uses_deadlines_and_six_hour_recovery(self):
        from curriculum_api.session_deadlines import next_batch
        self.recovery()
        self.sql("""ALTER TABLE curriculum_video_import ADD COLUMN component_id text;
            UPDATE "Feedback".lecture_runtime SET next_renewal=now()+interval '1 hour';
            UPDATE "Feedback".lecture_events SET completed_at=now() WHERE completed_at IS NULL;
            UPDATE curriculum.session_result_jobs SET state='complete';
            UPDATE curriculum_video_import SET status='ready'""")
        with connection.cursor() as cursor, events.discovery(cursor, True) as sweep:
            self.assertTrue(sweep)
        self.assertEqual(self.sql("""SELECT next_sweep-now() FROM "Feedback".lecture_runtime"""),
                         (timedelta(hours=4),))
        self.assertEqual(next_batch(), 900)
        self.sql("""INSERT INTO curriculum_video_import(id,target_kind,status,scope)
            VALUES (%s,'coach_recording','failed','{"recording_retry":{"next_at":"broken"}}')""", [uuid4()])
        with patch.dict(os.environ, BUNNY_COACH_RECORDING_UPLOADS_ENABLED='false'):
            self.assertEqual(next_batch(), 900)
        with patch.dict(os.environ, BUNNY_COACH_RECORDING_UPLOADS_ENABLED='true'):
            self.assertEqual(next_batch(), 60)
        self.sql("UPDATE curriculum_video_import SET status='ready' WHERE target_kind='coach_recording'")
        self.sql("""INSERT INTO curriculum.session_result_jobs(live_session_id,next_attempt_at)
            VALUES (%s,now()+interval '3 minutes')""", [self.series])
        self.assertAlmostEqual(next_batch(), 180, delta=10)
        self.sql("""INSERT INTO curriculum_video_import(id,target_kind,status,scope)
            VALUES (%s,'live_session','processing','{}')""", [uuid4()])
        self.assertEqual(next_batch(), 60)

    def test_review_pages_resume_and_retry_only_unavailable_copies(self):
        from curriculum_api import session_recording_review as review
        from . import worker_clock
        self.recovery()
        self.sql("""CREATE TABLE curriculum.session_result_archive(artifact_id text,status text,container text,blob_name text);
            CREATE TEMP TABLE page_fixture(id text);
            INSERT INTO page_fixture VALUES ('a'),('b'),('c');
            INSERT INTO curriculum.session_result_archive SELECT id,'ready','private','video' FROM page_fixture""")
        self.sql("""ALTER TABLE curriculum.live_session_occurrences ADD COLUMN live_session_id text;
            INSERT INTO curriculum.live_session_occurrences(id,live_session_id,scheduled_start)
            VALUES ('page',%s,now())""", [self.series])
        self.sql("""INSERT INTO curriculum.live_session_artifacts(id,occurrence_id,artifact_type)
            SELECT id,'page','recording' FROM page_fixture""")
        seen = []
        def provider(*, page, failures):
            seen.append([row[0] for row in page])
            if len(seen) == 1:
                failures.append('b')
            return {'checked': len(page), 'errors': len(failures), 'queued': 0}
        with patch.object(review, 'review_ready_recordings', side_effect=provider):
            for delay in (120, 5, 21600):
                worker_clock.expedite('integrity')
                self.assertEqual(review.review_due_page(2)[1], delay)
            self.assertEqual(review.review_due_page(2)[0]['checked'], 0)
        self.assertEqual(seen, [['a', 'b'], ['b'], ['c']])

    def test_coach_call_failure_preserves_artifacts_and_observes_the_saved_deadline(self):
        from coach_api import coach_watches
        from coach_api.graph_transport import GraphRequestError
        self.recovery()
        self.sql('ALTER TABLE curriculum.live_sessions ADD COLUMN online_meeting_id text')
        now = timezone.now()
        owner = 'weekend@example.invalid'
        event = dict(id='event', watchEligible=True, isCancelled=False,
                     organizer={'emailAddress': {'address': owner}},
                     onlineMeeting={'joinUrl': 'https://teams.microsoft.com/meet/synthetic'},
                     start={'dateTime': now.isoformat(), 'timeZone': 'UTC'},
                     end={'dateTime': (now + timedelta(hours=3)).isoformat(), 'timeZone': 'UTC'})
        binding = 'coach:' + hooks.fingerprint('meeting')
        results = [GraphRequestError('rejected', status=400)] + [
            dict(id=str(uuid4()), expirationDateTime=(now+timedelta(hours=60)).isoformat()) for _ in range(3)]
        with patch.object(coach_watches, 'microsoft_user', return_value=owner), \
                patch('coach_api.recordings_calendar_sync.graph_target', return_value=('onlineMeetings/meeting', owner)), \
                patch('curriculum_api.graph_rich.subscription_certificate', return_value={}), \
                patch('coach_api.views.microsoft_graph_request', side_effect=results) as request, \
                connection.cursor() as cursor:
            args = cursor, owner, event, subs.callback_url()
            self.assertEqual(coach_watches._subscribe(*args, now), (binding, 14400))
            self.assertEqual(request.call_count, 3)
            self.assertEqual(self.sql("""SELECT array_agg(kind ORDER BY kind)
                FROM "Feedback".lecture_subscriptions WHERE series_id=%s""", [binding]),
                (['recordings', 'transcripts'],))
            self.assertEqual(coach_watches._subscribe(*args, now+timedelta(hours=4)), (binding, 7200))
            self.assertEqual(request.call_count, 3)
            self.assertEqual(coach_watches._subscribe(*args, now+timedelta(hours=6)), (binding, 14400))
            self.assertEqual(request.call_count, 4)
            self.assertEqual(self.sql('SELECT count(*) FROM "Feedback".graph_watch_health'), (0,))

    def test_ordinary_coach_callback_is_scoped_and_does_not_queue_review_mail(self):
        from coach_api import coach_watches, review_events
        from coach_api.models import CoachingRecordingJob
        from coach_api.recordings_jobs import job_key
        from coach_api.recordings_calendar_media import event_context
        self.recovery()
        now = timezone.now()
        owner = 'weekend@example.invalid'
        link = 'https://teams.microsoft.com/l/meetup-join/verified'
        event = {'id': 'event', 'watchEligible': True, 'isCancelled': False,
                 'organizer': {'emailAddress': {'address': owner}}, 'onlineMeeting': {'joinUrl': link},
                 'start': {'dateTime': (now-timedelta(minutes=30)).isoformat(), 'timeZone': 'UTC'},
                 'end': {'dateTime': (now+timedelta(minutes=10)).isoformat(), 'timeZone': 'UTC'}}
        context = event_context(owner, event)
        self.enterContext(patch.object(CoachingRecordingJob._meta, 'db_table', 'Coach"."coaching_recording_job'))
        with connection.schema_editor() as editor:
            editor.create_model(CoachingRecordingJob)
        self.sql("""CREATE TABLE "Coach".coaching_calendar_index(key text,owner_email text);
            CREATE TABLE "Coach".coaching_calendar_meeting(key text,snapshot_id text,event jsonb,
                starts_at timestamptz,ends_at timestamptz);
            CREATE TABLE "Coach".coach_calendar_event(owner_email text,graph_event_id text,event_type text);
            ALTER TABLE curriculum.live_sessions ADD COLUMN online_meeting_id text""")
        self.sql("""INSERT INTO "Coach".coaching_calendar_index VALUES ('snapshot',%s)""", [owner])
        self.sql("""INSERT INTO "Coach".coaching_calendar_meeting VALUES ('index','snapshot',%s,%s,%s)""",
                 [json.dumps(event), context['start'], context['end']])
        for kind in ('attendance', 'evidence'):
            CoachingRecordingJob.objects.create(key=job_key(kind, context), context=context, owner_email=owner,
                                                kind=kind, state='idle' if kind=='evidence' else 'failed')
        binding = 'coach:' + hooks.fingerprint('meeting')
        with patch('coach_api.recordings_api._coaches', return_value=[{'email': owner}]), \
                patch.object(coach_watches, 'microsoft_user', return_value=owner), \
                patch('coach_api.recordings_calendar_sync.graph_target', return_value=('users/one/onlineMeetings/meeting', owner)), \
                patch.object(coach_watches, 'watch_call') as call, patch.object(coach_watches, '_sync') as watch, \
                connection.cursor() as cursor:
            for _ in range(2):
                coach_watches.maintain_occurrences(cursor, 'https://example.invalid', now)
            self.assertEqual(watch.call_count, 2)
            self.assertEqual(call.call_count, 1)
        self.sql("""UPDATE "Feedback".lecture_subscriptions SET series_id=%s WHERE subscription_id=%s""",
                 [binding, self.sid])
        self.assertEqual(self.callback(), 202)
        self.assertEqual(self.callback(), 202)
        review_events.drain(now)
        self.assertEqual(self.sql("""SELECT array_agg(state ORDER BY kind) FROM "Coach".coaching_recording_job"""),
                         (['failed','queued'],))
        self.assertEqual(self.sql("""SELECT count(*) FROM "Coach".review_events
            WHERE binding=%s AND outcome='evidence'""", [binding]), (1,))
        self.sql("""UPDATE "Coach".coaching_calendar_meeting SET event=event||'{"isCancelled":true}'""")
        self.assertEqual(coach_watches.wake(binding, now), 'expired')

    def test_ten_meetings_survive_cold_wake_failure_then_replay(self):
        from coach_api import graph_wakeup, worker_capacity
        items, series_ids = [], []
        for _ in range(10):
            series, sid = str(uuid4()), str(uuid4())
            series_ids.append(series)
            self.sql("INSERT INTO curriculum.live_sessions VALUES (%s,'active')", [series])
            self.sql("""INSERT INTO "Feedback".lecture_subscriptions VALUES
                (%s,%s,'recordings',%s,%s,now()+interval '1 day',now()+interval '6 hours')""",
                [hooks.fingerprint(series), series, sid, hooks.fingerprint('synthetic')])
            items.append(dict(self.item, subscriptionId=sid, resource='meetings/'+series+'/recordings/one'))
        with patch.dict(os.environ, LMS_SESSION_WAKE_ARN='synthetic', FRONTEND_URL='https://example.invalid'), \
                patch.object(graph_wakeup, 'enabled', return_value=True), \
                patch.object(graph_wakeup, '_publisher', side_effect=TimeoutError), \
                patch.object(worker_capacity, '_start', side_effect=TimeoutError) as start:
            for batch in (items, list(reversed(items))):
                request = RequestFactory().post('/', {'value': batch}, content_type='application/json')
                self.assertEqual(hooks.graph(request).status_code, 202)
            start.assert_called_once()
            self.assertEqual(start.call_args.args[2], {})
        self.assertEqual(self.sql("""SELECT count(*) FROM "Feedback".lecture_events
            WHERE series_id=ANY(%s) AND completed_at IS NULL""", [series_ids]), (10,))
        events.drain('')
        events.drain('')
        self.assertEqual(self.sql("""SELECT count(*) FROM curriculum.session_result_jobs
            WHERE live_session_id=ANY(%s) AND state='queued'""", [series_ids]), (10,))
        self.assertEqual(self.sql("""SELECT count(*) FROM "Feedback".lecture_events
            WHERE series_id=ANY(%s) AND completed_at IS NOT NULL""", [series_ids]), (10,))

    def test_100_duplicate_callbacks_signal_once_after_commit(self):
        from coach_api import graph_wakeup
        request = RequestFactory().post('/', {'value': [self.item]*100}, content_type='application/json')
        with patch.object(graph_wakeup, 'enabled', return_value=True), patch.object(graph_wakeup, '_publish') as publish:
            self.assertEqual(hooks.graph(request).status_code, 202)
            self.assertEqual(self.callback(), 202)
            publish.assert_called_once_with(['session'])
        self.assertEqual(self.sql('SELECT count(*) FROM "Feedback".lecture_events WHERE series_id=%s',
                                  [self.series]), (1,))

    def test_recovery_and_change_in_flight_are_scoped_to_one_series(self):
        from curriculum_api import calendar_delivery as calendar
        self.recovery()
        self.sql("""INSERT INTO "Feedback".series_refresh(series_id,binding,owner_hash,event_hashes,due_at)
            VALUES ('a','v1','owner',ARRAY['event'],now()+interval '4 hours'),
                   ('b','v2','other',ARRAY['event'],now()+interval '4 hours')""")
        with connection.cursor() as cursor:
            self.assertEqual(calendar.hint(cursor, 'owner', 'not-mine'), 0)
            self.assertIsNone(calendar._claim())
            self.assertEqual(calendar.hint(cursor, 'owner', 'event'), 1)
            first = calendar._claim()
            self.assertIsNone(calendar._claim())
            self.assertEqual(calendar.hint(cursor, 'owner', 'event'), 1)
            calendar._finish(first, ['obsolete'], None)
            second = calendar._claim()
            self.assertEqual(second[:3], ('a','owner',['event']))
            calendar._finish(first, [], RuntimeError())
            calendar._finish(second, ['updated'], None)
            self.assertIsNone(calendar._claim())
            self.assertEqual(self.sql("""SELECT event_hashes,attempts,due_at=now()+interval '4 hours'
                FROM "Feedback".series_refresh WHERE series_id='a'"""), (['updated'], 0, True))
            calendar.hint(cursor, 'owner', 'updated')
            job = calendar._claim()
            calendar.hint(cursor, 'owner', 'updated')
            calendar._finish(job, [], ValueError())
            self.assertIsNone(calendar._claim())
            self.sql("""UPDATE "Feedback".series_refresh SET due_at=now(),lease_until=now()-interval '1 second'
                WHERE series_id='a'""")
            self.assertEqual(calendar._claim()[0], 'a')

    def test_register_calendar_processes_only_verified_changed_series_and_no_replays(self):
        from curriculum_api import calendar_delivery as calendar
        from hashlib import sha256
        self.recovery()
        owner = 'organizer@example.invalid'
        self.sql("""ALTER TABLE curriculum.live_sessions ADD organizer_email text, ADD graph_event_id text,
            ADD online_meeting_id text, ADD calendar_series jsonb, ADD meeting_type text, ADD join_url text,
            ADD module_catalogue_id text, ADD start_datetime timestamp;
            ALTER TABLE curriculum.live_session_occurrences ADD live_session_id text, ADD scheduled_end timestamp;
            CREATE TABLE curriculum.modules(module_catalogue_id text,deleted_at timestamp,is_programme_deleted bool);
            CREATE TABLE curriculum.components(module_catalogue_id text,deleted_at timestamp,
                is_programme_deleted bool, settings_json jsonb);
            INSERT INTO curriculum.modules VALUES ('m',NULL,false),('archived',now(),false);
            INSERT INTO curriculum.live_sessions VALUES
                ('first','active','organizer@example.invalid','e','online','[]','live','join','m',now()),
                ('second','active','organizer@example.invalid','f','other','[]','live','join2','m',now()),
                ('gone','active','organizer@example.invalid','h','old','[]','live','join3','archived',now())""")
        sid = str(uuid4())
        now = timezone.now()
        request = Mock(return_value={'id': sid, 'expirationDateTime': (now+timedelta(hours=60)).isoformat()})
        with connection.cursor() as cursor:
            calendar.watch_calendar(cursor, request, owner, owner, subs.callback_url(), now)
        state = request.call_args.kwargs['payload']['clientState']
        notice = dict(subscriptionId=sid, clientState=state, resourceData={'id':'first','@odata.etag':'v1'},
                      changeType='updated')
        def refresh(series, owner_hash, hashes):
            self.assertEqual(owner_hash, calendar.owner_key(owner))
            return [sha256(series.encode()).hexdigest()]
        with patch.object(calendar, '_refresh', side_effect=refresh) as sync:
            self.assertEqual(calendar.process(10), {'checked':2,'failed':0})
            sync.reset_mock()
            self.assertEqual(self.callback(**dict(notice,clientState='bad')), 403)
            self.assertEqual(calendar.process(10)['checked'], 0)
            self.assertEqual(self.callback(**notice), 202)
            self.assertEqual(calendar.process(10), {'checked':1,'failed':0})
            self.assertEqual(self.callback(**notice), 202)
            self.assertEqual(calendar.process(10)['checked'], 0)
            sync.assert_called_once()
            self.assertEqual(sync.call_args.args[0], 'first')

    def test_healthy_lecture_subscriptions_are_read_together_and_only_due_ones_renew(self):
        from django.test.utils import CaptureQueriesContext
        from curriculum_api import graph_watches, graph_rich
        self.recovery()
        now = timezone.now()
        join = 'https://teams.microsoft.com/meet/synthetic'
        targets = [(self.series, self.series, join)]
        url = subs.callback_url()
        request = Mock(side_effect=lambda *a, **kw: dict(id=str(uuid4()),
                       expirationDateTime=(now+timedelta(hours=20)).isoformat()))
        with connection.cursor() as cursor, patch.object(graph_rich, 'subscription_certificate', return_value={}):
            graph_watches.watch_call(cursor, request, self.series, join, url, now)
            subs._sync(cursor, request, self.series, self.series, 'transcripts', url, now)
            with CaptureQueriesContext(connection) as count:
                covered, keys = subs._covered(cursor, targets * 500, now)
            self.assertEqual(len(count), 1)
            self.assertEqual(len(covered), 3)
            self.assertIn((self.series, 'calls', keys[join]), covered)
            self.assertNotIn(('other', 'calls', keys[join]), covered)
            with CaptureQueriesContext(connection) as count:
                subs._covered(cursor, targets * 501, now)
            self.assertEqual(len(count), 2)
        request.reset_mock()
        with patch.object(subs, 'upcoming', return_value=targets), patch(
                'coach_api.views.microsoft_graph_request', request):
            self.sql('UPDATE "Feedback".lecture_runtime SET next_renewal=now()')
            subs.maintain()
            request.assert_not_called()
            self.sql('UPDATE "Feedback".lecture_subscriptions SET renew_at=now() WHERE subscription_id=%s',
                     [self.sid])
            self.sql('UPDATE "Feedback".lecture_runtime SET next_renewal=now()')
            subs.maintain()
            request.assert_called_once()
            self.assertEqual(request.call_args.args[:2], ('PATCH', f'subscriptions/{self.sid}'))
            with connection.cursor() as cursor, self.assertRaises(ValueError):
                subs._sync(cursor, request, 'other', self.series, 'recordings', url, now)

    def test_call_watch_alarm_accepts_only_a_request_uuid_and_no_provider_payload(self):
        from coach_api.graph_transport import GraphRequestError
        from curriculum_api import watch_health
        self.recovery()
        reference = str(uuid4())
        with connection.cursor() as cursor:
            for value in (reference, 'private@example.invalid', reference + '\nnot-an-id'):
                failure = GraphRequestError('sensitive-body', status=400, request_id=value)
                with self.assertLogs(watch_health.log, level='WARNING') as captured, \
                        self.assertRaises(GraphRequestError), \
                        watch_health.renewal(cursor, str(uuid4()), 'calls', timezone.now(), None):
                    raise failure
                message = ' '.join(captured.output)
                self.assertNotIn('sensitive-body', message)
                if value == reference:
                    self.assertIn(reference, message)
                else:
                    self.assertIn('graph_request_id=unavailable', message)
                    self.assertNotIn(value, message)

    def test_permission_failure_retries_only_its_watch_and_no_earlier_than_six_hours(self):
        from curriculum_api import graph_watches, watch_health
        from coach_api.graph_transport import GraphRequestError
        self.recovery()
        now = timezone.now()
        request = Mock(side_effect=[GraphRequestError('denied', status=403)] + [
            dict(id=str(uuid4()), expirationDateTime=(now+timedelta(hours=60)).isoformat()) for _ in range(2)])
        with connection.cursor() as cursor:
            args = [cursor, request, 'owner', 'owner', subs.callback_url()]
            with self.assertRaises(GraphRequestError):
                graph_watches.watch_calendar(*args, now)
            with self.assertRaises(watch_health.WatchDeferred):
                graph_watches.watch_calendar(*args, now+timedelta(hours=5, minutes=59))
            graph_watches.watch_calendar(cursor, request, 'other', 'other', subs.callback_url(), now)
            graph_watches.watch_calendar(*args, now+timedelta(hours=6))
        self.assertEqual(request.call_count, 3)

    def test_renewal_respects_provider_delay_and_clears_alarm_on_recovery(self):
        from curriculum_api import graph_watches, watch_health
        from coach_api.graph_transport import GraphRequestError
        self.recovery()
        now = timezone.now()
        request = Mock(side_effect=[GraphRequestError('throttle', status=429, retry_after=7300),
            {'id': str(uuid4()), 'expirationDateTime': (now+timedelta(hours=60)).isoformat()}])
        with connection.cursor() as cursor, patch.object(watch_health, 'metric_event') as metric:
            args = [cursor,request,'owner','owner',subs.callback_url()]
            with self.assertRaises(GraphRequestError):
                graph_watches.watch_calendar(*args, now)
            self.assertEqual(metric.call_args.kwargs['reason'], 'renewal_failed')
            with self.assertRaises(watch_health.WatchDeferred):
                graph_watches.watch_calendar(*args, now+timedelta(hours=2))
            request.assert_called_once()
            graph_watches.watch_calendar(*args, now+timedelta(hours=3))
            self.assertEqual(request.call_count, 2)
            self.assertEqual(self.sql('SELECT count(*) FROM "Feedback".graph_watch_health'), (0,))

    def test_bad_lecture_hint_waits_without_blocking_next_series(self):
        self.recovery()
        self.sql('DELETE FROM "Feedback".lecture_events')
        with connection.cursor() as cursor:
            hooks._save(cursor, 'bad', self.series, 'graph')
            hooks._save(cursor, 'good', self.series, 'graph')
        promote = events._promote
        def deliver(key):
            if key == 'bad':
                raise ValueError
            promote(key)
        with patch.object(events, '_promote', side_effect=deliver) as attempt:
            events.drain('')
            events.drain('')
            self.assertEqual(attempt.call_count, 2)
        self.assertEqual(self.sql("""SELECT event_key,attempts,due_at>now() FROM "Feedback".lecture_events
            WHERE completed_at IS NULL"""), ('bad',1,True))

    def test_bad_review_binding_and_busy_booking_do_not_block_ready_work(self):
        from coach_api import review_events
        self.recovery()
        self.sql('DELETE FROM "Coach".review_events')
        self.sql("""INSERT INTO "Coach".review_events(event_key,binding)
            VALUES ('a','bad'),('b','busy'),('c','ready')""")
        self.sql("""UPDATE "Coach".review_automation SET next_scan=now()+interval '15 minutes'""")
        with patch.object(review_events, '_wake', side_effect=[ValueError(), None, 'queued']) as wake:
            self.assertGreater(review_events.tick(), 0)
            review_events.tick()
            self.assertEqual(wake.call_count, 3)
        self.assertEqual(self.sql("""SELECT array_agg(event_key ORDER BY event_key) FROM "Coach".review_events
            WHERE finished_at IS NULL AND due_at>now()"""), (['a','b'],))

    def test_report_returns_counts_only(self):
        from coach_api.management.commands.graph_worker_report import snapshot
        self.recovery()
        self.sql("""CREATE TABLE "Coach".coaching_recording_job(kind text,next_run_at timestamptz,state text,
            lease_until timestamptz,error_code text)""")
        self.sql("""INSERT INTO "Coach".coaching_recording_job VALUES
            ('calendar',now(),'idle',NULL,'calendar_incomplete'),
            ('evidence',NULL,'failed',NULL,'evidence_meeting_unresolved'),
            ('calendar',now(),'failed',NULL,'access_revoked')""")
        self.sql("""INSERT INTO "Feedback".graph_watch_health(watch_key,kind,retry_at,last_status)
            VALUES ('sensitive-watch-key','calls',now()+interval '6 hours',400)""")
        self.assertEqual(self.callback(), 202)
        private_ticket = uuid4()
        self.sql('INSERT INTO "Feedback".quality_hints(event_id,ticket_id) VALUES (%s,%s)', [uuid4(), private_ticket])
        result = snapshot()
        self.assertEqual(result['inbox']['portal']['pending'], 1)
        self.assertNotIn(str(private_ticket), json.dumps(result))
        self.assertGreaterEqual(result['inbox']['lecture']['pending'], 1)
        self.assertGreaterEqual(result['watches']['recordings']['active'], 1)
        self.assertEqual(set(result['feedback_notices_updated_24h']), {'lecture', 'review'})
        self.assertEqual(set(result['clocks']), {'quality', 'closures', 'integrity', 'activity', 'portal'})
        self.assertEqual(result['coach_occurrences']['active_call_watch'], 0)
        self.assertEqual(result['watch_errors']['calls']['http_400'], 1)
        self.assertEqual(result['coach_jobs']['calendar']['partial_calendars'], 1)
        self.assertEqual(result['coach_jobs']['calendar']['access_revoked'], 1)
        self.assertEqual(result['coach_jobs']['evidence']['unresolved_meetings'], 1)
        self.assertEqual(result['coach_jobs']['evidence']['parked'], 1)
        self.assertNotIn('sensitive-watch-key', json.dumps(result))
        self.assertNotIn(self.series, json.dumps(result))

    def test_busy_calendar_retries_only_the_claimed_work(self):
        from coach_api import calendar_events
        from curriculum_api.graph_watches import owner_key
        self.recovery()
        self.sql("""CREATE TABLE "Coach".coaching_recording_job(
            key text PRIMARY KEY,kind text,owner_email text,context jsonb,state text,
            next_run_at timestamptz,updated_at timestamptz,claim uuid,lease_until timestamptz);
            CREATE TABLE "Coach".coach_calendar_event(
            id int,operation_id uuid,owner_email text,status text,event_type text,graph_immutable_event_id text)""")
        owner = 'staff@example.invalid'
        for key, state in [('one','running'), ('two','idle')]:
            self.sql("""INSERT INTO "Coach".coaching_recording_job(key,kind,owner_email,context,state)
                VALUES(%s,'calendar',%s,jsonb_build_object('owner',%s::text,'start',now()-interval '1 hour',
                       'end',now()+interval '1 hour'),%s)""", [key, owner, owner, state])
        self.sql("""INSERT INTO "Feedback".calendar_hints(owner_hash,event_hash,version_hash,due_at)
            VALUES (%s,'*','version',now())""", [owner_key(owner)])
        calendar_events.drain_calendars()
        self.assertEqual(self.sql("""SELECT key FROM "Coach".coaching_recording_job WHERE state='queued'"""), ('two',))
        self.sql("""UPDATE "Coach".coaching_recording_job SET state='idle';
            UPDATE "Feedback".calendar_hints SET due_at=now()""")
        calendar_events.drain_calendars()
        self.assertEqual(self.sql("""SELECT array_agg(key) FROM "Coach".coaching_recording_job
            WHERE state='queued'"""), (['one'],))
        self.assertEqual(self.sql("""SELECT count(*) FROM "Feedback".calendar_hints WHERE due_at IS NOT NULL"""), (0,))

    def test_call_subscription_renewal_replay_and_publisher_validation(self):
        from curriculum_api import graph_watches as watches, graph_rich
        from coach_api.graph_transport import GraphRequestError
        self.install_watches()
        now, sid = timezone.now(), str(uuid4())
        request = Mock(return_value={'id': sid, 'expirationDateTime': (now+timedelta(hours=20)).isoformat()})
        join = 'https://teams.microsoft.com/l/meetup-join/example%40thread/0'
        url = subs.callback_url()
        with connection.cursor() as cursor, patch.object(graph_rich, 'subscription_certificate',
                return_value={'encryptionCertificate': 'public', 'encryptionCertificateId': 'key'}):
            for _ in range(2):
                watches.watch_call(cursor, request, self.series, join, url, now)
            request.assert_called_once()
            payload = request.call_args.kwargs['payload']
            self.assertIn('example%2540thread', payload['resource'])
            self.assertTrue(payload['includeResourceData'])
            self.assertEqual(payload['changeType'], 'updated')
            with self.assertRaises(ValueError):
                watches.watch_call(cursor, request, 'another', join, url, now)
            with self.assertRaises(ValueError):
                watches.watch_call(cursor, request, self.series, 'https://other.invalid/meet/a', url, now)
            notice = dict(subscriptionId=sid, clientState=payload['clientState'], changeType='updated',
                          encryptedContent={'data': 'synthetic'})
            self.assertEqual(self.callback(**notice), 403)
            with patch.object(graph_rich, 'verified', return_value=True), patch.object(
                    graph_rich, 'call_event', side_effect=[('callStarted', 's'), ('rosterUpdated', 'r'),
                                                         ('callEnded', 'e'), ('callEnded', 'e')]):
                for count in [0, 0, 1, 1]:
                    self.assertEqual(self.callback(**notice), 202)
                    self.assertEqual(self.sql('SELECT count(*) FROM "Feedback".lecture_events WHERE series_id=%s',
                                              [self.series]), (count,))
            self.assertEqual(self.callback(**notice, lifecycleEvent='missed'), 202)
            request.side_effect = [GraphRequestError('gone', status=404),
                                   {'id': str(uuid4()), 'expirationDateTime': (now+timedelta(hours=21)).isoformat()}]
            watches.watch_call(cursor, request, self.series, join, url, now+timedelta(minutes=1))
            self.assertEqual([call.args[0] for call in request.call_args_list], ['POST', 'PATCH', 'POST'])
            self.assertEqual(self.callback(**notice), 403)

    def test_calendar_scoped_wake_and_version_comparison(self):
        from coach_api import calendar_events
        from curriculum_api import graph_watches as watches
        self.install_watches()
        owner, sid, now = 'synthetic@example.invalid', str(uuid4()), timezone.now()
        request = Mock(return_value={'id': sid, 'expirationDateTime': (now+timedelta(hours=60)).isoformat()})
        with connection.cursor() as cursor:
            watches.watch_calendar(cursor, request, owner, owner, subs.callback_url(), now)
        self.assertEqual(request.call_args.kwargs['extra_headers'], {'Prefer': 'IdType="ImmutableId"'})
        state = request.call_args.kwargs['payload']['clientState']
        self.sql("""CREATE TABLE "Coach".coaching_recording_job(
            key text PRIMARY KEY, kind text, owner_email text, context jsonb, state text,
            next_run_at timestamptz, updated_at timestamptz, claim uuid, lease_until timestamptz, result jsonb);
            CREATE TABLE "Coach".coach_calendar_event(
            id int PRIMARY KEY, operation_id uuid, owner_email text, graph_organizer_email text,
            graph_immutable_event_id text, status text, event_type text, sync_state text,
            updated_at timestamptz, scheduled_date date, scheduled_time time)""")
        for idx, address, identity in [(1, owner, 'booked'), (2, owner, 'stable'), (3, 'other@example.invalid', 'booked')]:
            op = str(uuid4())
            self.sql("""INSERT INTO "Coach".coach_calendar_event
                VALUES(%s,%s,%s,%s,%s,'scheduled','mcr','synced',%s,current_date+2,'12:00')""",
                [idx, op, address, address, identity, now])
            ctx = dict(existing=identity, record=idx, operation=op, mailbox=address, owner=address)
            saved = {'version': hooks.fingerprint('v1', now.isoformat())}
            self.sql("""INSERT INTO "Coach".coaching_recording_job
                VALUES(%s,'review-link',%s,%s,'idle',now()+interval '1 hour',now(),NULL,NULL,%s)""",
                [str(idx), address, json.dumps(ctx), json.dumps(saved)])
        with connection.cursor() as cursor, patch('coach_api.views.microsoft_graph_request',
                return_value={'value': [{'id': 'booked', 'changeKey': 'v2'}, {'id': 'stable', 'changeKey': 'v1'}]}) as read:
            calendar_events.compare_versions(cursor, owner, owner, now)
            calendar_events.compare_versions(cursor, owner, owner, now)
            read.assert_called_once()
            self.assertIn('calendarView?', read.call_args.args[1])
        self.assertEqual(self.sql("""SELECT array_agg(next_run_at<=%s ORDER BY key)
            FROM "Coach".coaching_recording_job""", [now+timedelta(hours=2)]), ([True, False, True],))
        notice = dict(subscriptionId=sid, clientState=state, resourceData={'id': 'booked', '@odata.etag': 'v3'},
                      changeType='updated')
        self.assertEqual(self.callback(**{**notice, 'clientState': 'wrong'}), 403)
        self.sql("""UPDATE "Coach".coaching_recording_job SET state='running' WHERE key='1'""")
        self.assertEqual(self.callback(**notice), 202)
        calendar_events.drain_calendars()
        self.assertEqual(self.sql('SELECT count(*) FROM "Feedback".calendar_hints WHERE due_at IS NOT NULL'), (1,))
        self.sql("""UPDATE "Coach".coaching_recording_job SET state='idle' WHERE key='1'""")
        self.sql('UPDATE "Feedback".calendar_hints SET due_at=now()')
        from coach_api import review_events
        with patch.object(review_events, 'maintain'), patch.object(review_events, 'drain'):
            review_events.tick()
        self.assertEqual(self.sql("""SELECT array_agg(key) FROM "Coach".coaching_recording_job
            WHERE state='queued'"""), (['1'],))
        self.assertEqual(self.callback(**notice), 202)
        self.assertEqual(self.sql('SELECT count(*) FROM "Feedback".calendar_hints WHERE due_at IS NOT NULL'), (0,))
        self.assertEqual(self.callback(**notice, lifecycleEvent='subscriptionRemoved'), 202)
        self.assertEqual(self.callback(**notice), 403)

    def test_graph_forgery_and_replay(self):
        for changed in [dict(clientState='no'), dict(subscriptionId=str(uuid4())), dict(tenantId='foreign')]:
            self.assertEqual(self.callback(**changed), 403)
        self.assertEqual(self.callback(), 202)
        self.assertEqual(self.callback(), 202)
        self.assertEqual(self.sql('SELECT count(*) FROM "Feedback".lecture_events WHERE series_id=%s', [self.series]), (1,))
        events.drain('')
        self.assertEqual(self.sql('SELECT state FROM curriculum.session_result_jobs WHERE live_session_id=%s',
                                  [self.series]), ('queued',))

    def test_reschedule_rebinds_only_same_review_and_meeting(self):
        from coach_api import review_events
        key = 'review:1:' + 'a'*64
        new = 'review:1:' + 'b'*64
        with connection.cursor() as cursor:
            with self.assertRaises(ValueError):
                review_events._rebind(cursor, self.series, key)
            cursor.execute('UPDATE "Feedback".lecture_subscriptions SET series_id=%s WHERE subscription_id=%s',
                           [key, self.sid])
            review_events._rebind(cursor, 'another-meeting', new)
            with self.assertRaises(ValueError):
                review_events._rebind(cursor, self.series, 'review:11:' + 'b'*64)
            lookup = 'SELECT series_id FROM "Feedback".lecture_subscriptions WHERE subscription_id=%s'
            self.assertEqual(self.sql(lookup, [self.sid]), (key,))
            review_events._rebind(cursor, self.series, new)
            self.assertEqual(self.sql(lookup, [self.sid]), (new,))

    def test_review_hint_is_independent_authenticated_and_resumes_after_busy_claim(self):
        from coach_api import review_events
        key = 'review:1:' + 'a'*64
        self.sql('UPDATE "Feedback".lecture_subscriptions SET series_id=%s WHERE subscription_id=%s', [key, self.sid])
        self.assertEqual(self.callback(), 403)
        self.sql('UPDATE "Coach".review_automation SET graph_on=true')
        self.sql('UPDATE "Feedback".lecture_runtime SET graph_on=false')
        self.assertEqual(self.callback(clientState='forged'), 403)
        self.assertEqual(self.callback(), 202)
        self.assertEqual(self.callback(), 202)
        self.assertEqual(self.sql('SELECT count(*) FROM "Feedback".lecture_events WHERE series_id=%s', [key]), (0,))
        with patch.object(review_events, '_wake', side_effect=[None, 'queued']) as wake:
            review_events.drain(timezone.now())
            self.assertEqual(self.sql('SELECT count(*) FROM "Coach".review_events WHERE finished_at IS NULL'), (1,))
            review_events.drain(timezone.now())
            review_events.drain(timezone.now())
            self.assertEqual(wake.call_count, 2)
        self.assertEqual(self.sql('SELECT count(*) FROM "Coach".review_events WHERE outcome=\'queued\''), (1,))

    def test_recovery_scope_skips_finished_history_but_keeps_late_archives_and_new_dates(self):
        from django.db import transaction
        with transaction.atomic():
            self.sql("""ALTER TABLE curriculum.session_result_jobs ADD COLUMN finished_at timestamptz;
                CREATE TABLE curriculum.session_result_archive(artifact_id text, status text);
                CREATE TEMP TABLE slots(id text,live_session_id text,scheduled_end timestamp);
                INSERT INTO curriculum.session_result_jobs(live_session_id,state,finished_at)
                VALUES ('old','complete',now()-interval '10 days');
                INSERT INTO slots VALUES (1,'old',now()-interval '11 days'),(2,'old',now()-interval '12 days'),
                    (3,'old',now()-interval '9 days'),(4,'old',now()+interval '1 day'),
                    (5,'new',now()-interval '1 day');
                INSERT INTO curriculum.live_session_artifacts(id,occurrence_id,artifact_type)
                    VALUES ('r1','1','recording'), ('r2','2','transcript');
                INSERT INTO curriculum.session_result_archive VALUES ('r1','ready')""")
            self.assertEqual(self.sql('SELECT array_agg(id ORDER BY id) FROM slots o WHERE true ' +
                                      events.RECOVERY_SCOPE), (['2', '3', '5'],))
            transaction.set_rollback(True)

    def test_graph_hint_does_not_bypass_provider_retry_deadline(self):
        self.sql("""INSERT INTO curriculum.session_result_jobs(live_session_id,state,attempts,next_attempt_at)
            VALUES (%s,'failed',2,now()+interval '1 hour')""", [self.series])
        self.assertEqual(self.callback(), 202)
        events.drain('')
        self.assertEqual(self.sql("""SELECT state,attempts,next_attempt_at>now()
            FROM curriculum.session_result_jobs WHERE live_session_id=%s""", [self.series]), ('failed', 2, True))

    def test_queue_replay_preserves_inflight_lease(self):
        self.sql("""INSERT INTO curriculum.session_result_jobs(live_session_id,state,attempts,force_refresh)
                    VALUES (%s,'running',2,true)""", [self.series])
        self.assertEqual(self.callback(), 202)
        key, = self.sql('SELECT event_key FROM "Feedback".lecture_events WHERE series_id=%s', [self.series])
        client = Mock()
        client.send_message_batch.return_value = {'Successful': [{'Id': key}]}
        client.receive_message.return_value = {'Messages': [
            {'Body': events.QUEUE_PREFIX + key, 'ReceiptHandle': 'one'},
            {'Body': events.QUEUE_PREFIX + key, 'ReceiptHandle': 'two'}]}
        with patch.object(events, '_queue', return_value=(client, 'queue')):
            events.drain('synthetic')
        self.assertEqual(client.delete_message.call_count, 2)
        self.assertEqual(self.sql('SELECT state,force_refresh,attempts FROM curriculum.session_result_jobs WHERE live_session_id=%s',
                                  [self.series]), ('running', True, 2))
        self.assertEqual(self.sql('SELECT completed_at IS NOT NULL FROM "Feedback".lecture_events WHERE event_key=%s',
                                  [key]), (True,))

    def test_lifecycle_and_queue_outage(self):
        self.assertEqual(self.callback(lifecycleEvent='subscriptionRemoved'), 202)
        self.assertEqual(self.sql('SELECT count(*) FROM "Feedback".lecture_subscriptions WHERE subscription_id=%s',
                                  [self.sid]), (0,))
        with patch.object(events, '_queue', side_effect=TimeoutError):
            events.drain('synthetic')
        self.assertEqual(self.sql('SELECT state FROM curriculum.session_result_jobs WHERE live_session_id=%s',
                                  [self.series]), ('queued',))

    def test_renewal_and_create_are_scoped(self):
        request = Mock(return_value={'id': str(uuid4()), 'expirationDateTime': (timezone.now()+timedelta(days=2)).isoformat()})
        with connection.cursor() as cursor:
            args = cursor, request, self.series, self.series, 'transcripts', 'https://example.test/hook', timezone.now()
            subs._sync(*args)
            self.assertEqual(request.call_args.kwargs['payload']['resource'],
                             f'communications/onlineMeetings/{self.series}/transcripts')
            subs._sync(*args)
            self.assertEqual(request.call_count, 1)
            self.sql('UPDATE "Feedback".lecture_subscriptions SET renew_at=now()-interval \'1 hour\' WHERE series_id=%s', [self.series])
            subs._sync(*args)
            self.assertEqual(request.call_args.args[0], 'PATCH')

    def test_bunny_verifies_raw_bytes_and_never_publishes_directly(self):
        video, asset = str(uuid4()), uuid4()
        self.sql("""INSERT INTO public.curriculum_video_import VALUES
            (%s,'live_session',%s,'12',%s,'processing',NULL,'{"recording_retry":{"next_at":"later"}}')""",
            [asset, self.series, video])
        raw = json.dumps(dict(VideoLibraryId=12,VideoGuid=video,Status=3,EventId='one')).encode()
        headers = {'X-BunnyStream-Signature-Version':'v1','X-BunnyStream-Signature-Algorithm':'hmac-sha256',
                   'X-BunnyStream-Signature':hmac.digest(b'synthetic',raw,'sha256').hex()}
        for data, expected in [(raw + b' ',403),(raw,202),(raw,202)]:
            req = RequestFactory().post('/',data=data,content_type='application/json',headers=headers)
            self.assertEqual(hooks.bunny(req).status_code, expected)
        events.drain('')
        self.assertEqual(self.sql("SELECT status,scope#>>'{recording_retry,next_at}' FROM public.curriculum_video_import WHERE id=%s",
                                  [asset]), ('processing',None))

    def test_sweep_is_four_hourly_and_manual_jobs_still_run(self):
        with connection.cursor() as cursor:
            with events.discovery(cursor, True) as due:
                self.assertTrue(due)
            with events.discovery(cursor, True) as due:
                self.assertFalse(due)
            with events.discovery(cursor, False) as due:
                self.assertTrue(due)
        self.assertEqual(self.sql("""SELECT next_sweep-last_sweep FROM "Feedback".lecture_runtime"""),
                         (timedelta(hours=4),))

    def test_one_mail_owner_and_transactional_wake(self):
        owner = uuid4()
        self.assertEqual(lecture_clock.claim(owner), 'active')
        self.assertEqual(lecture_clock.claim(uuid4()), 'standby')
        lecture_clock.finish(owner, {})
        self.assertEqual(lecture_clock.claim(owner), 'idle')
        self.sql("""UPDATE "Feedback".lecture_attribution SET next_check_at=next_check_at
                    WHERE state='verified'""")
        self.assertEqual(lecture_clock.claim(owner), 'active')

    def test_mail_pass_failure_leaves_a_short_database_deadline(self):
        owner = uuid4()
        self.assertEqual(lecture_clock.claim(owner), 'active')
        lecture_clock.finish(owner, {}, retry_soon=True)
        self.assertTrue(self.sql("""SELECT next_mail<=now()+interval '30 seconds'
            FROM "Feedback".lecture_runtime WHERE singleton""")[0])
        self.assertEqual(lecture_clock.idle_delay(), 30)

    def test_empty_mail_pass_records_the_next_four_hour_boundary(self):
        with transaction.atomic():
            self.sql('UPDATE "Feedback".lecture_attribution SET next_check_at=NULL')
            self.sql("""UPDATE "Feedback".assignment_notices SET state='skipped'
                WHERE kind='delivery' AND state IN ('sending','retry')""")
            owner = uuid4()
            self.assertEqual(lecture_clock.claim(owner), 'active')
            lecture_clock.finish(owner, {})
            self.assertEqual(self.sql("""SELECT extract(epoch FROM next_mail)::bigint % 14400,
                  next_mail>now() AND next_mail<=now()+interval '4 hours'
                FROM "Feedback".lecture_runtime WHERE singleton"""), (0, True))
            transaction.set_rollback(True)

    def test_standby_waits_until_the_current_mail_lease_can_be_reclaimed(self):
        self.assertEqual(lecture_clock.claim(uuid4()), 'active')
        self.sql('UPDATE "Feedback".lecture_runtime SET next_mail=now() WHERE singleton')
        self.assertEqual(lecture_clock.claim(uuid4()), 'standby')
        self.assertGreater(lecture_clock.idle_delay(standby=True), lecture_clock.MIN_MAIL_WAIT_SECONDS)

    def test_disabled_mail_clock_returns_legacy_mode(self):
        self.sql('UPDATE "Feedback".lecture_runtime SET mail_on=false WHERE singleton')
        self.assertEqual(lecture_clock.claim(uuid4()), 'legacy')
