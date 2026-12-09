"""Output recovery and watchdog boundaries, without AWS or video encoding."""
from datetime import timedelta
import hashlib
import io
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from django.utils import timezone

from ... import tutor_video_cache as cache
from ... import tutor_video_runtime as runtime
from ... import tutor_video_pipeline as pipeline
from ...bunny_stream import VideoImportError
from ...tutor_video_policy import VERSION, binding
from ...tutor_video_vision import PrivacyReview


class TutorRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name) / 'prepared.mp4'
        self.output.write_bytes(b'verified synthetic media')
        self.asset = SimpleNamespace(pk='import-id', target_kind='live_session', target_id='series',
            component_id='artifact', source_url='https://graph.microsoft.com/example',
            source_at_start='https://graph.microsoft.com/example', library_id='123',
            collection_id='collection', scope={})
        self.receipt = {'version': VERSION, 'binding': binding(self.asset), 'decode_verified': True,
            'library_id': '123', 'collection_id': 'collection', 'video_id': 'video',
            'output_bytes': self.output.stat().st_size,
            'output_sha256': hashlib.sha256(self.output.read_bytes()).hexdigest()}
        self.cached = {**self.receipt, 'cache_until': (timezone.now() + timedelta(hours=1)).isoformat()}
        self.aws = Mock()
        self.aws.create_multipart_upload.return_value = {'UploadId': 'synthetic-upload'}
        self.aws.upload_part.return_value = {'ETag': 'synthetic-etag'}
        patcher = patch.object(cache, '_s3', return_value=self.aws)
        patcher.start(); self.addCleanup(patcher.stop)
        environment = patch.dict('os.environ', TUTOR_VIDEO_CACHE_BUCKET='private-example-cache')
        environment.start(); self.addCleanup(environment.stop)

    def response(self, payload=None):
        return {'Body': io.BytesIO(self.output.read_bytes() if payload is None else payload),
                'ContentLength': self.receipt['output_bytes'],
                'Metadata': {'binding': binding(self.asset), 'output-sha256': self.receipt['output_sha256']}}

    def test_normal_success_never_stores_a_cache_copy(self):
        with patch.object(pipeline, '_upload', return_value=self.receipt):
            result = pipeline.recoverable_upload(self.asset, Mock(), self.output, self.receipt, Mock(), Mock())
        self.assertEqual(result['video_id'], 'video')
        self.aws.create_multipart_upload.assert_not_called()

    def test_exhausted_bunny_upload_saves_verified_output_and_its_receipt(self):
        journal = Mock()
        with patch.object(pipeline, '_upload', side_effect=VideoImportError('private upstream response')):
            with self.assertRaises(VideoImportError):
                pipeline.recoverable_upload(self.asset, Mock(), self.output, self.receipt, journal, Mock())
        self.aws.complete_multipart_upload.assert_called_once()
        saved = journal.call_args.args[0]
        self.assertIn('cache_until', saved)
        self.assertNotIn('private upstream response', str(saved))
        self.assertEqual(self.aws.create_multipart_upload.call_args.kwargs['ServerSideEncryption'], 'AES256')

    def test_restore_requires_matching_output_hash_and_private_binding(self):
        self.aws.get_object.return_value = self.response()
        recovered = self.output.with_name('recovered.mp4')
        self.assertTrue(cache.restore(self.asset, self.cached, recovered, Mock()))
        self.assertEqual(recovered.read_bytes(), self.output.read_bytes())
        self.aws.get_object.return_value = self.response(b'corrupted media')
        with self.assertRaises(PrivacyReview):
            cache.restore(self.asset, self.cached, recovered, Mock())

    def test_expired_cache_does_not_perform_a_paid_download(self):
        expired = {**self.cached, 'cache_until': (timezone.now() - timedelta(seconds=1)).isoformat()}
        self.assertFalse(cache.restore(self.asset, expired, self.output.with_name('retry.mp4'), Mock()))
        self.aws.get_object.assert_not_called()

    def test_missing_cache_without_listbucket_permission_does_not_strand_the_source(self):
        from botocore.exceptions import ClientError
        self.aws.get_object.side_effect=ClientError({'Error':{'Code':'AccessDenied'}},'GetObject')
        self.assertFalse(cache.restore(self.asset,self.cached,self.output.with_name('retry.mp4'),Mock()))

    def test_optional_cache_network_outage_can_fall_back_to_the_verified_source(self):
        from botocore.exceptions import EndpointConnectionError
        self.aws.get_object.side_effect=EndpointConnectionError(endpoint_url='https://s3.example.invalid')
        self.assertFalse(cache.restore(self.asset,self.cached,self.output.with_name('retry.mp4'),Mock()))

    def test_changed_destination_cannot_restore_previous_output(self):
        self.asset.collection_id = 'another-course'
        with self.assertRaises(PrivacyReview):
            cache.restore(self.asset, self.cached, self.output.with_name('retry.mp4'), Mock())
        self.aws.get_object.assert_not_called()

    def test_recovery_avoids_graph_download_and_cpu_encoding(self):
        with patch('curriculum_api.tutor_video_evidence.current_recording'), \
             patch('curriculum_api.tutor_video_evidence.evidence') as evidence, \
             patch('curriculum_api.tutor_video_jobs.media_for', return_value=SimpleNamespace(video_id='video')), \
             patch.object(pipeline, 'BunnyStream'), patch.object(pipeline, '_verified_remote', return_value=False), \
             patch.object(cache, 'restore', return_value=True), \
             patch.object(pipeline, 'recoverable_upload', return_value=self.receipt) as upload, \
             patch('curriculum_api.meetings.infrastructure.live_recording_transfer.original_stream') as original:
            self.assertEqual(pipeline.prepare_and_upload(self.asset, heartbeat=Mock(), previous=self.cached), self.receipt)
        original.assert_not_called()
        evidence.assert_not_called()
        self.assertEqual(upload.call_args.args[3]['recovery'], 'prepared_cache')

    def test_stalled_native_io_has_an_independent_container_deadline(self):
        stopped = threading.Event()
        with patch.object(runtime, 'MAX_IDLE_SECONDS', 0):
            with runtime.watchdog(stop=lambda code: stopped.set(), tick=0.01):
                self.assertTrue(stopped.wait(1))

    def test_metadata_cannot_redirect_credentials_to_an_external_host(self):
        with patch.dict('os.environ', ECS_CONTAINER_METADATA_URI_V4='http://example.invalid/metadata'):
            with self.assertRaises(ValueError):
                runtime.own_task_arn({})

    def test_smoke_revision_cannot_select_an_unrelated_aws_task(self):
        from django.core.management.base import CommandError
        from ...management.commands.create_tutor_video_smoke import Command
        config = {'task_definition': 'arn:aws:ecs:eu-west-2:123456789012:task-definition/tutor-video:1'}
        with patch('curriculum_api.tutor_video_jobs.configuration', return_value=config), \
             patch('curriculum_api.models.CurriculumVideoImport.objects.get') as lookup:
            with self.assertRaises(CommandError):
                Command().handle(task_definition='arn:aws:ecs:eu-west-2:123456789012:task-definition/api-service:8')
        lookup.assert_not_called()
