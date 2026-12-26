"""SQLite journal integration; ECS, Microsoft and Bunny are all test doubles."""
from datetime import timedelta
import hashlib
import uuid
from unittest.mock import Mock, patch

from django.test import TestCase
from django.utils import timezone

from ...bunny_stream import MissingBunnyCredential, VideoImportError
from ...models import CurriculumVideoImport
from ... import tutor_video_jobs as jobs
from ...tutor_video_policy import VERSION, binding

VIDEO = '11111111-2222-4333-8444-555555555555'


class TutorVideoJobsTests(TestCase):
    def setUp(self):
        self.config = {'enabled': True, 'activated_at': (timezone.now()-timedelta(minutes=1)).isoformat(),
                       'region': 'eu-west-2', 'cluster': 'example-cluster', 'max_running': 1,
                       'task_definition': 'arn:aws:ecs:eu-west-2:123456789012:task-definition/example-tutor:1',
                       'network': {'awsvpcConfiguration': {'subnets': ['subnet-123'], 'securityGroups': ['sg-123'],
                                                          'assignPublicIp': 'DISABLED'}}}
        self.control = CurriculumVideoImport.objects.create(pk=jobs.POLICY_ID, target_kind=jobs.POLICY_KIND,
            fingerprint=hashlib.sha256(b'example-policy').hexdigest(), target_id='', component_id='',
            title='Example policy', status=jobs.JOURNAL_STATUS, scope=self.config)
        self.asset = CurriculumVideoImport.objects.create(target_kind='live_session', target_id='series', component_id='artifact',
            fingerprint=hashlib.sha256(b'example-import').hexdigest(), title='Example recording',
            source_url='https://graph.microsoft.com/v1.0/users/owner/onlineMeetings/meeting/recordings/recording/content',
            source_at_start='https://graph.microsoft.com/v1.0/users/owner/onlineMeetings/meeting/recordings/recording/content',
            library_id='123', collection_id='example-collection', scope={'occurrence_id': 'occurrence'})
        self.client = Mock()
        self.bunny = patch.object(jobs, 'BunnyStream', return_value=self.client)
        self.bunny.start(); self.addCleanup(self.bunny.stop)
        self.collection = patch('curriculum_api.meetings.infrastructure.bunny_module_collections.recording_collection')
        self.collection_mock = self.collection.start(); self.addCleanup(self.collection.stop)
        self.aws = Mock()
        self.aws.run_task.return_value = {'tasks': [{'taskArn': 'arn:aws:ecs:eu-west-2:123456789012:task/example/one'}]}
        self.ecs = patch.object(jobs, '_ecs', return_value=self.aws)
        self.ecs.start(); self.addCleanup(self.ecs.stop)

    def transfer(self):
        return jobs.transfer_if_required(self.asset, {}, self.asset.source_at_start)

    def held_import(self):
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='false'):
            self.transfer()
        self.asset.status = 'failed'
        self.asset.scope['recording_retry'] = {'failures': 223}
        self.asset.save()
        job = CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        job.scope.update(state='review_required', reason='shared_content_not_confirmed')
        job.save()
        return job

    def test_privacy_hold_does_not_spend_retry_budget_or_starve_next_recording(self):
        from curriculum_api.recording_retry import run_pending
        job = self.held_import()
        next_asset = CurriculumVideoImport.objects.create(
            target_kind='live_session', target_id='series', component_id='next',
            title='Next part', fingerprint=uuid.uuid4().hex, status='queued')
        with patch('curriculum_api.video_imports.process') as process:
            self.assertEqual(run_pending(1, kinds=('live_session',), series_ids=['series']), 1)
            process.assert_called_once_with(next_asset.pk)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.scope['recording_retry'], {'failures': 223})
        self.assertIsNone(self.asset.lease_until)
        # The normal recovery path makes a repaired job eligible immediately.
        job.scope.update(state='waiting', reason='')
        job.save()
        with patch('curriculum_api.video_imports.process') as process:
            self.assertEqual(run_pending(), 2)
            process.assert_any_call(self.asset.pk)

    def test_new_hold_publishes_one_delay_and_retries_failed_publication_without_encoding(self):
        from curriculum_api import recording_retry, session_bunny

        job = self.held_import()
        self.asset.status = 'processing'
        self.asset.scope['recording_retry'] = {'failures': 0}
        self.asset.save()
        now = timezone.now()
        states = []

        def transfer(asset, **kwargs):
            jobs.transfer_if_required(asset, {}, asset.source_at_start)

        def publish(asset):
            states.append(asset.status)
            if len(states) == 1:
                raise RuntimeError('Synthetic publication outage')

        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'), \
                patch.object(session_bunny, 'transfer_recording', side_effect=transfer), \
                patch.object(session_bunny, 'publish_outcome', side_effect=publish), \
                patch.object(recording_retry, 'clock', return_value=now) as clock:
            self.assertEqual(recording_retry.run_pending(), 1)
            self.assertEqual(states, ['failed'])
            self.assertEqual(recording_retry.run_pending(), 0)
            clock.return_value = now + timedelta(hours=2)
            self.assertEqual(recording_retry.run_pending(), 1)
            self.assertEqual(states, ['failed', 'failed'])
            clock.return_value = now + timedelta(hours=4)
            self.assertEqual(recording_retry.run_pending(), 0)
        self.asset.refresh_from_db()
        job.refresh_from_db()
        self.assertEqual(self.asset.status, 'failed')
        self.assertIn('privacy review', self.asset.error)
        self.assertIsNone(self.asset.lease_until)
        self.assertEqual(job.scope['state'], 'review_required')
        self.aws.run_task.assert_not_called()
        self.client.upload.assert_not_called()

    def test_expired_parent_lease_cannot_strand_the_first_review_notice(self):
        from curriculum_api.recording_retry import run_pending
        self.held_import()
        self.asset.lease_until = timezone.now() + timedelta(minutes=5)
        self.asset.save()
        with patch('curriculum_api.video_imports.process') as process:
            self.assertEqual(run_pending(), 0)
            self.asset.lease_until = timezone.now() - timedelta(minutes=1)
            self.asset.save()
            self.assertEqual(run_pending(), 1)
            process.assert_called_once_with(self.asset.pk)

    def test_reviewed_opening_can_still_reach_the_normal_publisher(self):
        from curriculum_api.recording_retry import run_pending
        from curriculum_api.tutor_video_evidence import PART_KIND
        self.held_import()
        review = CurriculumVideoImport.objects.create(
            target_kind=PART_KIND, target_id=str(self.asset.pk), component_id=self.asset.component_id,
            fingerprint=uuid.uuid4().hex, status=jobs.JOURNAL_STATUS, scope={'binding': 'different'})
        with patch('curriculum_api.video_imports.process') as process:
            self.assertEqual(run_pending(), 0)
            review.scope = {'binding': binding(self.asset)}
            review.save()
            self.assertEqual(run_pending(), 1)
            process.assert_called_once_with(self.asset.pk)

    def test_dispatcher_material_batch_does_not_pick_queued_review(self):
        from curriculum_api import video_imports
        self.held_import()
        self.asset.status = 'queued'
        self.asset.save()
        material = CurriculumVideoImport.objects.create(
            target_kind='module', target_id='module', component_id='material',
            fingerprint=uuid.uuid4().hex, status='queued')
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'), \
                patch('curriculum_api.catalogue.infrastructure.video_changes.capture_pending'), \
                patch.object(video_imports, 'process') as process:
            self.assertEqual(video_imports.run_pending(limit=1), 1)
            process.assert_called_once_with(material.pk)

    def test_hold_is_limited_to_the_exact_parent_and_binding(self):
        from curriculum_api.recording_retry import run_pending
        job = self.held_import()
        self.asset.status = 'queued'
        self.asset.save()
        with patch('curriculum_api.video_imports.process') as process:
            self.assertEqual(run_pending(), 0)
            job.target_id = str(uuid.uuid4())
            job.save()
            self.assertEqual(run_pending(), 1)
            job.target_id = str(self.asset.pk)
            job.scope['binding'] = 'different'
            job.save()
            self.assertEqual(run_pending(), 1)
            self.assertEqual(process.call_count, 2)

    def test_web_process_only_queues_and_never_runs_heavy_work(self):
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='false'):
            self.assertTrue(self.transfer())
        self.assertEqual(self.asset.status, 'processing')
        job = CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        self.assertEqual((job.status, job.scope['state']), ('reserved', 'waiting'))
        self.aws.run_task.assert_not_called()
        self.client.upload.assert_not_called()

    def test_web_without_library_credentials_leaves_publication_to_the_owner(self):
        with patch.object(jobs, 'BunnyStream', side_effect=MissingBunnyCredential('Missing library credential')), \
             patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='false'):
            self.assertTrue(self.transfer())
        self.assertEqual(self.asset.status, 'processing')
        self.assertFalse(CurriculumVideoImport.objects.filter(target_kind=jobs.JOB_KIND).exists())
        self.aws.run_task.assert_not_called()
        self.collection_mock.assert_not_called()

    def test_owning_worker_reports_missing_library_credentials(self):
        with patch.object(jobs, 'BunnyStream', side_effect=MissingBunnyCredential('Missing library credential')), \
             patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            with self.assertRaises(MissingBunnyCredential):
                self.transfer()
        self.aws.run_task.assert_not_called()

    def test_web_poll_does_not_claim_or_rewrite_a_protected_parent(self):
        from ...video_imports import process
        self.asset.status, self.asset.error = 'failed', 'Previous configuration failure'
        self.asset.scope = {**self.asset.scope, 'recording_retry': {'failures': 7,
            'next_at': (timezone.now()-timedelta(seconds=1)).isoformat()}}
        self.asset.save()
        before = CurriculumVideoImport.objects.values().get(pk=self.asset.pk)
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='false'), \
                patch('curriculum_api.session_bunny.transfer_recording') as transfer, \
                patch('curriculum_api.session_bunny.publish_outcome') as publish:
            process(self.asset.pk)
        self.assertEqual(CurriculumVideoImport.objects.values().get(pk=self.asset.pk), before)
        transfer.assert_not_called(); publish.assert_not_called()
        self.collection_mock.assert_not_called()
        self.client.video.assert_not_called()

    def test_sticky_paused_import_is_still_owned_by_the_worker(self):
        self.asset.scope = {'tutor_video_version': VERSION}
        self.asset.save()
        self.control.delete()
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='false'):
            self.assertTrue(jobs.defer_to_worker(self.asset))
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertFalse(jobs.defer_to_worker(self.asset))

    def test_deferred_live_imports_cannot_starve_curriculum_uploads(self):
        from ... import video_imports
        for _ in range(20):
            CurriculumVideoImport.objects.create(target_kind='live_session', target_id='other-series',
                component_id=uuid.uuid4().hex, fingerprint=uuid.uuid4().hex, status='processing',
                source_url=self.asset.source_url, source_at_start=self.asset.source_at_start)
        material = CurriculumVideoImport.objects.create(target_kind='module', target_id='module',
            component_id='material',fingerprint=uuid.uuid4().hex,status='queued')
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='false'), \
                patch('curriculum_api.catalogue.infrastructure.video_changes.capture_pending'), \
                patch.object(video_imports, 'process') as process:
            self.assertEqual(video_imports.run_pending(limit=20), 1)
        process.assert_called_once_with(material.pk)

    def test_malformed_activation_defers_live_rows_without_hiding_other_uploads(self):
        self.control.scope = {'enabled': True, 'activated_at': 'invalid'}
        self.control.save()
        material = CurriculumVideoImport.objects.create(target_kind='module', target_id='module',
            component_id='material',fingerprint=uuid.uuid4().hex,status='queued')
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='false'):
            rows = jobs.exclude_deferred_imports(CurriculumVideoImport.objects.filter(pk__in=[self.asset.pk, material.pk]))
            self.assertEqual(list(rows.values_list('pk', flat=True)), [material.pk])

    def test_coach_and_historical_imports_keep_their_existing_owners(self):
        self.asset.target_kind = 'coach_recording'
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='false'), \
                patch.object(jobs, 'configuration', side_effect=AssertionError('No tutor lookup')):
            self.assertFalse(jobs.defer_to_worker(self.asset))
        self.asset.target_kind = 'live_session'
        self.asset.created_at = timezone.now()-timedelta(days=1)
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='false'):
            self.assertFalse(jobs.defer_to_worker(self.asset))

    def test_dispatch_reuses_token_after_an_ambiguous_response(self):
        self.aws.run_task.side_effect = [TimeoutError(), {'tasks': [{'taskArn': 'arn:example:task'}]}]
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            with self.assertRaisesRegex(VideoImportError, 'could not be confirmed'):
                self.transfer()
            self.assertTrue(self.transfer())
        one, two = self.aws.run_task.call_args_list
        self.assertEqual(one.kwargs['clientToken'], two.kwargs['clientToken'])
        self.assertEqual(CurriculumVideoImport.objects.filter(target_kind=jobs.JOB_KIND).count(), 1)
        self.client.request.assert_not_called()

    def test_coach_does_not_read_tutor_policy_or_change_transfer(self):
        self.asset.target_kind = 'coach_recording'
        with patch.object(jobs, 'configuration', side_effect=AssertionError('No tutor lookup')):
            self.assertFalse(self.transfer())

    def test_six_slots_allow_parallel_lectures_and_the_seventh_waits(self):
        self.config['max_running']=6
        assets=[self.asset]
        for _ in range(6):
            values={field:getattr(self.asset,field) for field in (
                'target_kind','target_id','source_url','source_at_start','library_id','collection_id')}
            assets.append(CurriculumVideoImport.objects.create(**values,
                component_id=uuid.uuid4().hex,fingerprint=uuid.uuid4().hex))
        states=[jobs.dispatch(asset,self.config).scope['state'] for asset in assets]
        self.assertEqual(states,['launching']*6+['waiting'])
        self.assertEqual(self.aws.run_task.call_count,6)
        last=jobs._job(assets[-1],self.config)
        self.assertEqual(last.scope['attempt'],0)
        self.assertNotIn('task_arn',last.scope)

    def test_reconfiguring_capacity_keeps_activation_and_rejects_excessive_limits(self):
        from django.core.management import call_command,CommandError
        from io import StringIO
        cutoff=self.config['activated_at']
        options=dict(enable=True,region=self.config['region'],cluster=self.config['cluster'],
            task_definition=self.config['task_definition'],subnet=['subnet-123'],
            security_group=['sg-123'],stdout=StringIO())
        call_command('configure_tutor_video',max_running=6,**options)
        saved=jobs.configuration()
        self.assertEqual(saved,{**self.config,'max_running':6})
        self.assertEqual(saved['activated_at'],cutoff)
        with self.assertRaises(CommandError):
            call_command('configure_tutor_video',max_running=7,**options)
        self.assertEqual(jobs.configuration(),saved)

    def test_rejected_launch_retries_with_a_new_token(self):
        self.aws.run_task.side_effect = [{'tasks': [], 'failures': [{'reason': 'RESOURCE:CPU'}]},
                                        {'tasks': [{'taskArn': 'arn:example:task'}]}]
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            with self.assertRaisesRegex(VideoImportError, 'could not start'):
                self.transfer()
            self.transfer()
        one, two = self.aws.run_task.call_args_list
        self.assertNotEqual(one.kwargs['clientToken'], two.kwargs['clientToken'])

    def test_task_stopped_before_claim_is_retried_without_duplicate_running_task(self):
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.transfer()
            self.aws.describe_tasks.return_value = {'tasks': [{'lastStatus': 'PENDING'}]}
            self.transfer()
            self.assertEqual(self.aws.run_task.call_count, 1)
            self.aws.describe_tasks.return_value = {'tasks': [{'lastStatus': 'STOPPED'}]}
            self.transfer()
        self.assertEqual(self.aws.run_task.call_count, 2)

    def test_retry_clears_the_stopped_task_identity_before_an_ambiguous_new_launch(self):
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.transfer()
            self.aws.describe_tasks.return_value = {'tasks': [{'lastStatus': 'STOPPED'}]}
            self.aws.run_task.side_effect = [TimeoutError(), {'tasks': [{'taskArn': 'arn:example:new'}]}]
            with self.assertRaises(VideoImportError):
                self.transfer()
            self.transfer()
        calls = self.aws.run_task.call_args_list
        self.assertEqual(calls[-1].kwargs['clientToken'], calls[-2].kwargs['clientToken'])

    def test_an_expired_heartbeat_does_not_release_capacity_for_a_second_running_task(self):
        from copy import deepcopy
        other = deepcopy(self.asset)
        other.pk = uuid.uuid4()
        other.fingerprint = hashlib.sha256(b'other-import').hexdigest()
        other.save(force_insert=True)
        first = jobs._job(other, self.config)
        first.scope['state'] = 'running'
        first.lease_until = timezone.now()-timedelta(minutes=1)
        first.save()
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.transfer()
        self.aws.run_task.assert_not_called()

    def test_historical_tutor_keeps_its_existing_path(self):
        CurriculumVideoImport.objects.filter(pk=self.asset.pk).update(created_at=timezone.now()-timedelta(days=2))
        self.asset.refresh_from_db()
        self.assertFalse(self.transfer())
        self.client.video.assert_not_called()

    def test_disabled_policy_holds_already_activated_new_recordings(self):
        self.control.scope = {**self.config, 'enabled': False}
        self.control.save()
        with self.assertRaisesRegex(VideoImportError, 'paused'):
            self.transfer()
        self.client.upload.assert_not_called()

    def test_existing_raw_or_ambiguous_fetch_is_not_adopted(self):
        self.asset.scope['direct_fetch_requested_at'] = 'saved-attempt'
        with self.assertRaisesRegex(VideoImportError, 'earlier uploader'):
            self.transfer()
        self.client.video.assert_not_called()

    def test_processing_destination_cannot_change_while_pending(self):
        self.transfer()
        self.asset.collection_id = 'different-collection'
        with self.assertRaisesRegex(VideoImportError, 'destination changed'):
            self.transfer()

    def test_running_job_is_not_launched_again(self):
        self.transfer()
        job = CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        job.scope['state'] = 'running'
        job.lease_until = timezone.now()+timedelta(minutes=5)
        job.save()
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.transfer()
        self.aws.run_task.assert_not_called()

    def revision(self, job, *, state='review_required', reason='processing_retries_exhausted'):
        job.scope.update(state=state,reason=reason,attempt=3,task_arn='old-task',
                         prepared_receipt={'output_sha256':'a'*64,'decode_verified':True})
        job.save()
        self.control.scope={**self.config,'task_definition':self.config['task_definition'].rsplit(':',1)[0]+':2'}
        self.control.save()
        self.aws.describe_tasks.return_value={'tasks':[{'lastStatus':'STOPPED'}]}

    def test_fixed_processor_revision_recovers_operational_failure_without_discarding_prepared_output(self):
        self.transfer()
        job=CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        self.revision(job)
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertTrue(self.transfer())
        job.refresh_from_db()
        self.assertEqual(job.scope['attempt'],1)
        self.assertEqual(job.scope['task_definition'],self.control.scope['task_definition'])
        self.assertEqual(job.scope['prepared_receipt']['output_sha256'],'a'*64)
        self.assertEqual(job.scope['revision_recoveries'][0]['attempts'],3)
        self.assertEqual(self.aws.run_task.call_count,1)

    def test_fixed_release_gets_a_fresh_ecs_token_and_lost_response_reuses_it(self):
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.transfer()
            original = self.aws.run_task.call_args.kwargs['clientToken']
            job=CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
            self.revision(job)
            self.aws.run_task.side_effect=TimeoutError('Accepted response was lost')
            with self.assertRaises(VideoImportError):
                self.transfer()
            revised = self.aws.run_task.call_args.kwargs['clientToken']
            self.assertNotEqual(revised,original)
            self.aws.run_task.side_effect=None
            self.transfer()
        self.assertEqual(self.aws.run_task.call_args.kwargs['clientToken'],revised)

    def test_a_deployment_never_bypasses_privacy_review(self):
        self.transfer()
        job=CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        self.revision(job,reason='face_inside_shared_content')
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            with self.assertRaisesRegex(VideoImportError,'privacy review'):
                self.transfer()
        self.aws.run_task.assert_not_called()
        self.aws.describe_tasks.assert_not_called()

    def approve_post_encode(self, reason='prepared_video_frame_metadata_changed', *, legacy=False):
        self.transfer()
        job = CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        self.revision(job, reason=reason)
        job.scope.update(runner_token=uuid.uuid4().hex,
                         started_at=(timezone.now()-timedelta(hours=2)).isoformat(),
                         heartbeat=(timezone.now()-timedelta(hours=1)).isoformat(),
                         encoder_completed=not legacy)
        job.save()
        self.control.scope['review_recovery'] = {
            'from_task_definition': job.scope['task_definition'],
            'to_task_definition': self.control.scope['task_definition'],
            'reasons': [reason], 'allow_legacy_encoder_completion': legacy}
        self.control.save()
        return job

    def test_scoped_recovery_ignores_another_review_on_the_same_old_image(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from io import StringIO
        job = self.approve_post_encode(reason='shared_content_not_confirmed')
        self.asset.status = 'failed'
        self.asset.save()
        options = dict(enable=True, recover_from_task_definition=job.scope['task_definition'],
                       recover_review_reason=['shared_content_not_confirmed'], stdout=StringIO())
        with self.assertRaises(CommandError):
            call_command('configure_tutor_video', recover_import_id=[str(uuid.uuid4())], **options)
        call_command('configure_tutor_video', recover_import_id=[str(self.asset.pk)], **options)
        config = jobs.configuration()
        self.assertTrue(jobs.approved_review_recovery(job, config))
        job.target_id = str(uuid.uuid4())
        self.assertFalse(jobs.approved_review_recovery(job, config))
        job.target_id = str(self.asset.pk)
        job.scope['binding'] = 'changed'
        self.assertFalse(jobs.approved_review_recovery(job, config))
        config['review_recovery']['imports'] = {}
        self.assertFalse(jobs.approved_review_recovery(job, config))
        self.aws.run_task.assert_not_called()

    def test_post_encode_review_requires_explicit_fixed_release_approval(self):
        self.transfer()
        job = CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        self.revision(job, reason='prepared_video_frame_metadata_changed')
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            with self.assertRaisesRegex(VideoImportError,'privacy review'):
                self.transfer()
        self.aws.run_task.assert_not_called()

    def test_approved_review_rechecks_on_the_fixed_revision_without_publishing(self):
        job = self.approve_post_encode()
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.transfer()
        job.refresh_from_db()
        self.assertEqual(job.scope['state'],'launching')
        self.assertEqual(job.scope['revision_recoveries'][0]['reason'],'prepared_video_frame_metadata_changed')
        self.assertEqual(self.asset.video_id,'')
        self.assertNotEqual(self.asset.status,'ready')

    def test_closed_encoder_result_can_survive_expired_ecs_history(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                job = self.approve_post_encode(legacy=legacy)
                self.aws.describe_tasks.return_value = {'tasks':[], 'failures':[
                    {'arn':'old-task','reason':'MISSING','detail':'Expired stopped-task history'}]}
                self.assertTrue(jobs._adopt_processor_revision(job,self.control.scope))
                self.assertEqual(job.scope['revision_recoveries'][0]['completion_evidence'],'closed_encoder_review')
                job.delete()
                self.control.scope=self.config;self.control.save()

    def test_missing_task_without_runner_completion_remains_held(self):
        job = self.approve_post_encode()
        job.scope['encoder_completed']=False;job.save()
        self.aws.describe_tasks.return_value={'tasks':[],'failures':[{'arn':'old-task','reason':'MISSING'}]}
        self.assertFalse(jobs._adopt_processor_revision(job,self.control.scope))
        job.scope['encoder_completed']=True;job.scope['runner_token']='';job.save()
        self.assertFalse(jobs._adopt_processor_revision(job,self.control.scope))

    def test_completed_review_never_overlaps_a_still_running_ecs_task(self):
        job=self.approve_post_encode(legacy=True)
        self.aws.describe_tasks.return_value={'tasks':[{'lastStatus':'RUNNING'}]}
        self.assertFalse(jobs._adopt_processor_revision(job,self.control.scope))
        self.aws.run_task.assert_not_called()

    def test_legacy_completion_approval_cannot_apply_to_another_revision(self):
        job=self.approve_post_encode(legacy=True)
        self.control.scope['review_recovery']['from_task_definition']='another-definition'
        self.aws.describe_tasks.return_value={'tasks':[],'failures':[{'arn':'old-task','reason':'MISSING'}]}
        self.assertFalse(jobs._adopt_processor_revision(job,self.control.scope))

    def test_scheduled_recovery_wakes_parent_and_preserves_retry_history(self):
        job=self.approve_post_encode()
        self.asset.status='failed'
        self.asset.scope['recording_retry']={'failures':7,'next_at':(timezone.now()+timedelta(hours=1)).isoformat()}
        self.asset.save()
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertEqual(jobs.resume_repaired_jobs(),1)
        self.asset.refresh_from_db();job.refresh_from_db()
        self.assertEqual(job.scope['state'],'waiting')
        self.assertEqual(self.asset.scope['recording_retry']['failures'],7)
        from ...recording_retry import due
        self.assertTrue(due(self.asset))
        self.assertEqual(self.asset.status,'failed')
        self.aws.run_task.assert_not_called()
        self.client.upload.assert_not_called()

    def test_secret_only_repair_wakes_parent_without_bypassing_provider_cooldown(self):
        self.transfer()
        job=CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        self.revision(job,reason='provider_access_requires_review')
        self.control.scope=self.config;self.control.save()
        deadline=(timezone.now()+timedelta(hours=1)).isoformat()
        job.scope.update(secrets_version='old-version',retry_after=deadline);job.save()
        self.asset.status='failed'
        self.asset.scope['recording_retry']={'failures':7,'next_at':deadline};self.asset.save()
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true',APP_SECRETS_VERSION='fixed-version'):
            self.assertEqual(jobs.resume_repaired_jobs(),1)
        job.refresh_from_db();self.asset.refresh_from_db()
        self.assertEqual(job.scope['secrets_version'],'fixed-version')
        self.assertEqual(job.scope['retry_after'],deadline)
        self.assertEqual(job.scope['task_definition'],self.config['task_definition'])
        self.assertEqual(self.asset.scope['recording_retry']['failures'],7)
        from ...recording_retry import due
        self.assertTrue(due(self.asset))
        self.aws.run_task.assert_not_called()

    def test_recovery_preserves_other_parent_lease_and_changed_destination(self):
        job=self.approve_post_encode()
        self.asset.lease_until=timezone.now()+timedelta(minutes=1);self.asset.save()
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertEqual(jobs.resume_repaired_jobs(),0)
            self.asset.lease_until=None;self.asset.collection_id='changed';self.asset.save()
            self.assertEqual(jobs.resume_repaired_jobs(),0)

    def test_privacy_hold_stop_is_retained_without_authorizing_a_retry(self):
        job=self.approve_post_encode('shared_content_not_confirmed')
        job.scope['reason']='face_inside_shared_content';job.save()
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertEqual(jobs.reconcile_jobs(),1)
            self.assertEqual(jobs.resume_repaired_jobs(),0)
        job.refresh_from_db()
        self.assertEqual(job.scope['state'],'review_required')
        self.assertEqual(job.scope['stopped_task']['task_arn'],'old-task')

    def test_review_recovery_configuration_requires_a_different_enabled_revision(self):
        from django.core.management import call_command,CommandError
        from io import StringIO
        with self.assertRaises(CommandError):
            call_command('configure_tutor_video',enable=True,
                recover_review_reason=['prepared_video_frame_metadata_changed'],stdout=StringIO())
        self.assertEqual(jobs.configuration(),self.config)

    def test_explicit_historical_review_uses_the_current_fixed_release_without_media_actions(self):
        from django.core.management import call_command
        from io import StringIO
        self.transfer()
        job = CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        source = job.scope['task_definition']
        self.revision(job, reason='shared_content_not_confirmed')
        original_job = dict(job.scope)
        current = dict(self.control.scope)
        self.asset.status = 'failed'
        self.asset.save()
        call_command('configure_tutor_video', enable=True, recover_from_task_definition=source,
            recover_review_reason=['shared_content_not_confirmed'],
            allow_legacy_encoder_completion=True, stdout=StringIO())
        config = jobs.configuration()
        self.assertEqual({k:v for k,v in config.items() if k != 'review_recovery'}, current)
        self.assertEqual(config['review_recovery']['from_task_definition'], source)
        job.refresh_from_db()
        self.assertEqual(job.scope, original_job)
        self.aws.run_task.assert_not_called()
        self.client.upload.assert_not_called()
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertEqual(jobs.resume_repaired_jobs(), 1)
        job.refresh_from_db()
        self.assertEqual(job.scope['state'], 'waiting')
        self.assertEqual(job.scope['task_definition'], current['task_definition'])
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.status, 'failed')
        self.aws.run_task.assert_not_called()

    def test_historical_review_rejects_unbound_and_cross_family_sources(self):
        from django.core.management import call_command, CommandError
        from io import StringIO
        self.transfer()
        job = CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        source = job.scope['task_definition']
        self.revision(job, reason='shared_content_not_confirmed')
        current = dict(self.control.scope)
        for invalid in (current['task_definition'], source.rsplit(':', 1)[0]+':9',
                        source.replace('example-tutor', 'other-tutor'),
                        source.replace('123456789012', '999999999999'),
                        source.replace('eu-west-2', 'eu-west-1'), 'latest'):
            with self.subTest(source=invalid), self.assertRaises(CommandError):
                call_command('configure_tutor_video', enable=True, recover_from_task_definition=invalid,
                    recover_review_reason=['shared_content_not_confirmed'], stdout=StringIO())
            self.assertEqual(jobs.configuration(), current)

    def test_historical_review_requires_enable_and_an_explicit_reason(self):
        from django.core.management import call_command, CommandError
        from io import StringIO
        source = self.config['task_definition']
        for options in ({'enable':True}, {'pause':True, 'recover_review_reason':['shared_content_not_confirmed']}):
            with self.subTest(options=options), self.assertRaises(CommandError):
                call_command('configure_tutor_video', recover_from_task_definition=source,
                    stdout=StringIO(), **options)
            self.assertEqual(jobs.configuration(), self.config)

    def test_a_fixed_revision_still_respects_the_saved_provider_cooldown(self):
        self.transfer()
        job=CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        self.revision(job,state='failed')
        deadline=(timezone.now()+timedelta(hours=2)).isoformat()
        job.scope['retry_after']=deadline;job.save()
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.transfer()
        job.refresh_from_db()
        self.assertEqual(job.scope['task_definition'],self.control.scope['task_definition'])
        self.assertEqual(job.scope['retry_after'],deadline)
        self.assertEqual(job.scope['attempt'],0)
        self.aws.run_task.assert_not_called()

    def test_changed_revision_cannot_overlap_a_previous_encoder_or_retry_unconfirmed_stop(self):
        self.transfer()
        job=CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        self.revision(job,state='failed')
        self.aws.describe_tasks.return_value={'tasks':[{'lastStatus':'RUNNING'}]}
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertTrue(self.transfer())
        job.refresh_from_db()
        self.assertEqual(job.scope['task_definition'],self.config['task_definition'])
        self.aws.run_task.assert_not_called()

    def test_revision_recovery_budget_is_finite(self):
        self.transfer()
        job=CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        self.revision(job)
        job.scope['revision_recoveries']=[{'task_definition':'old-1'},{'task_definition':'old-2'}]
        job.save()
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            with self.assertRaisesRegex(VideoImportError,'operational repair'):
                self.transfer()
        self.aws.run_task.assert_not_called()

    def test_rotated_secret_version_can_recover_access_after_a_normal_worker_release(self):
        self.transfer()
        job=CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        self.revision(job,reason='provider_access_requires_review')
        self.control.scope=self.config;self.control.save()
        job.scope['secrets_version']='old-opaque-version';job.save()
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true',APP_SECRETS_VERSION='new-opaque-version'):
            self.assertTrue(self.transfer())
        job.refresh_from_db()
        self.assertEqual(job.scope['attempt'],1)
        self.assertEqual(job.scope['secrets_version'],'new-opaque-version')
        self.assertEqual(self.aws.run_task.call_count,1)

    def test_witnessed_stop_survives_ecs_history_expiry_and_preserves_operational_hold(self):
        self.transfer()
        job=CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        self.revision(job,reason='provider_access_requires_review')
        deadline=(timezone.now()+timedelta(hours=1)).isoformat()
        job.scope['retry_after']=deadline;job.save()
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertEqual(jobs.reconcile_jobs(),1)
        job.refresh_from_db()
        self.assertEqual(job.scope['state'],'review_required')
        self.assertEqual(job.scope['reason'],'provider_access_requires_review')
        self.assertEqual(job.scope['retry_after'],deadline)
        self.assertEqual(job.scope['stopped_task']['task_arn'],'old-task')
        job.scope['retry_after']='';job.save()
        self.aws.describe_tasks.reset_mock()
        self.aws.describe_tasks.return_value={'tasks':[],'failures':[{'arn':'old-task','reason':'MISSING'}]}
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.transfer()
        self.aws.describe_tasks.assert_not_called()
        self.aws.run_task.assert_called_once()
        job.refresh_from_db()
        self.assertNotIn('stopped_task',job.scope)

    def test_unwitnessed_missing_task_is_not_assumed_stopped_after_an_outage(self):
        job=jobs._job(self.asset,self.config)
        job.scope.update(state='running',task_arn='unknown-task',attempt=1)
        job.lease_until=timezone.now()-timedelta(hours=12);job.save()
        self.aws.describe_tasks.return_value={'tasks':[],'failures':[{'arn':'unknown-task','reason':'MISSING'}]}
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertEqual(jobs.reconcile_jobs(),0)
            with self.assertRaisesRegex(VideoImportError,'needs confirmation'):
                self.transfer()
        self.aws.run_task.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.scope['state'],'running')
        self.assertNotIn('stopped_task',job.scope)

    def test_stop_receipt_for_another_task_cannot_authorize_revision_recovery(self):
        self.transfer()
        job=CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        self.revision(job)
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            jobs.reconcile_jobs()
        job.refresh_from_db()
        job.scope['task_arn']='different-task';job.save()
        self.aws.describe_tasks.return_value={'tasks':[],'failures':[{'arn':'different-task','reason':'MISSING'}]}
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            with self.assertRaisesRegex(VideoImportError,'operational repair'):
                self.transfer()
        self.aws.run_task.assert_not_called()

    def test_stop_response_for_another_task_is_not_saved_as_evidence(self):
        job=jobs._job(self.asset,self.config)
        job.scope.update(state='running',task_arn='own-task',attempt=1)
        job.lease_until=timezone.now()-timedelta(minutes=1);job.save()
        self.aws.describe_tasks.return_value={'tasks':[{'taskArn':'foreign-task','lastStatus':'STOPPED'}]}
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertEqual(jobs.reconcile_jobs(),0)
        job.refresh_from_db()
        self.assertNotIn('stopped_task',job.scope)

    def uploaded(self):
        self.transfer()
        job = CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND, target_id=str(self.asset.pk))
        self.asset.video_id = VIDEO
        self.asset.save(update_fields=['video_id'])
        media = jobs.media_for(self.asset)
        media.video_id = VIDEO
        media.save(update_fields=['video_id'])
        receipt = {'version': VERSION, 'binding': binding(self.asset), 'video_id': VIDEO,
                   'library_id': self.asset.library_id, 'collection_id': 'example-collection', 'output_sha256': 'a'*64,
                   'decode_verified': True}
        job.scope.update(state='uploaded', receipt=receipt)
        job.save()
        tags = [{'property': 'lms.tutor_video_version', 'value': VERSION},
                {'property': 'lms.tutor_video_binding', 'value': receipt['binding']},
                {'property': 'lms.tutor_video_output_sha256', 'value': 'a'*64}]
        self.client.video.return_value = {'guid': VIDEO, 'collectionId': 'example-collection',
                                         'status': 4, 'metaTags': tags}
        return job

    def test_parent_polling_cannot_erase_a_processor_video_creation_claim(self):
        self.transfer()
        media = jobs.media_for(self.asset)
        media.scope['live_video_create_pending'] = 'durable-claim'
        media.save(update_fields=['scope'])
        self.asset.scope = {**self.asset.scope, 'recording_retry_attempt': 1}
        self.asset.save(update_fields=['scope'])
        media.refresh_from_db()
        self.assertEqual(media.scope['live_video_create_pending'], 'durable-claim')
        self.assertEqual(jobs.media_for(self.asset).pk, media.pk)
        self.assertNotIn('live_video_create_pending', self.asset.scope)

    def test_ready_requires_processed_receipt_and_protected_playback(self):
        self.uploaded()
        with patch('curriculum_api.meetings.infrastructure.live_recording_migration.verify_live_playback') as verify:
            self.assertTrue(self.transfer())
        self.assertEqual((self.asset.status, self.asset.video_id), ('ready', VIDEO))
        verify.assert_called_once_with(self.asset, self.client)
        self.client.upload.assert_not_called()

    def test_scheduled_owner_publishes_uploaded_receipt_without_a_second_cpu_task(self):
        from ...video_imports import process
        self.uploaded()
        self.asset.status = 'failed'
        self.asset.scope = {**self.asset.scope, 'recording_retry': {'failures': 9,
            'next_at': (timezone.now()-timedelta(seconds=1)).isoformat()}}
        self.asset.save()
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'), \
                patch('curriculum_api.session_bunny.transfer_recording',
                      side_effect=lambda asset, **kw: jobs.transfer_if_required(asset, {}, asset.source_url)), \
                patch('curriculum_api.meetings.infrastructure.live_recording_migration.verify_live_playback') as verify, \
                patch('curriculum_api.session_bunny.publish_outcome') as publish:
            result = process(self.asset.pk)
        self.assertEqual((result.status, result.video_id), ('ready', VIDEO))
        self.assertNotIn('recording_retry', result.scope)
        self.assertIsNone(result.lease_until)
        verify.assert_called_once()
        publish.assert_called_once_with(result)
        self.aws.run_task.assert_not_called()
        self.client.create.assert_not_called()
        self.client.upload.assert_not_called()

    def failed_publication(self):
        job = self.uploaded()
        self.asset.status = 'failed'
        self.asset.error = 'Bunny Stream is not configured. Contact an administrator.'
        self.asset.scope = {**self.asset.scope, 'recording_retry': {'failures': 9,
            'next_at': (timezone.now()+timedelta(hours=1)).isoformat()}}
        self.asset.save()
        return job

    def test_uploaded_configuration_failure_is_woken_once_without_processing_or_losing_history(self):
        job = self.failed_publication()
        job_before = CurriculumVideoImport.objects.values().get(pk=job.pk)
        self.client.reset_mock()
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'), \
                patch.object(jobs, 'library_secret', return_value='synthetic-secret'):
            self.assertEqual(jobs.resume_uploaded_publications(), 1)
            self.assertEqual(jobs.resume_uploaded_publications(), 0)
        self.asset.refresh_from_db()
        self.assertEqual((self.asset.status,self.asset.video_id,self.asset.scope['recording_retry']['failures']),
                         ('failed',VIDEO,9))
        self.assertLessEqual(jobs.instant(self.asset.scope['recording_retry']['next_at']), timezone.now())
        self.assertEqual(CurriculumVideoImport.objects.values().get(pk=job.pk), job_before)
        self.aws.run_task.assert_not_called()
        self.client.assert_not_called()
        self.assertEqual(self.client.mock_calls, [])

    def test_publication_recovery_respects_active_lease_missing_keys_and_provider_cooldown(self):
        job = self.failed_publication()
        for blocked in ('lease', 'credentials', 'provider'):
            with self.subTest(blocked=blocked):
                job.refresh_from_db()
                job.scope.pop('publication_recovery_check_after', None)
                job.save(update_fields=['scope'])
                self.asset.lease_until = timezone.now()+timedelta(minutes=1) if blocked == 'lease' else None
                if blocked == 'provider':
                    self.asset.scope = {**self.asset.scope,'recording_failure': {'http_status':429,
                        'provider_delay_seconds':7200}}
                self.asset.save()
                before = CurriculumVideoImport.objects.values().get(pk=self.asset.pk)
                with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'), \
                        patch.object(jobs,'library_secret',return_value='' if blocked=='credentials' else 'synthetic'):
                    self.assertEqual(jobs.resume_uploaded_publications(),0)
                self.assertEqual(CurriculumVideoImport.objects.values().get(pk=self.asset.pk),before)

    def test_publication_recovery_never_wakes_privacy_or_destination_failures(self):
        job = self.failed_publication()
        for blocked in ('receipt','binding','privacy'):
            with self.subTest(blocked=blocked):
                original = dict(job.scope)
                if blocked == 'privacy':
                    job.scope = {**original,'state':'review_required','reason':'shared_content_not_confirmed'}
                elif blocked == 'binding':
                    job.scope = {**original,'binding':'b'*64}
                else:
                    job.scope = {**original,'receipt':{**original['receipt'],'collection_id':'wrong'}}
                job.save()
                with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'), \
                        patch.object(jobs,'library_secret',return_value='synthetic'):
                    self.assertEqual(jobs.resume_uploaded_publications(),0)
                self.asset.refresh_from_db()
                self.assertNotIn('publication_configuration_recovery',self.asset.scope)
                job.scope=original
                job.save()

    def test_web_or_paused_policy_cannot_wake_an_uploaded_publication(self):
        self.failed_publication()
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='false'):
            self.assertEqual(jobs.resume_uploaded_publications(),0)
        self.control.scope={**self.config,'enabled':False};self.control.save()
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertEqual(jobs.resume_uploaded_publications(),0)

    def test_rejected_publication_cannot_starve_a_valid_parent_beyond_the_batch_limit(self):
        self.failed_publication()
        blocked = CurriculumVideoImport.objects.create(target_kind='live_session',target_id='other',
            component_id='other',fingerprint=uuid.uuid4().hex,status='failed',error=self.asset.error,
            source_url=self.asset.source_url,source_at_start=self.asset.source_url,
            scope={'tutor_video_version':VERSION,'recording_retry':{'failures':9,
                'next_at':(timezone.now()+timedelta(hours=1)).isoformat()}})
        blocked_job = CurriculumVideoImport.objects.create(target_kind=jobs.JOB_KIND,target_id=str(blocked.pk),
            fingerprint=uuid.uuid4().hex,status=jobs.JOURNAL_STATUS,scope={'state':'uploaded','version':VERSION,
                'binding':'a'*64})
        CurriculumVideoImport.objects.filter(pk=blocked_job.pk).update(updated_at=timezone.now()-timedelta(days=1))
        original_retry = blocked.scope['recording_retry']
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'), \
                patch.object(jobs,'library_secret',return_value='synthetic'):
            self.assertEqual(jobs.resume_uploaded_publications(limit=1),0)
            self.assertEqual(jobs.resume_uploaded_publications(limit=1),1)
        blocked.refresh_from_db();blocked_job.refresh_from_db();self.asset.refresh_from_db()
        self.assertEqual(blocked.scope['recording_retry'],original_retry)
        self.assertGreater(jobs.instant(blocked_job.scope['publication_recovery_check_after']),timezone.now())
        self.assertIn('publication_configuration_recovery',self.asset.scope)
        self.aws.run_task.assert_not_called()

    def test_obsolete_library_mapping_rotates_without_blocking_a_valid_publication(self):
        self.failed_publication()
        original = self.asset
        blocked = CurriculumVideoImport.objects.create(target_kind='live_session',target_id='other-series',
            component_id='other',fingerprint=uuid.uuid4().hex,library_id='999',collection_id='example-collection',
            source_url=original.source_url,source_at_start=original.source_at_start,scope={'occurrence_id':'other'})
        self.asset = blocked
        blocked_job = self.failed_publication()
        self.asset = original
        CurriculumVideoImport.objects.filter(pk=blocked_job.pk).update(updated_at=timezone.now()-timedelta(days=1))
        def credential(library, suffix):
            if library == '999':
                raise VideoImportError('The saved Bunny library is not configured.')
            return 'synthetic'
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'), \
                patch.object(jobs,'library_secret',side_effect=credential):
            self.assertEqual(jobs.resume_uploaded_publications(limit=1),0)
            self.assertEqual(jobs.resume_uploaded_publications(limit=1),1)
        blocked_job.refresh_from_db();original.refresh_from_db()
        self.assertIn('publication_recovery_check_after',blocked_job.scope)
        self.assertIn('publication_configuration_recovery',original.scope)
        self.aws.run_task.assert_not_called()

    def test_raw_ready_video_without_matching_output_tags_is_not_published(self):
        self.uploaded()
        self.client.video.return_value['metaTags'] = []
        with self.assertRaisesRegex(VideoImportError, 'needs review'):
            self.transfer()

    def test_wrong_receipt_destination_is_not_published(self):
        job = self.uploaded()
        job.scope['receipt']['collection_id'] = 'another-collection'
        job.save()
        with self.assertRaisesRegex(VideoImportError, 'receipt could not be verified'):
            self.transfer()

    def test_a_visual_upgrade_cannot_publish_an_older_processor_receipt(self):
        job = self.uploaded()
        self.asset.scope['tutor_render_revision'] = 'shared-and-verified-speaker-1'
        with self.assertRaisesRegex(VideoImportError, 'visual revision has not been verified'):
            self.transfer()
        self.client.video.assert_not_called()
        job.scope['receipt']['visual_revision'] = self.asset.scope['tutor_render_revision']
        job.save(update_fields=['scope'])
        with patch('curriculum_api.meetings.infrastructure.live_recording_migration.verify_live_playback'):
            self.assertTrue(self.transfer())

    def test_new_renderer_can_publish_an_acknowledged_legacy_request_without_another_cpu_job(self):
        job = self.uploaded()
        required = 'shared-and-verified-speaker-3'
        self.asset.scope['tutor_render_revision'] = required
        job.scope['receipt'].update(visual_revision='shared-and-verified-speaker-4', requested_visual_revision=required)
        job.save(update_fields=['scope'])
        with patch('curriculum_api.meetings.infrastructure.live_recording_migration.verify_live_playback') as verify:
            self.assertTrue(self.transfer())
        self.assertEqual((self.asset.status, self.asset.video_id), ('ready', VIDEO))
        self.assertEqual(self.asset.scope['tutor_render_revision'], required)
        self.assertEqual(self.asset.scope['tutor_video_receipt']['visual_revision'], 'shared-and-verified-speaker-4')
        verify.assert_called_once()
        self.aws.run_task.assert_not_called()

    def test_unacknowledged_or_mismatched_forward_receipt_never_reaches_bunny_publication(self):
        job = self.uploaded()
        required = 'shared-and-verified-speaker-3'
        self.asset.scope['tutor_render_revision'] = required
        for ack in (None, 'shared-and-verified-speaker-2'):
            job.scope['receipt'].update(visual_revision='shared-and-verified-speaker-4', requested_visual_revision=ack)
            job.save(update_fields=['scope'])
            with self.subTest(ack=ack), self.assertRaisesRegex(VideoImportError, 'visual revision has not been verified'):
                self.transfer()
        self.client.video.assert_not_called()
        self.aws.run_task.assert_not_called()

    def test_review_state_does_not_request_another_task_or_raw_upload(self):
        self.transfer()
        job = CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        job.scope['state'] = 'review_required'
        job.save()
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            with self.assertRaisesRegex(VideoImportError, 'privacy review'):
                self.transfer()
        self.aws.run_task.assert_not_called()
        self.client.upload.assert_not_called()

    def test_runner_retains_prepared_receipt_after_upload_failure_and_recovers_once(self):
        self.transfer()
        job = CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        job.scope['state'] = 'launching'
        job.save()
        receipt = {'output_sha256': 'a'*64, 'decode_verified': True}

        def interrupted(asset, *, remember, **kwargs):
            remember(receipt)
            raise VideoImportError('Upload response lost')

        with patch('curriculum_api.tutor_video_pipeline.prepare_and_upload', side_effect=interrupted):
            with self.assertRaisesRegex(VideoImportError, 'did not complete'):
                jobs.run_job(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.scope['state'], 'failed')
        self.assertEqual(job.scope['prepared_receipt'], receipt)
        self.assertNotIn('Upload response lost', job.scope.values())
        job.scope['state'] = 'launching'
        job.save()
        with patch('curriculum_api.tutor_video_pipeline.prepare_and_upload', return_value=receipt) as prepare:
            jobs.run_job(job.pk)
            jobs.run_job(job.pk)
        prepare.assert_called_once()
        self.assertEqual(prepare.call_args.kwargs['previous'], receipt)
        job.refresh_from_db()
        self.assertEqual(job.scope['state'], 'uploaded')
        self.asset.refresh_from_db()
        self.assertNotEqual(self.asset.status, 'ready')  # Only the normal publisher may project it.

    def test_privacy_failure_requires_review_and_never_saves_provider_details(self):
        from ...tutor_video_vision import PrivacyReview
        self.transfer()
        job = CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        job.scope['state'] = 'launching'
        job.save()
        with patch('curriculum_api.tutor_video_pipeline.prepare_and_upload', side_effect=PrivacyReview('unsupported_recording_dimensions')):
            with self.assertRaises(VideoImportError):
                jobs.run_job(job.pk)
        job.refresh_from_db()
        self.assertEqual((job.scope['state'], job.scope['reason']),
                         ('review_required', 'unsupported_recording_dimensions'))

    def test_programming_failure_holds_once_without_reencoding_or_saving_private_exception_text(self):
        from ...recording_health import source_hashes
        self.transfer()
        job=CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND,target_id=str(self.asset.pk))
        job.scope['state']='launching';job.save()
        with patch('curriculum_api.tutor_video_pipeline.prepare_and_upload',side_effect=KeyError('PRIVATE_VALUE')):
            with self.assertRaises(VideoImportError):jobs.run_job(job.pk)
        job.refresh_from_db()
        self.assertEqual((job.scope['state'],job.scope['reason']),('review_required','processor_code_requires_review'))
        self.assertEqual((job.scope['failure']['type'],job.scope['failure']['stage']),('KeyError','processing'))
        self.assertEqual(job.scope['failure_source_hashes'],source_hashes())
        self.assertNotIn('PRIVATE_VALUE',str(job.scope))
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertEqual(jobs.dispatch(self.asset,self.config).scope['state'],'review_required')
        self.aws.run_task.assert_not_called()

    def test_unknown_running_task_is_never_replaced_after_lease_expiry(self):
        job = jobs._job(self.asset, self.config)
        job.scope.update(state='running', attempt=1)
        job.lease_until = timezone.now()-timedelta(minutes=1)
        job.save()
        with self.assertRaisesRegex(VideoImportError, 'needs confirmation'):
            jobs.dispatch(self.asset, self.config)
        self.aws.run_task.assert_not_called()

    def test_stopped_orphan_job_releases_capacity_without_parent_polling(self):
        job = jobs._job(self.asset, self.config)
        job.scope.update(state='running', task_arn='known-task', attempt=1)
        job.lease_until = timezone.now()-timedelta(minutes=1)
        job.save()
        self.asset.delete()
        self.aws.describe_tasks.return_value = {'tasks': [{'lastStatus': 'STOPPED'}]}
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertEqual(jobs.reconcile_jobs(), 1)
        job.refresh_from_db()
        self.assertEqual(job.scope['state'], 'failed')
        self.assertIsNone(job.lease_until)

    def test_reconciler_does_not_free_a_still_running_task(self):
        job = jobs._job(self.asset, self.config)
        job.scope.update(state='running', task_arn='known-task', attempt=1)
        job.lease_until = timezone.now()-timedelta(minutes=1)
        job.save()
        self.aws.describe_tasks.return_value = {'tasks': [{'lastStatus': 'RUNNING'}]}
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertEqual(jobs.reconcile_jobs(), 0)
        job.refresh_from_db()
        self.assertEqual(job.scope['state'], 'running')

    def test_failed_job_backoff_avoids_launching_paid_cpu(self):
        job = jobs._job(self.asset, self.config)
        job.scope.update(state='failed', retry_after=(timezone.now()+timedelta(minutes=5)).isoformat())
        job.save()
        self.assertEqual(jobs.dispatch(self.asset, self.config).pk, job.pk)
        self.aws.run_task.assert_not_called()

    def test_permission_failure_is_held_for_review_instead_of_reencoding(self):
        self.transfer()
        job = jobs._job(self.asset, self.config)
        job.scope.update(state='launching', attempt=1)
        job.save()
        with patch('curriculum_api.tutor_video_pipeline.prepare_and_upload', side_effect=VideoImportError('private', status_code=403)):
            with self.assertRaises(VideoImportError):
                jobs.run_job(job.pk)
        job.refresh_from_db()
        self.assertEqual((job.scope['state'], job.scope['reason']), ('review_required', 'provider_access_requires_review'))

    def test_watchdog_or_oom_does_not_repeat_an_expensive_full_encode(self):
        for code in (124, 137):
            with self.subTest(exit_code=code):
                job = jobs._job(self.asset, self.config)
                job.scope.update(state='running', task_arn='known-task', attempt=1)
                job.lease_until = timezone.now()-timedelta(minutes=1)
                job.save()
                self.aws.describe_tasks.return_value = {'tasks': [{'lastStatus': 'STOPPED',
                    'containers': [{'exitCode': code}]}]}
                result = jobs.dispatch(self.asset, self.config)
                self.assertEqual(result.scope['state'], 'review_required')
        self.aws.run_task.assert_not_called()

    def test_expired_image_pauses_at_first_confirmed_stop_and_wakes_only_on_new_revision(self):
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true', APP_SECRETS_VERSION='first'):
            self.transfer()
            self.aws.describe_tasks.return_value = {'tasks': [{'lastStatus': 'STOPPED',
                'stopCode': 'TaskFailedToStart',
                'stoppedReason': 'CannotPullContainerError: manifest unknown at private.example.invalid'}]}
            with self.assertRaises(VideoImportError):
                self.transfer()
            job = CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
            self.assertEqual(job.scope['attempt'], 1)
            self.assertEqual(job.scope['reason'], 'processor_image_missing')
            self.assertNotIn('private.example.invalid', str(job.scope))
            self.assertEqual(jobs.stopped_review(jobs._task_state(job)), 'processor_image_missing')
            with patch.dict('os.environ', APP_SECRETS_VERSION='second'):
                self.assertFalse(jobs._adopt_processor_revision(job, self.config))
            self.assertEqual(self.aws.run_task.call_count, 1)
            next_config = {**self.config, 'task_definition': self.config['task_definition'].rsplit(':', 1)[0]+':2'}
            self.assertTrue(jobs._adopt_processor_revision(job, next_config))
            self.assertEqual(job.scope['state'], 'waiting')
            self.assertEqual(job.scope['revision_recoveries'][0]['reason'], 'processor_image_missing')
            self.client.upload.assert_not_called()

    def test_transient_pull_and_unknown_stops_do_not_claim_an_expired_image(self):
        for reason in ('CannotPullContainerError: connection timed out', 'AccessDenied: not found'):
            self.assertEqual(jobs.stopped_review({'lastStatus': 'STOPPED', 'stopCode': 'TaskFailedToStart',
                                                  'stoppedReason': reason}), '')

    def held_incident(self):
        from curriculum_api import montage_incidents as alerts
        job = jobs._job(self.asset, self.config)
        job.scope.update(state='review_required', reason='shared_content_not_confirmed', attempt=1)
        job.save()
        route = {'enabled': True, 'login_id': 7, 'operator_id': 42,
                 'since': (timezone.now() - timedelta(days=1)).isoformat()}
        control = CurriculumVideoImport.objects.create(pk=alerts.CONTROL, target_kind=alerts.CONTROL_KIND,
            fingerprint='6' * 64, status=jobs.JOURNAL_STATUS, scope=route)
        return job, control

    @patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true')
    def test_terminal_hold_reports_once_even_when_scheduler_repeats(self):
        from curriculum_api import montage_incidents as alerts
        job, control = self.held_incident()
        with patch.object(alerts, 'sync_ticket', return_value='KBC-000017') as sync:
            self.assertEqual(alerts.report_due(), 1)
            control.lease_until = None
            control.save(update_fields=['lease_until'])
            self.assertEqual(alerts.report_due(), 0)
            sync.assert_called_once()
        job.refresh_from_db()
        self.assertEqual(job.scope['montage_ticket'], 'KBC-000017')
        self.assertEqual(job.scope['state'], 'review_required')
        self.assertEqual(job.scope['attempt'], 1)
        self.aws.run_task.assert_not_called()

    @patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true')
    def test_portal_interruption_preserves_hold_and_redacts_details(self):
        from curriculum_api import montage_incidents as alerts
        job, control = self.held_incident()
        original = job.scope.copy()
        with patch.object(alerts, 'sync_ticket', side_effect=RuntimeError('sensitive.example.invalid')):
            with self.assertLogs(alerts.logger, 'WARNING') as logs:
                self.assertEqual(alerts.report_due(), 0)
            self.assertNotIn('sensitive.example.invalid', str(logs.output))
        job.refresh_from_db()
        self.assertEqual(job.scope, original)
        control.lease_until = None
        control.save(update_fields=['lease_until'])
        with patch.object(alerts, 'sync_ticket', return_value='KBC-000027'):
            self.assertEqual(alerts.report_due(), 1)

    @patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true')
    def test_no_notification_for_published_or_rebound_or_disabled_import(self):
        from curriculum_api import montage_incidents as alerts
        job, control = self.held_incident()
        with patch.object(alerts, 'sync_ticket') as sync:
            self.asset.status = 'ready'
            self.asset.save()
            self.assertEqual(alerts.report_due(), 0)
            self.asset.status = 'failed'
            self.asset.source_url = 'different'
            self.asset.save()
            self.assertFalse(alerts._dispatch(job.pk, control.scope, timezone.now()))
            alerts.configure()
            self.assertEqual(alerts.report_due(), 0)
            sync.assert_not_called()

    def test_automatic_ticket_is_advisory_and_never_includes_raw_metadata(self):
        from curriculum_api import montage_incidents as alerts
        job, _ = self.held_incident()
        job.scope['diagnostics'] = {'body': 'sensitive'}
        self.asset.scope.update(session_number='11', private='raw source')
        title, detail = alerts.case_details(self.asset, job, 'Example Operator')
        self.assertIn('LMS server', title)
        self.assertIn('Session 11', title)
        self.assertIn('Recommended operator: Example Operator', detail)
        self.assertIn('Any authorised team member', detail)
        self.assertIn('Shared content', detail)
        self.assertNotIn('sensitive', detail)
        self.assertNotIn('raw source', detail)
        self.assertNotIn('https://', detail)
