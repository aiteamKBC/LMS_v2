"""A corrected tutor render is versioned once and cannot displace ready playback early."""
import json
from io import StringIO
from unittest.mock import MagicMock, Mock, patch

from django.test import TestCase
from django.core.management import call_command

from ...bunny_stream import VideoImportError
from ...models import CurriculumVideoImport
from ...tutor_video_jobs import POLICY_ID, POLICY_KIND
from ...tutor_video_policy import VERSION, binding
from ...meetings.infrastructure.tutor_video_rebuild import processed_source, queue_visual_upgrade
from ...tutor_video_speaker import VISUAL_REVISION
from ...meetings.infrastructure.live_recording_migration import checked_previous, replacement_import, verify_live_playback

TASK = 'arn:aws:ecs:eu-west-2:123456789012:task-definition/tutor-video:9'
VIDEO = '11111111-1111-4111-8111-111111111111'


class TutorVisualRebuildTests(TestCase):
    def setUp(self):
        self.asset = CurriculumVideoImport.objects.create(target_kind='live_session', target_id='SERIES',
            component_id='ART', title='Lesson', fingerprint='completed-tutor', status='ready',
            source_url='https://graph.microsoft.com/v1.0/source/content',
            source_at_start='https://graph.microsoft.com/v1.0/source/content',
            library_id='798153', collection_id='collection', video_id=VIDEO,
            scope={'module_id':'MODULE', 'series_id':'SERIES', 'occurrence_id':'OCC',
                   'programme_id':'PROGRAMME', 'cohort_id':'COHORT', 'group_id':'GROUP', 'graph_artifact_id':'GRAPH',
                   'component_ids':'COMP', 'week_ids':'WEEK', 'tutor_video_version':VERSION,
                   'captions_state':'ready', 'live_video_create_pending':'old-claim'})
        receipt = {'version':VERSION, 'decode_verified':True, 'binding':binding(self.asset),
                   'source_sha256':'a'*64, 'output_sha256':'b'*64, 'video_id':VIDEO,
                   'library_id':'798153', 'collection_id':'collection'}
        self.asset.scope = {**self.asset.scope, 'tutor_video_receipt':receipt,
                            'tutor_video_binding':binding(self.asset)}
        self.asset.save(update_fields=['scope'])
        self.policy = CurriculumVideoImport.objects.create(pk=POLICY_ID, target_kind=POLICY_KIND,
            status='reserved', fingerprint='tutor-policy', scope={'enabled':True, 'task_definition':TASK})
        self.current = self.enterContext(patch('curriculum_api.tutor_video_evidence.current_recording', return_value={}))

    def queue(self, **changes):
        options = {'expected_video_id':VIDEO, 'source_sha256':'a'*64, 'task_definition':TASK, **changes}
        return queue_visual_upgrade(self.asset, **options)

    def reviewed_wide_source(self):
        from curriculum_api.tutor_video_layouts import KIND, WIDE_SHARE, approval_id
        from django.utils import timezone
        self.asset.scope['tutor_video_receipt'].update(layout_profile=WIDE_SHARE,
            visual_revision='shared-and-verified-speaker-6')
        self.asset.save(update_fields=['scope'])
        return CurriculumVideoImport.objects.create(pk=approval_id(self.asset), target_kind=KIND,
            target_id=str(self.asset.pk), component_id=self.asset.component_id, status='reserved',
            fingerprint='reviewed-wide-source', scope={'version':1,'profile':WIDE_SHARE,
                'binding':binding(self.asset),'source_sha256':'a'*64,
                'task_definition':TASK.rsplit(':',1)[0]+':8','approved_at':timezone.now().isoformat()})

    def test_explicit_rebuild_carries_only_the_exact_reviewed_source_to_the_current_processor(self):
        from curriculum_api.tutor_video_layouts import approval_id, approved_wide_share
        review = self.reviewed_wide_source()
        replacement = self.queue()
        self.assertTrue(approved_wide_share(replacement, 'a'*64))
        saved = CurriculumVideoImport.objects.get(pk=approval_id(replacement)).scope
        self.assertEqual(saved['inherited_from_import_id'], str(self.asset.pk))
        self.assertEqual(saved['task_definition'], TASK)
        self.assertEqual(saved['binding'], binding(replacement))
        self.assertNotEqual(saved['binding'], review.scope['binding'])
        self.assertFalse(approved_wide_share(replacement, 'c'*64))
        self.assertEqual(replacement_import(self.asset, include_pending=False).pk, self.asset.pk)
        self.assertEqual(self.queue().pk, replacement.pk)

    def verify_player(self):
        self.asset.scope.update(live_playback_verified_video_id=VIDEO,
                                live_playback_verified_library_id=self.asset.library_id)
        self.asset.save(update_fields=['scope'])

    def test_fresh_wide_review_only_covers_the_new_replacement_and_keeps_the_ready_player(self):
        from curriculum_api.tutor_video_layouts import approval_id, approved_wide_share
        self.verify_player()
        out = StringIO()
        call_command('rebuild_tutor_recording', '--confirm-wide-share', import_id=str(self.asset.pk),
                     expected_video_id=VIDEO, source_sha256='a'*64, task_definition=TASK, stdout=out)
        self.asset.refresh_from_db()
        child = replacement_import(self.asset)
        self.assertEqual(str(child.pk), json.loads(out.getvalue())['replacement_import_id'])
        self.assertEqual(child.status, 'queued')
        self.assertEqual(self.queue(confirm_wide_share=True).pk, child.pk)
        self.assertEqual(replacement_import(self.asset, include_pending=False).pk, self.asset.pk)
        self.assertFalse(approved_wide_share(self.asset, 'a'*64))
        self.assertTrue(approved_wide_share(child, 'a'*64))
        self.assertFalse(approved_wide_share(child, 'b'*64))
        review = CurriculumVideoImport.objects.get(pk=approval_id(child))
        self.assertEqual(review.scope['reviewed_from_import_id'], str(self.asset.pk))
        self.assertEqual(review.scope['reviewed_video_id'], VIDEO)
        self.policy.scope['task_definition'] = TASK + '1'
        self.policy.save(update_fields=['scope'])
        self.assertFalse(approved_wide_share(child, 'a'*64))

    def test_fresh_review_cannot_override_a_prior_review_or_stale_player(self):
        for options in ({}, {'source_sha256':'d'*64}, {'expected_video_id':'other'}, {'task_definition':TASK+'1'}):
            with self.subTest(options=options), self.assertRaises(VideoImportError):
                self.queue(confirm_wide_share=True, **options)
        self.verify_player()
        review = self.reviewed_wide_source()
        review.scope['revoked_at'] = review.scope['approved_at']
        review.save(update_fields=['scope'])
        with self.assertRaises(VideoImportError):
            self.queue(confirm_wide_share=True)
        self.asset.refresh_from_db()
        self.assertNotIn('live_replacement_import_id', self.asset.scope)
        self.assertEqual(CurriculumVideoImport.objects.filter(target_kind='live_session').count(), 1)

    def test_fresh_review_cannot_attach_to_an_existing_unreviewed_job(self):
        from curriculum_api.tutor_video_layouts import approved_wide_share
        self.verify_player()
        child = self.queue()
        with self.assertRaises(VideoImportError):
            self.queue(confirm_wide_share=True)
        self.assertFalse(approved_wide_share(child, 'a'*64))

    def test_rebuild_does_not_inherit_missing_or_changed_wide_source_review(self):
        from curriculum_api.tutor_video_layouts import WIDE_SHARE
        self.asset.scope['tutor_video_receipt']['layout_profile'] = WIDE_SHARE
        self.asset.save(update_fields=['scope'])
        with self.assertRaises(VideoImportError): self.queue()
        self.assertEqual(CurriculumVideoImport.objects.filter(target_kind='live_session').count(), 1)
        review = self.reviewed_wide_source()
        for key,value in (('binding','wrong'),('source_sha256','c'*64),('profile','unrecognized'),
                          ('approved_at','invalid'), ('task_definition','invalid'),
                          ('task_definition',TASK.replace('123456789012','000000000000'))):
            original = review.scope[key]; review.scope[key] = value; review.save(update_fields=['scope'])
            with self.subTest(key=key), self.assertRaises(VideoImportError): self.queue()
            review.scope[key] = original; review.save(update_fields=['scope'])
        self.asset.refresh_from_db()
        self.assertNotIn('live_replacement_import_id', self.asset.scope)

    def test_upgrade_is_idempotent_same_destination_and_keeps_the_current_ready_video(self):
        replacement = self.queue()
        again = self.queue()  # Stale object is also safe under the owner row lock.
        self.assertEqual(replacement.pk, again.pk)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.status, 'ready')
        self.assertEqual(self.asset.video_id, VIDEO)
        self.assertEqual(self.asset.scope['live_replacement_import_id'], str(replacement.pk))
        self.assertEqual(replacement.library_id, self.asset.library_id)
        self.assertEqual(replacement.collection_id, self.asset.collection_id)
        self.assertEqual(replacement.scope['tutor_render_revision'], VISUAL_REVISION)
        self.assertEqual(checked_previous(replacement).pk, self.asset.pk)
        self.assertEqual(replacement_import(self.asset, include_pending=False).pk, self.asset.pk)
        self.assertNotIn('captions_state', replacement.scope)
        self.assertNotIn('live_video_create_pending', replacement.scope)
        self.assertNotIn('tutor_video_receipt', replacement.scope)
        self.assertNotIn('tutor_video_binding', replacement.scope)
        self.assertEqual(CurriculumVideoImport.objects.filter(target_kind='live_session').count(), 2)

    def test_stale_video_hash_or_wrong_active_processor_cannot_queue_a_rebuild(self):
        for changes in ({'expected_video_id':'different'}, {'source_sha256':'c'*64}, {'task_definition':TASK+'0'}):
            with self.subTest(changes=changes), self.assertRaises(VideoImportError):
                self.queue(**changes)
        self.assertEqual(CurriculumVideoImport.objects.filter(target_kind='live_session').count(), 1)

    def test_paused_policy_does_not_queue_or_change_the_current_player(self):
        self.policy.scope['enabled'] = False; self.policy.save(update_fields=['scope'])
        with self.assertRaises(VideoImportError): self.queue()
        self.asset.refresh_from_db()
        self.assertNotIn('live_replacement_import_id', self.asset.scope)
        self.assertEqual(self.asset.video_id, VIDEO)

    def test_operator_command_only_queues_the_verified_replacement(self):
        output = StringIO()
        call_command('rebuild_tutor_recording', import_id=str(self.asset.pk), expected_video_id=VIDEO,
                     source_sha256='a'*64, task_definition=TASK, stdout=output)
        result = json.loads(output.getvalue())
        self.assertTrue(result['queued_only'])
        self.assertEqual(result['video_deletions'], 0)
        self.assertEqual(result['microsoft_writes'], 0)
        self.asset.refresh_from_db()
        self.assertEqual(result['replacement_import_id'], self.asset.scope['live_replacement_import_id'])

    def test_unverified_or_already_correct_output_cannot_be_rebuilt(self):
        self.asset.scope['tutor_video_receipt']['decode_verified'] = False
        self.assertFalse(processed_source(self.asset))
        with self.assertRaises(VideoImportError): self.queue()
        self.asset.scope['tutor_video_receipt']['decode_verified'] = True
        self.asset.scope['tutor_video_receipt']['visual_revision'] = VISUAL_REVISION
        with self.assertRaises(VideoImportError): self.queue()

    def test_previous_camera_revision_can_be_upgraded_without_replacing_ready_playback(self):
        self.asset.scope['tutor_video_receipt']['visual_revision'] = 'shared-and-verified-speaker-2'
        self.asset.save(update_fields=['scope'])
        replacement = self.queue()
        self.assertEqual(replacement.scope['tutor_render_revision'], VISUAL_REVISION)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.status, 'ready')
        self.assertEqual(self.asset.video_id, VIDEO)

    def test_in_flight_revision_three_keeps_its_player_and_can_finish_after_revision_four_release(self):
        child = self.queue()
        child.scope['tutor_render_revision'] = 'shared-and-verified-speaker-3'
        child.save(update_fields=['scope'])
        self.asset.refresh_from_db()
        self.assertEqual(checked_previous(child).pk, self.asset.pk)
        self.assertEqual(replacement_import(self.asset, include_pending=False).pk, self.asset.pk)
        child.status, child.video_id = 'ready', '33333333-3333-4333-8333-333333333333'
        child.scope.update(tutor_video_version=VERSION, tutor_video_receipt={
            **self.asset.scope['tutor_video_receipt'], 'binding':binding(child),
            'video_id':child.video_id, 'visual_revision':'shared-and-verified-speaker-3'})
        child.save()
        self.assertTrue(processed_source(child))
        self.assertEqual(replacement_import(self.asset, include_pending=False).pk, child.pk)

    def test_replacement_scope_library_collection_and_revision_cannot_be_changed(self):
        replacement = self.queue()
        for field, value in (('library_id','796471'), ('collection_id','different'), ('target_id','other-series')):
            original = getattr(replacement, field)
            setattr(replacement, field, value)
            with self.subTest(field=field), self.assertRaises(VideoImportError): checked_previous(replacement)
            setattr(replacement, field, original)
        replacement.scope['cohort_id'] = 'OTHER'
        with self.assertRaises(VideoImportError): checked_previous(replacement)
        replacement.scope['cohort_id'] = 'COHORT'
        replacement.scope['tutor_render_revision'] = 'unknown'
        with self.assertRaises(VideoImportError): checked_previous(replacement)

    def test_pending_or_failed_replacement_projects_the_original_player(self):
        from ...session_bunny import publish_outcome
        replacement = self.queue()
        cursor = MagicMock()
        cursor.fetchall.return_value = [('ART',)]
        connections = {'default': MagicMock()}
        connections['default'].cursor.return_value.__enter__.return_value = cursor
        for status in ('queued', 'processing', 'failed'):
            replacement.status = status
            with patch('curriculum_api.session_bunny.connections', connections):
                publish_outcome(replacement)
            payload = json.loads(cursor.execute.call_args_list[-2].args[1][0])
            self.assertEqual(payload['videoId'], VIDEO)
            self.assertEqual(payload['state'], 'ready')
            self.assertEqual(payload['importId'], str(self.asset.pk))

    def test_ready_replacement_requires_protected_playback_before_projection(self):
        from ...session_bunny import publish_outcome
        replacement = self.queue(); replacement.status = 'ready'; replacement.video_id = '22222222-2222-4222-8222-222222222222'
        with patch('curriculum_api.session_bunny.connections') as connections:
            with self.assertRaisesRegex(VideoImportError, 'playback must be verified'):
                publish_outcome(replacement)
            connections.__getitem__.assert_not_called()

    def test_material_library_upgrade_verifies_its_own_protected_player(self):
        replacement = self.queue(); replacement.status = 'ready'; replacement.video_id = '22222222-2222-4222-8222-222222222222'
        client = Mock()
        client.request.return_value = {'video':{'guid':replacement.video_id,'videoLibraryId':798153}}
        client.verify_embed.return_value = True
        with patch('curriculum_api.meetings.infrastructure.live_recording_migration.signed_embed', return_value='https://player.invalid/?token=test&expires=123'), \
                patch('curriculum_api.meetings.infrastructure.live_recording_migration.require_live_credentials') as live:
            verify_live_playback(replacement, client)
        live.assert_not_called()
        self.assertEqual(replacement.scope['live_playback_verified_video_id'], replacement.video_id)
        self.assertEqual(replacement.scope['live_playback_verified_library_id'], '798153')
        self.assertEqual(replacement.scope['playback_verification_policy'], 'existing_library')
        self.assertIs(client.verify_embed.call_args.kwargs['require_token_rejection'], False)

    def test_invalid_protected_player_never_marks_replacement_verified(self):
        replacement = self.queue(); replacement.status = 'ready'; replacement.video_id = '22222222-2222-4222-8222-222222222222'
        client = Mock(); client.request.return_value = {'video':{'guid':'wrong'}}
        with patch('curriculum_api.meetings.infrastructure.live_recording_migration.signed_embed', return_value='https://player.invalid/?token=test&expires=123'):
            with self.assertRaises(VideoImportError): verify_live_playback(replacement, client)
        self.assertNotIn('live_playback_verified_video_id', replacement.scope)

    def test_second_reviewed_render_retains_previous_ready_player_until_complete(self):
        first = self.queue()
        first.status = 'ready'; first.video_id = '22222222-2222-4222-8222-222222222222'
        receipt = {**self.asset.scope['tutor_video_receipt'], 'binding': binding(first),
                   'video_id': first.video_id, 'visual_revision': 'shared-and-verified-speaker-1'}
        first.scope.update(tutor_render_revision='shared-and-verified-speaker-1',
                           tutor_video_version=VERSION, tutor_video_receipt=receipt)
        first.save()
        second = queue_visual_upgrade(first, expected_video_id=first.video_id,
                                     source_sha256='a'*64, task_definition=TASK)
        self.asset.refresh_from_db()
        self.assertEqual(replacement_import(self.asset).pk, second.pk)
        self.assertEqual(replacement_import(self.asset, include_pending=False).pk, first.pk)
        second.status = 'failed'; second.save(update_fields=['status'])
        self.assertEqual(replacement_import(self.asset, include_pending=False).pk, first.pk)
        second.status = 'ready'; second.save(update_fields=['status'])
        self.assertEqual(replacement_import(self.asset, include_pending=False).pk, second.pk)
        second.scope['cohort_id'] = 'OTHER'; second.save(update_fields=['scope'])
        with self.assertRaises(VideoImportError): replacement_import(self.asset)

    def test_legacy_render_stays_valid_but_detached_head_cannot_start_an_upgrade(self):
        first = self.queue()
        first.scope['tutor_render_revision'] = 'shared-and-verified-speaker-1'
        first.save(update_fields=['scope'])
        self.assertEqual(checked_previous(first).pk, self.asset.pk)
        self.asset.scope.pop('live_replacement_import_id', None); self.asset.save(update_fields=['scope'])
        first.status = 'ready'; first.video_id = VIDEO
        first.scope.update(tutor_video_version=VERSION, tutor_video_receipt={
            **self.asset.scope['tutor_video_receipt'], 'binding': binding(first),
            'visual_revision': 'shared-and-verified-speaker-1'})
        first.save()
        with self.assertRaises(VideoImportError):
            queue_visual_upgrade(first, expected_video_id=VIDEO, source_sha256='a'*64, task_definition=TASK)

    def test_cycles_and_nested_non_visual_migrations_cannot_change_playback(self):
        first = self.queue()
        first.scope['live_replacement_import_id'] = str(self.asset.pk)
        first.save(update_fields=['scope'])
        self.asset.refresh_from_db()
        with self.assertRaises(VideoImportError): replacement_import(self.asset)
        first.scope.pop('live_replacement_import_id')
        first.save(update_fields=['scope'])
        child = CurriculumVideoImport.objects.create(target_kind='live_session', target_id='SERIES',
            component_id='ART', fingerprint='unverified-nested', status='queued',
            source_url=first.source_url, source_at_start=first.source_at_start,
            library_id='798153', collection_id='collection',
            scope={**first.scope, 'previous_live_import_id': str(first.pk), 'tutor_render_revision': 'unknown'})
        first.scope['live_replacement_import_id'] = str(child.pk); first.save(update_fields=['scope'])
        with self.assertRaises(VideoImportError): replacement_import(self.asset)

    def test_changed_microsoft_bytes_cannot_replace_a_reviewed_ready_source(self):
        from ...meetings.infrastructure.tutor_video_rebuild import verify_visual_source
        from ...tutor_video_vision import PrivacyReview
        candidate = self.queue()
        verify_visual_source(candidate, 'a'*64)
        with self.assertRaises(PrivacyReview) as failure:
            verify_visual_source(candidate, 'c'*64)
        self.assertEqual(failure.exception.review_code, 'visual_upgrade_source_hash_changed')
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.status, 'ready')
        self.assertEqual(self.asset.video_id, VIDEO)
