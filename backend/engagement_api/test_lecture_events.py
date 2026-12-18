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
from django.db import connection
from django.test import RequestFactory
from django.utils import timezone

from curriculum_api import lecture_events as events, lecture_notifications as hooks, lecture_subscriptions as subs
from . import lecture_attribution, lecture_clock
from .test_lecture_attribution import evidence


class DecisionTests(unittest.TestCase):
    def test_callback_exemption_is_exact_and_does_not_open_other_curriculum_routes(self):
        from login.api_gate import rule_for
        for path in (hooks.GRAPH_PATH, '/curriculum_api/lecture-events/bunny/'):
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
            transaction.set_rollback(True)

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
