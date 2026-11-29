"""SQLite journal integration; ECS, Microsoft and Bunny are all test doubles."""
from datetime import timedelta
import hashlib
import uuid
from unittest.mock import Mock, patch

from django.test import TestCase
from django.utils import timezone

from .bunny_stream import VideoImportError
from .models import CurriculumVideoImport
from . import tutor_video_jobs as jobs
from .tutor_video_policy import VERSION, binding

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
        self.collection = patch('curriculum_api.bunny_module_collections.recording_collection')
        self.collection.start(); self.addCleanup(self.collection.stop)
        self.aws = Mock()
        self.aws.run_task.return_value = {'tasks': [{'taskArn': 'arn:aws:ecs:eu-west-2:123456789012:task/example/one'}]}
        self.ecs = patch.object(jobs, '_ecs', return_value=self.aws)
        self.ecs.start(); self.addCleanup(self.ecs.stop)

    def transfer(self):
        return jobs.transfer_if_required(self.asset, {}, self.asset.source_at_start)

    def test_web_process_only_queues_and_never_runs_heavy_work(self):
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='false'):
            self.assertTrue(self.transfer())
        self.assertEqual(self.asset.status, 'processing')
        job = CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        self.assertEqual((job.status, job.scope['state']), ('reserved', 'waiting'))
        self.aws.run_task.assert_not_called()
        self.client.upload.assert_not_called()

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

    def uploaded(self):
        self.transfer()
        job = CurriculumVideoImport.objects.get(target_kind=jobs.JOB_KIND)
        self.asset.video_id = VIDEO
        self.asset.save(update_fields=['video_id'])
        media = jobs.media_for(self.asset)
        media.video_id = VIDEO
        media.save(update_fields=['video_id'])
        receipt = {'version': VERSION, 'binding': binding(self.asset), 'video_id': VIDEO,
                   'library_id': '123', 'collection_id': 'example-collection', 'output_sha256': 'a'*64,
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
        with patch('curriculum_api.live_recording_migration.verify_live_playback') as verify:
            self.assertTrue(self.transfer())
        self.assertEqual((self.asset.status, self.asset.video_id), ('ready', VIDEO))
        verify.assert_called_once_with(self.asset, self.client)
        self.client.upload.assert_not_called()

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
        from .tutor_video_vision import PrivacyReview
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
        self.assertEqual((job.scope['state'], job.scope['reason']), ('review_required', 'provider_request_requires_review'))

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
