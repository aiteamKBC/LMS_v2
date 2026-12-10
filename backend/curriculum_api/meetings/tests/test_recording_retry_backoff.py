"""Durable import cooldowns use provider feedback without holding the worker."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import uuid

from django.test import TestCase
from django.utils.dateparse import parse_datetime

from coach_api.graph_transport import GraphRequestError
from ...models import CurriculumVideoImport
from ... import recording_retry as retry, video_imports
from ...bunny_stream import MissingBunnyCredential


class RecordingRetryBackoffTests(TestCase):
    def test_temporary_graph_failure_keeps_its_recording_identity_and_provider_delay(self):
        asset=CurriculumVideoImport.objects.create(target_kind='coach_recording',target_id='event',component_id='part',
            fingerprint=uuid.uuid4().hex,title='Synthetic recording',source_url='https://graph.microsoft.com/synthetic',
            source_at_start='https://graph.microsoft.com/synthetic',scope={},status='queued')
        now=datetime(2026,11,30,1,0,tzinfo=timezone.utc)
        failure=GraphRequestError('Private response must not be stored',status=429,retry_after=900)
        with patch.object(retry,'clock',return_value=now), \
                patch('coach_api.recordings_bunny.transfer',side_effect=failure), \
                patch('coach_api.recordings_bunny.publish'):
            video_imports.process(asset.pk)
        asset.refresh_from_db()
        self.assertEqual(asset.status,'failed')
        self.assertIsNone(asset.lease_until)
        self.assertEqual(asset.target_id,'event')
        self.assertGreaterEqual(parse_datetime(asset.scope['recording_retry']['next_at']),now+timedelta(seconds=900))
        self.assertNotIn('Private response',str(asset.scope))
        self.assertNotIn('Private response',asset.error)
        detail = asset.scope['recording_failure']
        self.assertEqual((detail['stage'], detail['http_status']), ('transfer', 429))
        self.assertEqual(detail['provider_delay_seconds'], 900)

    def test_failure_provenance_omits_private_messages_and_clears_after_success(self):
        asset=CurriculumVideoImport(id=uuid.uuid4(),status='failed',scope={'source_identity':'retained'})
        try:
            raise MissingBunnyCredential('https://private.example/?secret=NEVER_LOG_THIS')
        except MissingBunnyCredential as failure:
            with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true',
                            ECS_CONTAINER_METADATA_URI_V4='http://local-metadata/PRIVATE'):
                retry.schedule(asset, failure=failure, stage='publication')
        detail=asset.scope['recording_failure']
        self.assertEqual((detail['kind'],detail['stage'],detail['runtime'],detail['dispatcher']),
                         ('missing_bunny_credential','publication','ecs',True))
        self.assertEqual(len(detail['instance']),12)
        self.assertTrue(detail['locations'])
        self.assertNotIn('NEVER_LOG_THIS',str(detail))
        self.assertNotIn('PRIVATE',str(detail))
        asset.status='ready';retry.schedule(asset)
        self.assertNotIn('recording_failure',asset.scope)
        self.assertEqual(asset.scope['source_identity'],'retained')

    def test_encoding_poll_interval_stays_short_and_ready_clears_retry_metadata(self):
        asset=CurriculumVideoImport(id=uuid.uuid4(),status='processing',scope={})
        now=datetime(2026,11,30,1,0,tzinfo=timezone.utc)
        with patch.object(retry,'clock',return_value=now):retry.schedule(asset)
        self.assertEqual(parse_datetime(asset.scope['recording_retry']['next_at']),now+timedelta(seconds=60))
        asset.status='ready';retry.schedule(asset)
        self.assertNotIn('recording_retry',asset.scope)
