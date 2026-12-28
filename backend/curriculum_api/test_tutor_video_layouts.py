"""Wide-layout permission is bound to one source, scope and fixed processor."""
import hashlib
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from .models import CurriculumVideoImport
from .tutor_video_jobs import POLICY_ID, POLICY_KIND, JOB_KIND
from .tutor_video_layouts import approval_id, approved_wide_share
from .tutor_video_policy import binding


class WideLayoutApprovalTests(TestCase):
    def setUp(self):
        self.task = 'arn:aws:ecs:eu-west-2:123456789012:task-definition/example-tutor:2'
        CurriculumVideoImport.objects.create(id=POLICY_ID, fingerprint='layout-policy',
            target_kind=POLICY_KIND, title='Synthetic policy', status='reserved',
            scope={'enabled': True, 'task_definition': self.task})
        self.asset = CurriculumVideoImport.objects.create(fingerprint='layout-source', target_kind='live_session',
            target_id='series', component_id='artifact', title='Synthetic held source', status='failed',
            source_url='https://graph.microsoft.com/source', source_at_start='https://graph.microsoft.com/source',
            library_id='123', collection_id='collection', scope={'occurrence_id': 'occurrence'})
        CurriculumVideoImport.objects.create(fingerprint='layout-job', target_kind=JOB_KIND, target_id=str(self.asset.pk),
            title='Synthetic held job', status='reserved', scope={'state': 'review_required',
                'reason': 'shared_content_not_confirmed', 'binding': binding(self.asset)})
        self.digest = hashlib.sha256(b'synthetic original').hexdigest()

    def approve(self):
        with patch('curriculum_api.tutor_video_evidence.current_recording'):
            call_command('approve_tutor_recording_layout', import_id=str(self.asset.pk),
                source_sha256=self.digest, task_definition=self.task, confirm_wide_share=True)

    def test_navy_slides_are_bound_to_one_reviewed_hash_and_cannot_enable_wide_share(self):
        from .tutor_video_layouts import approved_profile, DARK_SLIDES
        with patch('curriculum_api.tutor_video_evidence.current_recording'):
            call_command('approve_tutor_recording_layout', import_id=str(self.asset.pk),
                         source_sha256=self.digest, task_definition=self.task, confirm_dark_slides=True)
        self.assertEqual(approved_profile(self.asset, self.digest), DARK_SLIDES)
        self.assertFalse(approved_wide_share(self.asset, self.digest))
        self.assertIsNone(approved_profile(self.asset, '0'*64))
        with self.assertRaises(CommandError):
            self.approve()
        saved = CurriculumVideoImport.objects.get(pk=approval_id(self.asset))
        saved.scope['revoked_at'] = '2026-01-01T00:00:00+00:00'
        saved.save()
        self.assertIsNone(approved_profile(self.asset, self.digest))

    def test_no_approval_or_another_source_cannot_enable_wide_pixels(self):
        self.assertFalse(approved_wide_share(self.asset, self.digest))
        self.approve()
        self.assertTrue(approved_wide_share(self.asset, self.digest))
        self.assertFalse(approved_wide_share(self.asset, '0'*64))
        self.asset.collection_id = 'another-group'
        self.assertFalse(approved_wide_share(self.asset, self.digest))

    def test_processor_change_and_changed_source_binding_invalidate_approval(self):
        self.approve()
        policy = CurriculumVideoImport.objects.get(pk=POLICY_ID)
        policy.scope['task_definition'] = self.task.rsplit(':',1)[0]+':3'
        policy.save()
        self.assertFalse(approved_wide_share(self.asset, self.digest))

    def test_replaying_the_same_approval_does_not_render_or_rewrite_the_audit_timestamp(self):
        self.approve()
        first = CurriculumVideoImport.objects.get(pk=approval_id(self.asset)).scope
        self.approve()
        self.assertEqual(CurriculumVideoImport.objects.get(pk=approval_id(self.asset)).scope, first)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.status, 'failed')
        self.assertEqual(self.asset.video_id, '')

    def test_approval_without_a_matching_held_result_is_rejected(self):
        CurriculumVideoImport.objects.filter(target_kind=JOB_KIND).delete()
        with self.assertRaises(CommandError):
            self.approve()
