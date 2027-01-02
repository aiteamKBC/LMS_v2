"""Actual PostgreSQL JSON selection and simultaneous leases; providers are mocked."""
from concurrent.futures import ThreadPoolExecutor
import ast
from contextlib import nullcontext
from datetime import timedelta
from io import StringIO
from pathlib import Path
from threading import Barrier, Event
from types import SimpleNamespace
import os
import uuid
from unittest import skipUnless
from unittest.mock import MagicMock, Mock, patch

from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase, override_settings

from .models import CurriculumVideoImport
from . import recording_retry as retry, video_imports
from . import tutor_video_jobs as tutor_jobs


@skipUnless(connection.vendor == 'postgresql', 'Requires a verified disposable PostgreSQL runner.')
class SessionQueuePostgresTests(TestCase):
    databases = {'default'}

    def setUp(self):
        self.assertTrue(connection.settings_dict['NAME'].startswith('test_lms_gate_'))
        with connection.cursor() as cursor:
            cursor.execute('''CREATE TEMP TABLE session_result_jobs (
                live_session_id text PRIMARY KEY,state text NOT NULL DEFAULT 'queued',
                requested_at timestamptz NOT NULL DEFAULT now(),started_at timestamptz,finished_at timestamptz,
                next_attempt_at timestamptz NOT NULL DEFAULT now(),attempts integer NOT NULL DEFAULT 0,
                force_refresh boolean NOT NULL DEFAULT false,lease_id text,last_error text NOT NULL DEFAULT ''
            ) ON COMMIT DROP''')
        tree = ast.parse((Path(__file__).parent / 'session_results.py').read_text(encoding='utf-8-sig'))
        queue = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'queue_sync')
        self.request_sql = next(node.value for node in ast.walk(queue) if isinstance(node, ast.Constant)
            and isinstance(node.value, str) and node.value.startswith('INSERT INTO curriculum.session_result_jobs'))

    def seed(self, key, *, state='queued', force=False, due_minutes=1, age_days=1):
        with connection.cursor() as cursor:
            cursor.execute('''INSERT INTO pg_temp.session_result_jobs
                (live_session_id,state,force_refresh,next_attempt_at,requested_at,attempts,last_error)
                VALUES (%s,%s,%s,now()-%s*interval '1 minute',now()-%s*interval '1 day',3,'old error')''',
                [key, state, force, due_minutes, age_days])

    def row(self, key):
        with connection.cursor() as cursor:
            cursor.execute('SELECT * FROM pg_temp.session_result_jobs WHERE live_session_id=%s', [key])
            return cursor.fetchone()

    def request(self, key):
        with connection.cursor() as cursor:
            cursor.execute(self.request_sql.replace('curriculum.', 'pg_temp.'), [key])
            return cursor.rowcount

    def run_session_job(self, key, *, waiting=False, errors=()):
        from django.http import JsonResponse
        from .management.commands import process_session_results as worker
        from .session_archive import ArchiveResult

        def temporary_queue(execute, sql, params, many, context):
            sql = sql.replace('curriculum.session_result_jobs', 'pg_temp.session_result_jobs')
            return execute(sql, params, many, context)

        archive = ArchiveResult(errors, pending_recordings=['VIDEO'] if waiting else [])
        with connection.execute_wrapper(temporary_queue), \
                patch.object(worker, 'archive_runtime_preflight', return_value='synthetic:instance:1:s3'), \
                patch.object(worker, 'archive_series', return_value=archive), \
                patch.object(worker, 'reconcile_component_links'), \
                patch.object(worker, 'sync_post_lecture_feedback'), \
                patch.object(worker, 'sync_unmatched_attendance'), \
                patch('curriculum_api.meetings.infrastructure.session_attachment_import.sync_series_attachments', return_value=[]), \
                patch('curriculum_api.session_captions.sync_pending_captions'), \
                patch('curriculum_api.views.curriculum_teams_meeting_artifacts',
                      return_value=JsonResponse({'errors': []})) as sync:
            worker.Command(stdout=StringIO()).handle(limit=1, scheduled=False, provision_container=False,
                                                    live_session_ids=[key])
        return sync

    def test_due_queued_job_at_retry_limit_runs_once_without_reopening_failed_or_deferred_jobs(self):
        self.seed('OTHER', due_minutes=20)
        self.seed('DUE', force=True)
        self.seed('FAILED', state='failed')
        self.seed('LATER', due_minutes=-5)
        self.seed('ACTIVE', state='running')
        with connection.cursor() as cursor:
            cursor.execute('UPDATE pg_temp.session_result_jobs SET attempts=8')
        untouched = {key: self.row(key) for key in ('OTHER', 'FAILED', 'LATER', 'ACTIVE')}
        sync = self.run_session_job('DUE')
        sync.assert_called_once()
        self.assertEqual(sync.call_args.args[1], 'DUE')
        self.assertTrue(sync.call_args.args[0].session_result_force)
        self.assertEqual(self.row('DUE')[1], 'complete')
        for key in ('DUE', 'FAILED', 'LATER', 'ACTIVE'):
            self.run_session_job(key).assert_not_called()
        self.assertEqual({key: self.row(key) for key in untouched}, untouched)

    def test_expired_last_attempt_waiting_for_video_can_finish_on_next_due_pass(self):
        self.seed('STALE', state='running', due_minutes=121)
        with connection.cursor() as cursor:
            cursor.execute('UPDATE pg_temp.session_result_jobs SET attempts=8')
        self.run_session_job('STALE', waiting=True).assert_called_once()
        with connection.cursor() as cursor:
            cursor.execute('SELECT state, attempts, next_attempt_at>now(), last_error FROM pg_temp.session_result_jobs')
            self.assertEqual(cursor.fetchone(), ('queued', 7, True, ''))
        self.run_session_job('STALE').assert_not_called()
        with connection.cursor() as cursor:
            cursor.execute('UPDATE pg_temp.session_result_jobs SET next_attempt_at=now()')
        self.run_session_job('STALE').assert_called_once()
        self.assertEqual(self.row('STALE')[1], 'complete')

    def test_reclaimed_job_with_an_archive_error_keeps_the_failure_and_retry_limit(self):
        from django.core.management.base import CommandError

        self.seed('STALE', state='running', due_minutes=121)
        with connection.cursor() as cursor:
            cursor.execute('UPDATE pg_temp.session_result_jobs SET attempts=8')
        with self.assertRaises(CommandError):
            self.run_session_job('STALE', waiting=True, errors=['Video review required'])
        with connection.cursor() as cursor:
            cursor.execute('SELECT state, attempts, next_attempt_at>now(), last_error FROM pg_temp.session_result_jobs')
            self.assertEqual(cursor.fetchone(), ('failed', 8, True, 'Video review required'))
            cursor.execute('UPDATE pg_temp.session_result_jobs SET next_attempt_at=now()')
        self.run_session_job('STALE').assert_not_called()

    def test_waiting_batch_cannot_starve_a_later_unprocessed_session(self):
        from .management.commands import process_session_results as worker
        for index in range(10):
            self.seed(f'WAIT-{index}', due_minutes=1, age_days=10)
        self.seed('FRESH', due_minutes=2, age_days=0)
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.fetchone.return_value = None
        with patch.object(worker, 'connections', {'default': SimpleNamespace(cursor=lambda: cursor)}), \
                patch.object(worker, 'archive_runtime_preflight', return_value='synthetic:instance:1:s3'), \
                patch.object(worker.transaction, 'atomic', side_effect=nullcontext), \
                patch('curriculum_api.session_captions.sync_pending_captions'):
            worker.Command(stdout=StringIO()).handle(limit=10, scheduled=False, provision_container=False)
        query, params = cursor.execute.call_args.args
        with connection.cursor() as actual:
            actual.execute(query.replace('curriculum.', 'pg_temp.'), params)
            self.assertEqual(actual.fetchone(), ('FRESH', False))

    def test_manual_refresh_upgrades_waiting_work_without_changing_another_session(self):
        self.seed('WAIT')
        self.seed('OTHER')
        other = self.row('OTHER')
        self.assertEqual(self.request('WAIT'), 1)
        with connection.cursor() as cursor:
            cursor.execute('''SELECT state,force_refresh,attempts,last_error,
                requested_at=now(),next_attempt_at=now() FROM pg_temp.session_result_jobs WHERE live_session_id='WAIT' ''')
            self.assertEqual(cursor.fetchone(), ('queued', True, 0, '', True, True))
        self.assertEqual(self.row('OTHER'), other)

    def test_duplicate_manual_and_running_requests_keep_the_existing_job(self):
        for state in ('queued', 'running'):
            with self.subTest(state=state):
                self.seed(state, state=state, force=True)
                before = self.row(state)
                self.assertEqual(self.request(state), 0)
                self.assertEqual(self.row(state), before)


@skipUnless(connection.vendor == 'postgresql', 'Requires a verified disposable PostgreSQL runner.')
@override_settings(DATABASE_ROUTERS=[])
class CoachingAdmissionPostgresTests(TransactionTestCase):
    databases = {'default'}

    def setUp(self):
        self.assertTrue(connection.settings_dict['NAME'].startswith('test_lms_gate_'))
        from coach_api.models import CoachingRecordingJob
        self.model=CoachingRecordingJob
        self.owner='coach@example.invalid'
        self.now=retry.clock()

    def make(self, *, kind='evidence', start='2026-10-01T09:00:00+00:00',
             end='2026-10-01T10:00:00+00:00', **values):
        key=uuid.uuid4().hex
        context={'owner':self.owner,'event':key,'start':start,'end':end}
        defaults={'key':key,'kind':kind,'owner_email':self.owner,'context':context,
                  'next_run_at':self.now-timedelta(hours=3),**values}
        return self.model.objects.create(**defaults)

    def test_fresh_occurrence_and_aging_history_both_progress_under_a_backlog(self):
        from coach_api import recordings_jobs as jobs
        for _ in range(30):
            old=self.make(state='idle',last_success_at=self.now-timedelta(days=3))
            self.model.objects.filter(pk=old.pk).update(updated_at=old.last_success_at)
        fresh=self.make(start=(self.now-timedelta(hours=2)).isoformat(),
            end=(self.now-timedelta(hours=1)).isoformat(),state='queued',next_run_at=self.now)
        self.assertEqual(jobs.claim_job(('evidence',)).pk,fresh.pk)
        recovered=jobs.claim_job(('evidence',),prefer_overdue=True)
        self.assertIsNotNone(recovered)
        self.assertNotEqual(recovered.pk,fresh.pk)

    def test_cutover_scope_keeps_an_overlapping_calendar_and_excludes_old_evidence(self):
        from coach_api import recordings_jobs as jobs
        from datetime import datetime,timezone
        boundary=datetime(2026,11,26,tzinfo=timezone.utc)
        old=self.make(state='queued')
        calendar=self.make(kind='calendar',start='2026-11-01T00:00:00+00:00',end='2026-12-01T00:00:00+00:00')
        self.assertEqual(jobs.claim_job(('calendar','evidence'),not_before=boundary).pk,calendar.pk)
        old.refresh_from_db();self.assertEqual(old.state,'queued')

    def test_cutover_filter_never_excludes_other_owners_from_the_global_budget(self):
        from coach_api import recordings_jobs as jobs
        from datetime import datetime,timezone
        for _ in range(2):
            self.make(state='running',owner_email='other@example.invalid',
                lease_until=self.now+timedelta(minutes=10),next_run_at=self.now+timedelta(minutes=10))
        new=self.make(start='2026-11-27T09:00:00+00:00',end='2026-11-27T10:00:00+00:00',state='queued')
        self.assertIsNone(jobs.claim_job(('evidence',),owner=self.owner,
            not_before=datetime(2026,11,26,tzinfo=timezone.utc)))
        new.refresh_from_db();self.assertEqual(new.state,'queued')


@skipUnless(connection.vendor == 'postgresql', 'Requires a verified disposable PostgreSQL runner.')
class TutorAdmissionPostgresTests(TransactionTestCase):
    databases = {'default'}

    def setUp(self):
        self.config = {'enabled':True,'activated_at':(retry.clock()-timedelta(days=1)).isoformat(),
            'region':'eu-west-2','cluster':'synthetic-cluster','max_running':1,
            'task_definition':'arn:aws:ecs:eu-west-2:123456789012:task-definition/synthetic-tutor:1',
            'network':{'awsvpcConfiguration':{'subnets':['subnet-synthetic'],
                'securityGroups':['sg-synthetic'],'assignPublicIp':'DISABLED'}}}
        CurriculumVideoImport.objects.create(pk=tutor_jobs.POLICY_ID,target_kind=tutor_jobs.POLICY_KIND,
            fingerprint=uuid.uuid4().hex,status=tutor_jobs.JOURNAL_STATUS,scope=self.config)

    def asset(self):
        return CurriculumVideoImport.objects.create(target_kind='live_session',target_id='synthetic-series',
            component_id=uuid.uuid4().hex,fingerprint=uuid.uuid4().hex,
            source_url='https://graph.microsoft.com/synthetic',source_at_start='https://graph.microsoft.com/synthetic')

    def test_concurrent_distinct_recordings_cannot_exceed_the_paid_task_limit(self):
        assets=[self.asset(),self.asset()]
        for asset in assets:tutor_jobs._job(asset,self.config)
        barrier=Barrier(3,timeout=15)
        def admit(asset):
            close_old_connections()
            try:
                barrier.wait()
                return tutor_jobs.dispatch(asset,self.config).scope['state']
            finally:
                close_old_connections()
        aws=Mock()
        aws.run_task.return_value={'tasks':[{'taskArn':'synthetic-task'}]}
        with patch.object(tutor_jobs,'_ecs',return_value=aws),ThreadPoolExecutor(2) as pool:
            results=[pool.submit(admit,asset) for asset in assets]
            barrier.wait()
            states=[future.result(timeout=20) for future in results]
        self.assertCountEqual(states,['waiting','launching'])
        aws.run_task.assert_called_once()
        self.assertEqual(CurriculumVideoImport.objects.filter(target_kind=tutor_jobs.JOB_KIND,
            scope__state__in=['launching','running']).count(),1)

    def test_postgres_stop_capture_keeps_both_operational_and_privacy_hold_evidence(self):
        operational=tutor_jobs._job(self.asset(),self.config)
        operational.scope.update(state='review_required',reason='provider_access_requires_review',task_arn='operational-task')
        operational.save()
        privacy=tutor_jobs._job(self.asset(),self.config)
        privacy.scope.update(state='review_required',reason='face_inside_shared_content',task_arn='privacy-task')
        privacy.save()
        aws=Mock()
        aws.describe_tasks.side_effect=lambda **kw: {'tasks':[{'taskArn':kw['tasks'][0],'lastStatus':'STOPPED'}]}
        with patch.object(tutor_jobs,'_ecs',return_value=aws),patch.dict(os.environ,TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertEqual(tutor_jobs.reconcile_jobs(),2)
        self.assertEqual(aws.describe_tasks.call_count,2)
        self.assertCountEqual([call.kwargs['tasks'][0] for call in aws.describe_tasks.call_args_list],
                              ['operational-task','privacy-task'])
        operational.refresh_from_db();privacy.refresh_from_db()
        self.assertEqual(operational.scope['stopped_task']['task_arn'],'operational-task')
        self.assertEqual(privacy.scope['stopped_task']['task_arn'],'privacy-task')
        self.assertEqual(privacy.scope['state'],'review_required')
        self.assertEqual(privacy.scope['reason'],'face_inside_shared_content')
        aws.run_task.assert_not_called()

    def test_unconfirmed_task_cooldown_does_not_starve_an_older_repaired_import(self):
        older=tutor_jobs._job(self.asset(),self.config)
        older.scope.update(state='review_required',reason='shared_content_not_confirmed',task_arn='stopped-task')
        older.save()
        newer=tutor_jobs._job(self.asset(),self.config)
        newer.scope.update(state='review_required',reason='shared_content_not_confirmed',task_arn='unconfirmed-task')
        newer.save()
        fixed={**self.config,'task_definition':self.config['task_definition'].rsplit(':',1)[0]+':2'}
        fixed['review_recovery']={'from_task_definition':self.config['task_definition'],
            'to_task_definition':fixed['task_definition'],'reasons':['shared_content_not_confirmed']}
        control=CurriculumVideoImport.objects.get(pk=tutor_jobs.POLICY_ID)
        control.scope=fixed;control.save()
        aws=Mock()
        aws.describe_tasks.side_effect=lambda **kw: ({'tasks':[],'failures':[{'arn':'unconfirmed-task','reason':'MISSING'}]}
            if kw['tasks']==['unconfirmed-task'] else {'tasks':[{'taskArn':'stopped-task','lastStatus':'STOPPED'}]})
        with patch.object(tutor_jobs,'_ecs',return_value=aws),patch.dict(os.environ,TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertEqual(tutor_jobs.resume_repaired_jobs(limit=1),0)
            self.assertEqual(tutor_jobs.resume_repaired_jobs(limit=1),1)
        newer.refresh_from_db();older.refresh_from_db()
        self.assertEqual(newer.scope['state'],'review_required')
        self.assertEqual(older.scope['state'],'waiting')
        self.assertIn('recovery_check_after',newer.scope)
        aws.run_task.assert_not_called()

    def test_secret_only_repair_is_selected_by_the_postgres_json_query(self):
        asset=self.asset()
        job=tutor_jobs._job(asset,self.config)
        job.scope.update(state='review_required',reason='provider_access_requires_review',
                         task_arn='stopped-task',secrets_version='old-version')
        job.save()
        aws=Mock()
        aws.describe_tasks.return_value={'tasks':[{'taskArn':'stopped-task','lastStatus':'STOPPED'}]}
        with patch.object(tutor_jobs,'_ecs',return_value=aws),patch.dict(os.environ,
                TUTOR_VIDEO_DISPATCH_ENABLED='true',APP_SECRETS_VERSION='fixed-version'):
            self.assertEqual(tutor_jobs.resume_repaired_jobs(),1)
        job.refresh_from_db();asset.refresh_from_db()
        self.assertEqual(job.scope['secrets_version'],'fixed-version')
        self.assertEqual(job.scope['task_definition'],self.config['task_definition'])
        self.assertTrue(retry.due(asset))
        self.assertNotEqual(asset.status,'ready')
        aws.run_task.assert_not_called()

    def test_eight_simultaneous_recordings_admit_six_global_slots_and_keep_two_waiting(self):
        self.config['max_running']=6
        assets=[self.asset() for _ in range(8)]
        # Series/module scope must never turn the global paid-task ceiling into
        # six slots per lecture, owner or worker invocation.
        for index,asset in enumerate(assets):
            asset.target_id=f'synthetic-series-{index}'
            asset.save(update_fields=['target_id'])
            tutor_jobs._job(asset,self.config)
        barrier=Barrier(9,timeout=30)
        def admit(asset):
            close_old_connections()
            try:
                barrier.wait()
                return tutor_jobs.dispatch(asset,self.config).scope['state']
            finally:
                close_old_connections()
        aws=Mock()
        aws.run_task.side_effect=lambda **kwargs: {'tasks':[{'taskArn':'synthetic-'+kwargs['clientToken']}]}
        with patch.object(tutor_jobs,'_ecs',return_value=aws),ThreadPoolExecutor(8) as pool:
            futures=[pool.submit(admit,asset) for asset in assets]
            barrier.wait()
            states=[future.result(timeout=30) for future in futures]
        self.assertEqual(states.count('launching'),6)
        self.assertEqual(states.count('waiting'),2)
        self.assertEqual(aws.run_task.call_count,6)
        self.assertEqual(len({call.kwargs['clientToken'] for call in aws.run_task.call_args_list}),6)
        self.assertEqual(CurriculumVideoImport.objects.filter(target_kind=tutor_jobs.JOB_KIND,
            scope__state__in=['launching','running']).count(),6)

    def test_two_simultaneous_admissions_of_one_recording_start_only_one_processor(self):
        self.config['max_running']=6
        asset=self.asset()
        tutor_jobs._job(asset,self.config)
        barrier=Barrier(3,timeout=15)
        def admit():
            close_old_connections()
            try:
                barrier.wait()
                return tutor_jobs.dispatch(asset,self.config).pk
            finally:
                close_old_connections()
        aws=Mock()
        aws.run_task.return_value={'tasks':[{'taskArn':'synthetic-task'}]}
        aws.describe_tasks.return_value={'tasks':[{'taskArn':'synthetic-task','lastStatus':'RUNNING'}]}
        with patch.object(tutor_jobs,'_ecs',return_value=aws),ThreadPoolExecutor(2) as pool:
            futures=[pool.submit(admit) for _ in range(2)]
            barrier.wait()
            keys=[future.result(timeout=20) for future in futures]
        self.assertEqual(keys[0],keys[1])
        self.assertEqual(CurriculumVideoImport.objects.filter(target_kind=tutor_jobs.JOB_KIND).count(),1)
        # Concurrent retries may repeat the same idempotent RunTask request if
        # its ARN has not been journalled yet; never use a second launch token.
        self.assertEqual(len({call.kwargs['clientToken'] for call in aws.run_task.call_args_list}),1)


@skipUnless(connection.vendor == 'postgresql', 'Requires a verified disposable PostgreSQL runner.')
class RecordingRetryPostgresTests(TransactionTestCase):
    databases = {'default'}

    def asset(self, **values):
        defaults = dict(target_kind='live_session', target_id='series', component_id=str(uuid.uuid4()),
                        fingerprint=uuid.uuid4().hex, title='Synthetic recording', source_url='https://graph.microsoft.com/synthetic',
                        source_at_start='https://graph.microsoft.com/synthetic', scope={}, status='failed',
                        video_id='11111111-2222-3333-4444-555555555555')
        return CurriculumVideoImport.objects.create(**{**defaults, **values})

    def test_postgres_selects_due_failure_before_limit_and_keeps_series_scope(self):
        self.asset(scope={'recording_retry': {'next_at': retry._stamp(retry.clock() + timedelta(hours=1)), 'failures': 8}})
        due = self.asset(target_id='selected')
        other = self.asset(target_id='other')
        with patch.object(video_imports, 'process') as process:
            self.assertEqual(retry.run_pending(limit=1, kinds=('live_session',), series_ids=['selected']), 1)
        process.assert_called_once_with(due.pk)
        other.refresh_from_db(); self.assertEqual(other.status, 'failed')

    def test_two_workers_can_only_transfer_the_same_recording_once(self):
        asset = self.asset()
        claimed, release = Event(), Event()

        def transfer(row, **kwargs):
            claimed.set()
            if not release.wait(timeout=15):
                raise RuntimeError('Synthetic worker did not release its transfer')
            row.status = 'ready'

        def process():
            close_old_connections()
            try:
                return video_imports.process(asset.pk).status
            finally:
                close_old_connections()

        with patch('curriculum_api.session_bunny.transfer_recording', side_effect=transfer) as move, \
                patch('curriculum_api.session_bunny.publish_outcome'), ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(process)
            try:
                self.assertTrue(claimed.wait(timeout=15))
                self.assertEqual(pool.submit(process).result(timeout=15), 'uploading')
            finally:
                release.set()
            self.assertEqual(first.result(timeout=15), 'ready')
        self.assertEqual(move.call_count, 1)
        asset.refresh_from_db()
        self.assertEqual(asset.status, 'ready')
        self.assertIsNone(asset.lease_until)
        self.assertEqual(asset.video_id, '11111111-2222-3333-4444-555555555555')
        self.assertEqual(CurriculumVideoImport.objects.count(), 1)

    def test_expired_process_lease_recovers_same_guid_after_restart(self):
        asset = self.asset(status='uploading', lease_until=retry.clock() - timedelta(seconds=1))
        def transfer(row, **kwargs): row.status = 'ready'
        with patch('curriculum_api.session_bunny.transfer_recording', side_effect=transfer), \
                patch('curriculum_api.session_bunny.publish_outcome'):
            self.assertEqual(retry.run_pending(kinds=('live_session',)), 1)
        asset.refresh_from_db()
        self.assertEqual(asset.status, 'ready')
        self.assertEqual(asset.video_id, '11111111-2222-3333-4444-555555555555')
        self.assertNotIn('recording_retry', asset.scope)

    def test_different_coaches_claim_one_physical_original_under_concurrency(self):
        self.assert_shared_fetch('different-coaches')

    def test_same_occurrence_aliases_still_claim_one_original_under_concurrency(self):
        self.assert_shared_fetch('same-occurrence')

    def test_tutor_and_coach_claim_one_original_across_libraries_under_concurrency(self):
        self.assert_shared_fetch('tutor-and-coach')

    def assert_shared_fetch(self, variant):
        from . import recording_direct_fetch as direct
        from .meetings.infrastructure import shared_recordings as shared
        source = 'https://graph.microsoft.com/v1.0/users/owner/onlineMeetings/meeting/recordings/file/content'
        assets = [self.asset(target_kind='coach_recording', target_id='occurrence-'+str(index),
            source_url=source, source_at_start=source, library_id='999001',
            collection_id='aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee', video_id='', status='queued',
            scope={'owner_email': f'coach{index}@example.invalid', 'event_key': 'event-'+str(index)}) for index in range(2)]
        if variant == 'same-occurrence':
            assets[1].scope = dict(assets[0].scope)
            assets[1].save(update_fields=['scope'])
        elif variant == 'tutor-and-coach':
            assets[1].target_kind, assets[1].library_id = 'live_session', '999002'
            assets[1].scope = {'module_id': 'module', 'series_id': 'series', 'occurrence_id': 'lecture',
                'programme_id': 'programme', 'cohort_id': 'cohort', 'group_id': 'group'}
            assets[1].save(update_fields=['target_kind', 'library_id', 'scope'])
        barrier = Barrier(2, timeout=15)
        def resolve(*args):
            barrier.wait()
            return 'https://tenant.sharepoint.com/synthetic', {'drive': 'drive', 'item': 'item', 'version': 'v1', 'size': 1000000}
        clients = {library: Mock(library_id=library) for library in ('999001', '999002')}
        for client in clients.values(): client.find_import.return_value = None
        def transfer(asset):
            close_old_connections()
            try: return direct.transfer_direct(asset, clients[asset.library_id], source, {})
            finally: close_old_connections()
        with patch.dict(os.environ, {'BUNNY_COACH_STREAM_LIBRARY_ID': '999001', 'BUNNY_LIVE_STREAM_LIBRARY_ID': '999002'}), \
                patch.object(direct, 'resolve_source', side_effect=resolve), \
                patch('curriculum_api.meetings.infrastructure.live_recording_routing.find_existing_recording', return_value=None), \
                patch('coach_api.views.microsoft_graph_token', return_value='synthetic'), ThreadPoolExecutor(2) as pool:
            outcomes = [pool.submit(transfer, asset) for asset in assets]
            for future in outcomes: self.assertIsNone(future.result(timeout=25))
        self.assertEqual(sum(client.request.call_count for client in clients.values()), 1)
        self.assertEqual(CurriculumVideoImport.objects.filter(target_kind=shared.KIND).count(), 1)
        saved = list(CurriculumVideoImport.objects.filter(target_kind__in=shared.KINDS))
        self.assertEqual(len({asset.scope[shared.OWNER] for asset in saved}), 1)
        self.assertEqual(sum(bool(asset.scope.get(direct.PENDING)) for asset in saved), 1)
