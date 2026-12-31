"""Disposable local PostgreSQL tests. Never imports runtime settings or .env."""
import importlib
import json
import subprocess
import sys
import threading
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
container = json.loads(subprocess.check_output(['docker','inspect','lms-studio-timing-locks'], text=True))[0]
assert container['Config']['Image'] == 'postgres:18.3-bookworm'
binding = container['NetworkSettings']['Ports']['5432/tcp'][0]
assert binding['HostIp'] == '127.0.0.1'
port = int(binding['HostPort'])
DB = dict(ENGINE='django.db.backends.postgresql', NAME='test_studio_timing', USER='timing_fixture',
          PASSWORD='local-timing-fixture-only', HOST='127.0.0.1', PORT=port, CONN_MAX_AGE=0)
from django.apps import AppConfig
from django.conf import settings
apps = ['quiz_api','coach_api','learner_api','audit_api','manual_audit_api','curriculum_api',
        'engagement_api','enrolment_api','progress_reviews_api','knowledge_base','chat','mobile_comms',
        'integrations','read_models','mcp_api','login','qms_api','studio_knowledge_index']
settings.configure(SECRET_KEY='isolated-timing-signatures-only', USE_TZ=True, TIME_ZONE='Europe/London',
    DEFAULT_AUTO_FIELD='django.db.models.BigAutoField',
    INSTALLED_APPS=['django.contrib.auth','django.contrib.contenttypes'] + [AppConfig(n,importlib.import_module(n)) for n in apps],
    DATABASES={alias:dict(DB) for alias in ('default','enrolment')},
    CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}},
    ALLOWED_HOSTS=['testserver'])
import django
from django.db.backends.base.base import BaseDatabaseWrapper
with patch.object(BaseDatabaseWrapper,'ensure_connection',side_effect=AssertionError('No startup DB access')):
    django.setup()
from django.db import connections, OperationalError
from django.core import signing
from django.test import RequestFactory
import psycopg
from learner_api import owned_timing, timing_ownership, weekly_reading, time_tracking
from old_otjh.service import ServiceError

def raw():
    return psycopg.connect(host='127.0.0.1',port=port,dbname='test_studio_timing',
        user='timing_fixture',password='local-timing-fixture-only',autocommit=True)

with raw() as db:
    assert db.execute('SELECT current_database(),current_user').fetchone()==('test_studio_timing','timing_fixture')
    db.execute('CREATE SCHEMA IF NOT EXISTS "Learner"; CREATE SCHEMA IF NOT EXISTS enrolment')
    db.execute('CREATE TABLE IF NOT EXISTS enrolment."Created_users" (id bigint PRIMARY KEY)')
    db.execute('''CREATE TABLE IF NOT EXISTS "Learner".learners
        (id bigint PRIMARY KEY,enrolment_id bigint UNIQUE,learner_type text,lifecycle_status text)''')
    db.execute('''CREATE TABLE IF NOT EXISTS learner_activity_timing_drafts
        (session_id varchar(128) PRIMARY KEY, token_hash varchar(64), started_at timestamptz,
         windows jsonb, elapsed_seconds integer, updated_at timestamptz)''')
    columns = '''learner_id bigint,entry_order integer,kind text,module_ref text,module_title text,week_ref text,
        component_title text,component_type text,submitted_at timestamptz,started_at timestamptz,feed_kind text,
        feed_action text,feed_title text,feed_detail text,feed_occurred_at timestamptz,component_link_status text,
        component_link_source text,source_system text,source_activity_id text,canonical_activity_key text UNIQUE,
        activity_status text,accepted boolean,actual_seconds bigint,actual_basis text,reporting_month text,
        reporting_started_at timestamptz,reporting_ended_at timestamptz,reporting_timestamp_label text,
        source_payload jsonb,deleted_at timestamptz,ssot_updated_at timestamptz'''
    db.execute('CREATE TABLE IF NOT EXISTS "Learner".learner_progress_entries (id bigserial PRIMARY KEY,'+columns+')')
    db.execute('''CREATE TABLE IF NOT EXISTS "Learner".learner_activity_sources
        (id bigserial PRIMARY KEY,learner_id bigint,programme_id bigint,source_system text,source_activity_id text,
         canonical_activity_key text UNIQUE,activity_type text,title text,activity_status text,completed boolean,
         accepted boolean,actual_seconds bigint,actual_basis text,source_payload jsonb,source_updated_at timestamptz,
         canonical_progress_id bigint REFERENCES "Learner".learner_progress_entries(id),source_fingerprint text,deleted_at timestamptz)''')
    db.execute('''CREATE TABLE IF NOT EXISTS "Learner".learner_activity_reporting_segments
        (progress_id bigint REFERENCES "Learner".learner_progress_entries(id),learner_id bigint,segment_order integer,
         actual_seconds bigint,reporting_started_at timestamptz,reporting_ended_at timestamptz,reporting_month text,
         PRIMARY KEY(progress_id,segment_order))''')
    db.execute('''CREATE TABLE IF NOT EXISTS "Learner".learner_monthly_signatures
        (learner_id bigint,report_month text,review_confirmed boolean)''')
    db.execute('''CREATE TABLE IF NOT EXISTS "Learner".learner_monthly_locks
        (learner_id bigint,report_month text,locked_at timestamptz,unlocked_at timestamptz)''')

metrics = {}

class TimingPostgresTests(unittest.TestCase):
    def setUp(self):
        connections.close_all()
        with raw() as db:
            db.execute('''TRUNCATE learner_activity_timing_drafts,"Learner".learner_activity_reporting_segments,
                "Learner".learner_activity_sources,"Learner".learner_progress_entries,
                "Learner".learner_monthly_signatures,"Learner".learner_monthly_locks,
                "Learner".learners,enrolment."Created_users" RESTART IDENTITY''')
            db.execute('INSERT INTO enrolment."Created_users" VALUES(201),(202)')
            db.execute('INSERT INTO "Learner".learners VALUES(1,201,\'commercial\',\'active\'),(2,202,\'apprenticeship\',\'active\')')
        self.at = datetime(2026,12,29,10,tzinfo=timezone.utc)
        self.owner = {'id':1,'enrolment_id':201,'learner_type':'commercial','programme_id':None,'aptem_id':None}
        self.enterContext(patch('learner_api.canonical_learning.require_profile',return_value=self.owner))
        self.scope = self.enterContext(patch('learner_api.studio_scope.assigned_week',return_value={}))
        self.enterContext(patch('learner_api.progress_cache.bump_learners'))
        self.enterContext(patch('learner_api.response_cache.bump_learner'))
        self.addCleanup(connections.close_all)

    def session(self, activity='weekly_reading', kind='commercial', learner='201'):
        claims = {'sessionId':str(uuid.uuid4()),'activityKind':activity,
            'activityId':'week:M1:W1' if activity=='weekly_reading' else 'ACTIVITY',
            'learnerKind':kind,'learnerId':learner,'countingMode':'visible_page',
            'startedAt':self.at.isoformat(),'ownershipVersion':1,
            'context':{'moduleId':'M1','weekId':'W1','title':'Reading of Week 1','moduleTitle':'Synthetic module'}}
        token = signing.dumps(claims,salt=time_tracking.TRACKING_SALT,compress=True)
        owned_timing.start({'trackingToken':token},claims,self.at)
        return token,claims

    def save(self, session, spans=None, seconds=60, active=False):
        token,claims=session
        try:
            return owned_timing.record(token,claims,self.at,intervals=[[0,60000]] if spans is None else spans,
                active=active, now=self.at+timedelta(seconds=seconds),producer='synthetic-client')
        finally:
            connections.close_all()

    def totals(self):
        with raw() as db:
            return [db.execute('SELECT coalesce(sum(actual_seconds),0) FROM "Learner".'+name).fetchone()[0]
                for name in ('learner_progress_entries','learner_activity_sources','learner_activity_reporting_segments')]

    def test_replay_is_atomic_and_idempotent_in_all_three_hour_stores(self):
        session=self.session()
        self.assertEqual(self.save(session)['weeklySeconds'],60)
        self.assertEqual(self.save(session)['weeklySeconds'],60)
        self.assertEqual(self.totals(),[60,60,60])

    def test_concurrent_same_signed_session_and_different_sessions_never_duplicate(self):
        for same in (True,False):
            with self.subTest(same=same):
                first=self.session(); second=first if same else self.session()
                barrier=threading.Barrier(2)
                def submit(session):
                    barrier.wait()
                    try: return self.save(session)
                    except time_tracking.TrackingSessionError as error:
                        self.assertEqual(error.code,'timing_busy')
                        return None
                with ThreadPoolExecutor(max_workers=2) as pool:
                    outcomes=list(pool.map(submit,(first,second)))
                for session,outcome in zip((first,second),outcomes):
                    if outcome is None: self.save(session)  # Explicit replay of retained exact intervals.
                self.assertEqual(self.totals(),[60,60,60])

    def test_activity_leases_exclude_reading_and_other_activity_grants(self):
        page=self.session(); activity=self.session('video'); other=self.session('component')
        self.save(activity,[],seconds=0,active=True)
        self.save(other,[],seconds=0,active=True)
        self.assertEqual(self.save(activity,[[0,30000]],seconds=30)['verifiedSeconds'],30)
        self.assertEqual(self.save(other,[[0,30000]],seconds=30)['verifiedSeconds'],0)
        self.assertEqual(self.save(page)['verifiedSeconds'],30)
        self.assertEqual(self.totals(),[30,30,30])

    def test_signed_month_rolls_back_grants_and_exact_replay_recovers(self):
        session=self.session()
        with raw() as db:
            before=db.execute('SELECT windows FROM learner_activity_timing_drafts').fetchall()
            db.execute('INSERT INTO "Learner".learner_monthly_signatures VALUES(1,\'2026-12\',true)')
        with self.assertRaises(ServiceError) as failure: self.save(session)
        self.assertEqual(failure.exception.code,'month_signed')
        self.assertEqual(self.totals(),[0,0,0])
        with raw() as db:
            self.assertEqual(db.execute('SELECT windows FROM learner_activity_timing_drafts').fetchall(),before)
            db.execute('DELETE FROM "Learner".learner_monthly_signatures')
        self.assertEqual(self.save(session)['weeklySeconds'],60)

    def test_signed_month_existing_receipt_replay_changes_nothing(self):
        session=self.session(); self.save(session)
        with raw() as db: db.execute('INSERT INTO "Learner".learner_monthly_signatures VALUES(1,\'2026-12\',true)')
        self.assertEqual(self.save(session)['weeklySeconds'],60)
        self.assertEqual(self.totals(),[60,60,60])

    def test_nowait_signing_row_contention_rolls_back_observation(self):
        session=self.session()
        with raw() as holder:
            holder.execute('BEGIN')
            holder.execute('SELECT id FROM enrolment."Created_users" WHERE id=201 FOR UPDATE')
            with self.assertRaises(OperationalError) as failure: self.save(session)
            self.assertEqual(failure.exception.__cause__.sqlstate,'55P03')
            self.assertEqual(self.totals(),[0,0,0])
            holder.execute('ROLLBACK')
        self.assertEqual(self.save(session)['weeklySeconds'],60)

    def test_advisory_contention_fails_fast_without_losing_interval(self):
        session=self.session(); owner=timing_ownership.identity('commercial','201')
        with raw() as holder:
            holder.execute('BEGIN')
            holder.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',['timing:'+owner])
            started=time.perf_counter()
            with self.assertRaises(time_tracking.TrackingSessionError) as failure: self.save(session)
            elapsed=time.perf_counter()-started
            self.assertEqual(failure.exception.code,'timing_busy')
            self.assertLess(elapsed,1)
            metrics['isolated_busy_response_seconds']=round(elapsed,4)
            holder.execute('ROLLBACK')
        self.assertEqual(self.save(session)['weeklySeconds'],60)

    def test_slow_assignment_preflight_does_not_hold_timing_lock(self):
        session=self.session(); entered=threading.Event(); release=threading.Event()
        def scope(*args):
            self.assertFalse(connections['enrolment'].in_atomic_block)
            entered.set()
            self.assertTrue(release.wait(3))
        self.scope.side_effect=scope
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(self.save,session)
            self.assertTrue(entered.wait(3))
            try:
                with raw() as db:
                    db.execute('BEGIN')
                    self.assertTrue(db.execute('SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))',
                        ['timing:'+timing_ownership.identity('commercial','201')]).fetchone()[0])
                    db.execute('ROLLBACK')
            finally: release.set()
            self.assertEqual(future.result(timeout=3)['weeklySeconds'],60)

    def test_signature_identity_and_assignment_fail_before_evidence_changes(self):
        token,claims=self.session()
        for changed,learner in ((token+'tampered','201'),(token,'202')):
            with self.assertRaises(time_tracking.TrackingSessionError):
                time_tracking.load_tracking_claims(changed,activity_kind='weekly_reading',activity_id=claims['activityId'],
                    learner_kind='commercial',learner_id=learner,allow_expired=True)
        self.scope.side_effect=ServiceError('Unassigned','not_found',404)
        with self.assertRaises(ServiceError): self.save((token,claims))
        self.assertEqual(self.totals(),[0,0,0])

    def test_other_learner_namespace_and_type_change_do_not_cross_credit(self):
        first=self.session('component')
        other=self.session('component','apprenticeship','202')
        self.save(first,[],0,True); self.save(other,[],0,True)
        self.assertEqual(self.save(first)['verifiedSeconds'],60)
        self.assertEqual(self.save(other)['verifiedSeconds'],60)
        self.assertEqual(timing_ownership.identity('commercial','201'),timing_ownership.identity('apprenticeship','201'))

    def test_checkpoint_locks_and_writes_each_ownership_day_once(self):
        session=self.session(); statements=[]
        def trace(execute,sql,params,many,context):
            statements.append(sql)
            return execute(sql,params,many,context)
        with connections['enrolment'].execute_wrapper(trace): self.save(session)
        self.assertEqual(sum('pg_try_advisory_xact_lock' in sql for sql in statements),1)
        self.assertEqual(sum(sql.startswith('UPDATE learner_activity_timing_drafts') for sql in statements),1)

    def test_http_busy_receipts_and_ownership_denial_do_not_consume_intervals(self):
        token,claims=self.session()
        request=RequestFactory().post('/learner_api/time-tracking/ownership/?kind=commercial&learnerId=201',
            data=json.dumps(dict(trackingToken=token,activityKind='weekly_reading',activityId=claims['activityId'],
                intervals=[[0,60000]],active=False,producer='synthetic-client')),content_type='application/json')
        account=SimpleNamespace(role='learner',subject_id=201)
        request.login_account=account
        with patch('login.permissions._auth_gate_enabled',return_value=True), \
             patch('login.permissions.authenticate_request',return_value=account), \
             patch('learner_api.owned_timing.timezone.now',return_value=self.at+timedelta(seconds=60)):
            for lock in ('advisory','signing'):
                with raw() as db:
                    db.execute('BEGIN')
                    if lock=='advisory':
                        db.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                            ['timing:'+timing_ownership.identity('commercial','201')])
                    else: db.execute('SELECT id FROM enrolment."Created_users" WHERE id=201 FOR UPDATE')
                    try:
                        response=owned_timing.observations(request)
                        self.assertEqual(response.status_code,409)
                        self.assertEqual(json.loads(response.content)['code'],'timing_busy')
                        self.assertEqual(self.totals(),[0,0,0])
                    finally: db.execute('ROLLBACK')
            account.subject_id=202
            self.assertEqual(owned_timing.observations(request).status_code,404)
            account.subject_id=201
            self.assertEqual(owned_timing.observations(request).status_code,200)
            self.assertEqual(owned_timing.observations(request).status_code,200)
            self.assertEqual(self.totals(),[60,60,60])

    def test_busy_start_rolls_back_its_persistent_draft(self):
        with raw() as db, patch('learner_api.time_tracking.enforce_component_access_window'), \
             patch('learner_api.time_tracking.tracking_session_already_used',return_value=False), \
             patch('learner_api.time_tracking.timezone.now',return_value=self.at):
            db.execute('BEGIN')
            db.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                ['timing:'+timing_ownership.identity('commercial','201')])
            args=dict(activity_kind='component',activity_id='ACTIVITY',learner_kind='commercial',
                learner_id='201',counting_mode='visible_page',persistent=True,ownership=True)
            try:
                with self.assertRaises(time_tracking.TrackingSessionError) as raised:
                    time_tracking.issue_tracking_session(**args)
                self.assertEqual(raised.exception.code,'timing_busy')
                self.assertEqual(db.execute('SELECT count(*) FROM learner_activity_timing_drafts').fetchone()[0],0)
            finally: db.execute('ROLLBACK')
            session=time_tracking.issue_tracking_session(**args)
            self.assertEqual(session['timingProtocol'],1)
            self.assertEqual(db.execute('SELECT count(*) FROM learner_activity_timing_drafts').fetchone()[0],2)

    def test_apprenticeship_reading_uses_the_same_atomic_receipts(self):
        self.owner.update(id=2,enrolment_id=202,learner_type='apprenticeship')
        session=self.session(kind='apprenticeship',learner='202')
        self.assertEqual(self.save(session)['weeklySeconds'],60)
        self.assertEqual(self.save(session)['weeklySeconds'],60)
        self.assertEqual(self.totals(),[60,60,60])

    def test_month_boundary_and_second_month_failure_roll_back_the_whole_checkpoint(self):
        self.at=datetime(2026,12,31,23,59,30,tzinfo=timezone.utc)
        session=self.session()
        with raw() as db:
            db.execute('INSERT INTO "Learner".learner_monthly_signatures VALUES(1,\'2027-01\',true)')
        with self.assertRaises(ServiceError) as raised: self.save(session)
        self.assertEqual(raised.exception.code,'month_signed')
        self.assertEqual(self.totals(),[0,0,0])
        with raw() as db:
            db.execute('DELETE FROM "Learner".learner_monthly_signatures')
        self.assertEqual(self.save(session)['weeklySeconds'],60)
        self.assertEqual(self.save(session)['weeklySeconds'],60)
        with raw() as db:
            self.assertEqual(db.execute('''SELECT reporting_month,actual_seconds FROM "Learner".learner_progress_entries
                ORDER BY reporting_month''').fetchall(),[('2026-12',30),('2027-01',30)])
        self.assertEqual(self.totals(),[60,60,60])

    def test_progress_row_writer_cannot_hold_ownership_while_waiting(self):
        session=self.session()
        self.assertEqual(self.save(session,[[0,30000]],30,True)['weeklySeconds'],30)
        with raw() as db:
            db.execute('BEGIN')
            db.execute('SELECT id FROM "Learner".learner_progress_entries FOR UPDATE')
            try:
                with self.assertRaises(OperationalError) as raised:
                    self.save(session,[[30000,60000]])
                self.assertEqual(raised.exception.__cause__.sqlstate,'55P03')
                self.assertEqual(self.totals(),[30,30,30])
            finally: db.execute('ROLLBACK')
        self.assertEqual(self.save(session,[[30000,60000]])['weeklySeconds'],60)
        self.assertEqual(self.totals(),[60,60,60])

    def test_pg_blocking_pids_identifies_the_exact_advisory_holder(self):
        key='timing:'+timing_ownership.identity('commercial','201')
        waiter_pid=[]; entered=threading.Event()
        def wait_for_owner():
            with raw() as waiting:
                waiting.execute('BEGIN')
                waiter_pid.append(waiting.execute('SELECT pg_backend_pid()').fetchone()[0])
                entered.set()
                waiting.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',[key])
                waiting.execute('ROLLBACK')
        with raw() as holder, ThreadPoolExecutor(max_workers=1) as pool:
            holder.execute('BEGIN')
            holder.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',[key])
            holder_pid=holder.execute('SELECT pg_backend_pid()').fetchone()[0]
            future=pool.submit(wait_for_owner)
            try:
                self.assertTrue(entered.wait(2))
                deadline=time.perf_counter()+2
                with raw() as monitor:
                    while time.perf_counter()<deadline:
                        row=monitor.execute('''SELECT pid,pg_blocking_pids(pid),wait_event_type,wait_event
                            FROM pg_stat_activity WHERE pid=%s''',[waiter_pid[0]]).fetchone()
                        if row and row[1]: break
                        time.sleep(.01)
                self.assertEqual(row[1],[holder_pid])
                self.assertEqual(row[2:],('Lock','advisory'))
                metrics['isolated_blocker']={'holder_pid':holder_pid,'waiter_pid':waiter_pid[0],
                    'blocking_pids':row[1],'wait_event':row[3]}
            finally: holder.execute('ROLLBACK')
            future.result(timeout=2)

    def test_slow_authorization_is_outside_the_measured_ownership_duration(self):
        session=self.session(); acquired=[]
        def slow_scope(*args): time.sleep(.2)
        self.scope.side_effect=slow_scope
        def trace(execute,sql,params,many,context):
            result=execute(sql,params,many,context)
            if 'pg_try_advisory_xact_lock' in sql: acquired.append(time.perf_counter())
            return result
        started=time.perf_counter()
        with connections['enrolment'].execute_wrapper(trace): self.save(session)
        finished=time.perf_counter()
        self.assertEqual(len(acquired),1)
        self.assertGreater(acquired[0]-started,.2)
        metrics['isolated_slow_authorization']={'total_seconds':round(finished-started,4),
            'before_ownership_seconds':round(acquired[0]-started,4),
            'ownership_to_return_seconds':round(finished-acquired[0],4)}

    def test_non_owned_and_out_of_window_intervals_are_rejected(self):
        token,claims=self.session('component')
        with self.assertRaises(time_tracking.TrackingSessionError):
            self.save((token,{**claims,'ownershipVersion':0}))
        with self.assertRaises(timing_ownership.OwnershipError):
            self.save((token,claims),[[0,61000]],60)
        self.assertEqual(self.save((token,claims))['verifiedSeconds'],0)  # Unstarted activity has no lease.

result=unittest.TextTestRunner(stream=sys.stdout,verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(TimingPostgresTests))
connections.close_all()
metrics.update(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),
    database='test_studio_timing',target='owned loopback Docker fixture',production_writes=False)
(ROOT/'docs/frontend-features/studio-timing-locks/postgres-results.json').write_text(json.dumps(metrics,indent=2),encoding='utf-8')
raise SystemExit(not result.wasSuccessful())
