"""Synthetic occurrences only. No real network or database access."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from coach_api import recordings_transcripts as transport, recordings_evidence as evidence
from coach_api.recordings_calendar_media import calendar_context, calendar_record
from coach_api.recordings_saved_evidence import empty_evidence

START = datetime(2026, 10, 22, 9, tzinfo=timezone.utc)
END = START.replace(hour=10)


class CaptionRetryTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch('socket.socket', side_effect=AssertionError('Network forbidden')))
        self.context = calendar_context('coach@example.invalid', 'event', START, END)
        self.artifact = {'graph_artifact_id': 'recording'}
        self.job = SimpleNamespace(context=self.context, owner_email='coach@example.invalid',
                                   result={'artifacts': [self.artifact], 'base': 'users/source/onlineMeetings/source'})
        self.asset = SimpleNamespace(pk='synthetic-import', status='ready', video_id='existing-video',
            library_id='existing-library', scope={'context': self.context, 'owner_email': self.job.owner_email,
                'graph_artifact_id': 'recording'}, save=Mock())
        self.read = self.enterContext(patch.object(transport, 'recording_captions', return_value=None))
        self.reference = self.enterContext(patch('curriculum_api.shared_recordings.is_reference', return_value=False))
        self.owner = self.enterContext(patch('curriculum_api.shared_recordings.reference_owner'))
        self.client = Mock()
        self.wake = self.enterContext(patch('coach_api.recordings_bunny._wake_caption_references'))
        def save_caption_scope(asset, expected, updated):
            asset.scope = dict(updated)
            asset.save(update_fields=['scope','updated_at'])
            return True
        self.journal = self.enterContext(patch('coach_api.recordings_bunny._save_caption_scope',side_effect=save_caption_scope))

    def refresh(self):
        from coach_api.recordings_bunny import refresh_captions
        refresh_captions(self.asset, job=self.job, artifact=self.artifact, client=self.client)

    def test_no_matching_source_stays_pending_without_uploading_or_creating_a_failure(self):
        self.refresh()
        self.assertEqual(self.asset.scope['captions_state'], 'pending')
        self.assertEqual(self.asset.scope['captions_reason'], 'waiting_matching_transcript')
        self.assertNotIn('captions_failure', self.asset.scope)
        self.client.caption.assert_not_called()
        self.assertEqual((self.asset.status, self.asset.video_id), ('ready', 'existing-video'))

    def test_missing_source_retry_is_prompt_when_new_and_bounded_when_old(self):
        now = datetime(2026, 12, 3, 11, tzinfo=timezone.utc)
        for age, delay in ((600, 300), (7200, 3600), (172800, 21600)):
            with self.subTest(age=age), patch('coach_api.recordings_bunny.timezone.now', return_value=now):
                self.artifact['end_datetime'] = (now - timedelta(seconds=age)).isoformat()
                self.refresh()
                self.assertEqual(datetime.fromisoformat(self.asset.scope['captions_next_check']),now+timedelta(seconds=delay))
                self.assertEqual(self.asset.scope['captions_state'],'pending')
                self.assertNotIn('captions_failure',self.asset.scope)
        self.wake.assert_not_called()
        from coach_api.recordings_bunny import _missing_caption_delay
        self.assertEqual(_missing_caption_delay('malformed',now),3600)

    def test_only_confirmed_original_text_wakes_references(self):
        self.read.return_value = 'WEBVTT\n\nSynthetic verified text'
        self.refresh()
        self.wake.assert_called_once()
        self.assertEqual(self.wake.call_args.args[0],self.asset)
        self.assertEqual(self.asset.scope['captions_state'],'ready')
        self.reference.return_value=True
        self.wake.reset_mock()
        self.owner.return_value=SimpleNamespace(pk='original-owner',scope={
            'captions_state':'ready','microsoft_captions_vtt':self.read.return_value})
        self.refresh()
        self.wake.assert_not_called()

    def test_reference_clock_failure_keeps_confirmed_original_and_text(self):
        self.read.return_value='WEBVTT\n\nSynthetic verified text'
        self.wake.side_effect=RuntimeError('PRIVATE')
        with self.assertLogs('coach_api.recordings_bunny',level='WARNING') as logs:
            self.refresh()
        self.assertEqual(self.asset.scope['captions_state'],'ready')
        self.assertEqual(self.asset.scope['microsoft_captions_vtt'],self.read.return_value)
        self.assertNotIn('PRIVATE',''.join(logs.output))

    def test_verified_shared_reference_never_repeats_microsoft_or_caption_upload(self):
        self.reference.return_value = True
        content = 'WEBVTT\n\nSynthetic original text'
        self.owner.return_value = SimpleNamespace(pk='original-owner', scope={
            'captions_state': 'ready', 'microsoft_captions_vtt': content})
        self.refresh()
        self.assertEqual(self.asset.scope['captions_state'], 'ready')
        self.assertEqual(self.asset.scope['captions_source_import_id'], 'original-owner')
        self.assertEqual(self.asset.scope['microsoft_captions_vtt'], content)
        self.read.assert_not_called(); self.client.caption.assert_not_called()
        self.owner.assert_called_once_with(self.asset)

    def test_shared_reference_waits_for_its_verified_owner_without_polling_microsoft(self):
        self.reference.return_value = True
        self.owner.return_value = SimpleNamespace(pk='original-owner', scope={'microsoft_base': self.job.result['base']})
        self.refresh()
        self.assertEqual(self.asset.scope['captions_state'], 'pending')
        self.assertEqual(self.asset.scope['captions_reason'], 'shared_source_pending')
        self.read.assert_not_called(); self.client.caption.assert_not_called()

    def test_legacy_ready_reference_recovers_downloadable_text_from_verified_owner(self):
        self.asset.scope['captions_state'] = 'ready'
        self.reference.return_value = True
        content = 'WEBVTT\n\nSynthetic recovered source'
        self.owner.return_value = SimpleNamespace(pk='original-owner',scope={
            'captions_state':'ready','microsoft_captions_vtt':content})
        self.refresh()
        self.assertEqual(self.asset.scope['microsoft_captions_vtt'],content)
        self.assertEqual(self.asset.scope['captions_text_state'],'ready')
        self.read.assert_not_called();self.client.caption.assert_not_called()

    def test_legacy_ready_track_stays_ready_when_its_missing_text_read_needs_retry(self):
        self.asset.scope['captions_state'] = 'ready'
        self.reference.return_value = True
        self.owner.return_value = SimpleNamespace(pk='original-owner',scope={'captions_state':'ready'})
        self.read.side_effect = TimeoutError('PRIVATE')
        self.refresh()
        self.assertEqual(self.asset.scope['captions_state'],'ready')
        self.assertEqual(self.asset.scope['captions_text_state'],'failed')
        self.assertEqual(self.asset.scope['captions_failure']['type'],'TimeoutError')
        self.client.caption.assert_not_called()

    def test_legacy_cached_header_is_normalized_once_instead_of_starving_the_queue(self):
        self.asset.scope.update(captions_state='ready',microsoft_captions_vtt=' \nWEBVTT\n\nSynthetic')
        self.reference.return_value = True
        self.refresh()
        self.assertTrue(self.asset.scope['microsoft_captions_vtt'].startswith('WEBVTT'))
        self.asset.save.assert_called_once()
        self.read.assert_not_called();self.client.caption.assert_not_called()

    def test_shared_reference_keeps_matching_text_from_a_different_verified_endpoint(self):
        self.reference.return_value = True
        self.owner.return_value = SimpleNamespace(pk='original-owner', scope={'microsoft_base': 'users/other/onlineMeetings/other'})
        content = 'WEBVTT\n\nSynthetic own verified text'
        self.read.return_value = content
        self.refresh()
        self.read.assert_called_once()
        self.assertEqual(self.asset.scope['microsoft_captions_vtt'], content)
        self.assertEqual(self.asset.scope['captions_state'], 'pending')
        self.client.caption.assert_not_called()

    def test_unverified_reference_cannot_inherit_ready_captions(self):
        self.reference.return_value = True
        self.owner.side_effect = ValueError('PRIVATE owner or source changed')
        self.refresh()
        self.assertEqual(self.asset.scope['captions_state'], 'failed')
        self.assertNotIn('captions_source_import_id', self.asset.scope)
        self.read.assert_not_called(); self.client.caption.assert_not_called()

    def test_caption_code_failure_is_sanitized_and_retry_reuses_the_original_text(self):
        self.read.return_value = 'WEBVTT\n\nSynthetic source words'
        self.client.caption.side_effect = TypeError('PRIVATE token and provider URL')
        self.refresh()
        self.assertEqual(self.asset.scope['captions_state'], 'failed')
        self.assertEqual(self.asset.scope['captions_failure']['type'], 'TypeError')
        self.assertEqual(self.asset.scope['captions_failure']['stage'], 'publication')
        self.assertEqual(self.asset.scope['captions_failures'], 1)
        self.assertNotIn('PRIVATE', str(self.asset.scope['captions_failure']))
        self.assertEqual((self.asset.status, self.asset.video_id), ('ready', 'existing-video'))
        self.client.caption.side_effect = None
        self.refresh()
        self.assertEqual(self.asset.scope['captions_state'], 'ready')
        self.assertNotIn('captions_failure', self.asset.scope)
        self.assertNotIn('captions_failures', self.asset.scope)
        self.read.assert_called_once()
        self.assertEqual(self.client.caption.call_count, 2)

    def test_provider_cooldown_is_not_shortened_and_real_failures_keep_their_counter(self):
        from django.utils import timezone as django_timezone
        self.read.side_effect = HTTPError('https://example.invalid/private', 429, 'PRIVATE',
                                         {'Retry-After': '7200'}, None)
        before = django_timezone.now()
        self.refresh(); self.refresh()
        self.assertEqual(self.asset.scope['captions_failures'], 2)
        self.assertEqual(self.asset.scope['captions_failure']['http_status'], 429)
        retry = datetime.fromisoformat(self.asset.scope['captions_next_check'])
        self.assertGreaterEqual((retry-before).total_seconds(), 7200)
        self.assertEqual(self.asset.status, 'ready')


class CaptionQueueTests(TestCase):
    def test_caption_journal_does_not_undo_verified_transfer_before_its_final_save(self):
        import uuid
        from curriculum_api.models import CurriculumVideoImport
        from coach_api.recordings_bunny import _save_caption_scope
        asset=CurriculumVideoImport.objects.create(target_kind='coach_recording',status='uploading',
            fingerprint=uuid.uuid4().hex,video_id='verified-video',scope={'captions_state':'pending'})
        asset.status='ready'
        before=dict(asset.scope)
        self.assertTrue(_save_caption_scope(asset,before,{**before,'microsoft_captions_vtt':'WEBVTT\n\nVerified'}))
        self.assertEqual(asset.status,'ready')
        self.assertEqual(CurriculumVideoImport.objects.get(pk=asset.pk).status,'uploading')
        before=dict(asset.scope)
        current=CurriculumVideoImport.objects.get(pk=asset.pk)
        current.scope['unrelated']='newer';current.save(update_fields=['scope'])
        self.assertFalse(_save_caption_scope(asset,before,{**before,'captions_state':'ready'}))
        self.assertEqual(asset.status,'ready');self.assertEqual(asset.scope['unrelated'],'newer')

    def test_stale_refresh_cannot_overwrite_an_owner_wakeup_or_unrelated_scope(self):
        import uuid
        from django.utils import timezone as clock
        from curriculum_api.models import CurriculumVideoImport
        from coach_api.recordings_bunny import _save_caption_scope,_wake_caption_references
        now=clock.now();later=(now+timedelta(hours=6)).isoformat()
        def asset(scope):
            return CurriculumVideoImport.objects.create(target_kind='coach_recording',status='ready',
                fingerprint=uuid.uuid4().hex,library_id='10',video_id='same-video',scope=scope)
        original=asset({'captions_state':'ready','microsoft_captions_vtt':'WEBVTT\n\nVerified'})
        linked=asset({'shared_recording_owner_id':str(original.pk),'captions_state':'pending','captions_next_check':later})
        stale=dict(linked.scope)
        _wake_caption_references(original,now)
        current=CurriculumVideoImport.objects.get(pk=linked.pk)
        current.scope['unrelated']={'keep':'newer update'};current.save(update_fields=['scope'])
        self.assertFalse(_save_caption_scope(linked,stale,{**stale,'captions_next_check':later}))
        self.assertEqual(linked.scope['captions_next_check'],now.isoformat())
        self.assertEqual(linked.scope['unrelated'],{'keep':'newer update'})
        fresh=dict(linked.scope)
        self.assertTrue(_save_caption_scope(linked,fresh,{**fresh,'captions_state':'ready'}))
        self.assertEqual(linked.scope['unrelated'],{'keep':'newer update'})

    def test_changed_caption_destination_cannot_receive_stale_completion(self):
        import uuid
        from curriculum_api.models import CurriculumVideoImport
        from coach_api.recordings_bunny import _save_caption_scope
        asset=CurriculumVideoImport.objects.create(target_kind='coach_recording',status='ready',
            fingerprint=uuid.uuid4().hex,video_id='before',scope={'captions_state':'pending'})
        before=dict(asset.scope)
        CurriculumVideoImport.objects.filter(pk=asset.pk).update(video_id='after')
        self.assertFalse(_save_caption_scope(asset,before,{'captions_state':'ready'}))
        self.assertEqual(asset.video_id,'after');self.assertEqual(asset.scope,before)

    def test_ready_original_wakes_only_its_incomplete_shared_players_without_replacing_scope(self):
        import uuid
        from django.utils import timezone as clock
        from curriculum_api.models import CurriculumVideoImport
        from coach_api.recordings_bunny import _wake_caption_references
        now=clock.now();later=(now+timedelta(hours=6)).isoformat()
        def asset(**values):
            return CurriculumVideoImport.objects.create(target_kind='coach_recording',status='ready',
                fingerprint=uuid.uuid4().hex,library_id='10',video_id='same-video',**values)
        original=asset(scope={'captions_state':'ready','microsoft_captions_vtt':'WEBVTT\n\nVerified'})
        scope={'shared_recording_owner_id':str(original.pk),'captions_state':'pending',
               'captions_next_check':later,'unrelated':{'keep':'value'}}
        linked=asset(scope=scope)
        null_text=asset(scope={**scope,'captions_state':'ready','microsoft_captions_vtt':None})
        complete=asset(scope={**scope,'captions_state':'ready','microsoft_captions_vtt':'WEBVTT\n\nVerified'})
        foreign=asset(scope={**scope,'shared_recording_owner_id':str(uuid.uuid4())})
        other_video=asset(scope=scope);other_video.video_id='different';other_video.save(update_fields=['video_id'])
        _wake_caption_references(original,now)
        for row in (linked,null_text,complete,foreign,other_video):row.refresh_from_db()
        self.assertEqual(linked.scope,{**scope,'captions_next_check':now.isoformat()})
        self.assertEqual(linked.status,'ready')
        self.assertEqual(null_text.scope['captions_next_check'],now.isoformat())
        for row in (complete,foreign,other_video):self.assertEqual(row.scope['captions_next_check'],later)

    def test_ready_reference_without_text_remains_due_but_owners_and_complete_text_do_not(self):
        import uuid
        from django.utils import timezone as django_timezone
        from curriculum_api.models import CurriculumVideoImport
        from coach_api.recordings_bunny import caption_candidates
        now=django_timezone.now()
        def asset(scope):
            return CurriculumVideoImport.objects.create(target_kind='coach_recording',status='ready',
                fingerprint=uuid.uuid4().hex,scope=scope)
        legacy=asset({'captions_state':'ready','captions_source_import_id':'verified-owner'})
        ordinary=asset({'captions_state':'pending'})
        owner=asset({'captions_state':'ready'})
        null_owner=asset({'captions_state':'ready','captions_source_import_id':None})
        complete=asset({'captions_state':'ready','captions_source_import_id':'verified-owner',
                        'microsoft_captions_vtt':'WEBVTT\n\nSynthetic'})
        waiting=asset({'captions_state':'ready','captions_source_import_id':'verified-owner',
                       'captions_next_check':now.replace(year=now.year+1).isoformat()})
        rows=list(caption_candidates(limit=10,now=now))
        self.assertEqual({row.pk for row in rows},{legacy.pk,ordinary.pk})
        self.assertTrue({owner.pk,null_owner.pk,complete.pk,waiting.pk}.isdisjoint({row.pk for row in rows}))


class TranscriptReadTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.enterContext(patch('socket.socket', side_effect=AssertionError('Network forbidden')))
        self.context = calendar_context('coach@example.invalid', 'event', START, END)
        self.record = calendar_record(self.context)
        self.job = SimpleNamespace(context=self.context, result={'base': 'users/owner/onlineMeetings/online'})
        self.enterContext(patch('coach_api.views.get_graph_settings', return_value={'base_url': 'https://graph.microsoft.com/v1.0'}))
        self.graph = self.enterContext(patch('coach_api.views.microsoft_graph_request', return_value={'value': [
            {'id': 'transcript', 'createdDateTime': START.isoformat(), 'endDateTime': END.isoformat()}]}))
        self.content = self.enterContext(patch.object(transport, '_content', return_value='WEBVTT\n\nSynthetic verified transcript'))

    def test_one_occurrence_is_read_once_and_reused_by_downloads_and_keywords(self):
        result = transport.microsoft_transcript(self.record, self.job)
        self.assertEqual(result['state'], 'available')
        self.assertEqual(result['transcript']['source'], 'microsoft')
        self.assertEqual(transport.microsoft_transcript(self.record, self.job), result)
        self.assertEqual(transport.cached_microsoft_transcript(self.record, self.job), result['transcript'])
        self.graph.assert_called_once_with('GET', 'users/owner/onlineMeetings/online/transcripts')
        self.content.assert_called_once_with('users/owner/onlineMeetings/online', 'transcript')

    def test_captions_keep_recording_offset_and_reuse_cached_original_vtt(self):
        self.content.return_value = 'WEBVTT\n\n00:00:00.000 --> 00:00:05.000\n<v Tutor>Saved words\n'
        recording = {'graph_artifact_id': 'recording', 'created_datetime': START.replace(second=2),
                     'end_datetime': END}
        result = transport.recording_captions(self.record, self.job, recording)
        self.assertIn('00:00:00.000 --> 00:00:03.000', result)
        self.assertIn('Tutor: Saved words', result)
        self.assertEqual(transport.recording_captions(self.record, self.job, recording), result)
        self.content.assert_called_once()

    def test_captions_refuse_untimed_and_other_calls_without_generating_new_text(self):
        recording = {'graph_artifact_id': 'recording', 'created_datetime': START, 'end_datetime': END,
                     'call_id': 'THIS'}
        self.graph.return_value = {'value': [{'id': 'wrong', 'createdDateTime': START.isoformat(),
            'endDateTime': END.isoformat(), 'callId': 'OTHER'}]}
        self.assertIsNone(transport.recording_captions(self.record, self.job, recording))
        self.content.assert_not_called()
        self.assertIsNone(transport.recording_captions(self.record, self.job, {'graph_artifact_id': 'untimed'}))

    def test_published_transcript_is_read_before_scheduled_end_without_claiming_call_ended(self):
        self.graph.return_value['value'][0]['endDateTime'] = START.replace(minute=15).isoformat()
        with patch.object(transport.timezone, 'now', return_value=START.replace(minute=30)):
            result = transport.microsoft_transcript(self.record, self.job)
        self.assertEqual(result['state'], 'available')
        self.assertIn('Synthetic verified transcript', result['transcript']['content'])
        self.graph.assert_called_once()

    def test_missing_is_not_an_outage_and_another_occurrence_is_never_selected(self):
        self.graph.return_value = {'value': [{'id': 'old', 'createdDateTime': START.replace(day=21).isoformat(), 'endDateTime': END.replace(day=21).isoformat()}]}
        self.assertEqual(transport.microsoft_transcript(self.record, self.job)['state'], 'missing')
        self.content.assert_not_called()

    def test_more_than_five_transcript_parts_are_retained_and_cached(self):
        self.graph.return_value={'value':[{'id':f'part-{index}','createdDateTime':START.isoformat(),'endDateTime':END.isoformat()} for index in range(7)]}
        self.content.side_effect=[f'WEBVTT\n\nSynthetic part {index}' for index in range(7)]
        value=transport.microsoft_transcript(self.record,self.job)
        self.assertEqual(value['state'],'available');self.assertEqual(value['transcript']['partCount'],7)
        for index in range(7):self.assertIn(f'Synthetic part {index}',value['transcript']['content'])
        self.assertEqual(transport.microsoft_transcript(self.record,self.job),value)
        self.graph.assert_called_once();self.assertEqual(self.content.call_count,7)

    def test_explicit_check_keeps_saved_text_and_recovers_additional_microsoft_parts(self):
        saved={**empty_evidence('matched'),'transcript':{'content':'Saved original part','durationSeconds':None,'updatedAt':None}}
        result=evidence.check_microsoft_transcript(self.record,self.job,saved)
        self.assertIn('Saved original part',result['transcript']['content'])
        self.assertIn('Synthetic verified transcript',result['transcript']['content'])
        self.assertEqual(result['transcript']['partCount'],2)

    def test_other_owner_or_future_or_unverified_job_does_not_contact_microsoft(self):
        other = calendar_record({**self.context, 'owner': 'other@example.invalid'})
        self.assertEqual(transport.microsoft_transcript(other, self.job)['code'], 'meeting_identity_pending')
        self.assertEqual(transport.microsoft_transcript(self.record, None)['code'], 'meeting_identity_pending')
        future_context = calendar_context('coach@example.invalid', 'event', START.replace(year=2099), END.replace(year=2099))
        future_job = SimpleNamespace(context=future_context, result=self.job.result)
        self.assertEqual(transport.microsoft_transcript(calendar_record(future_context), future_job)['state'], 'unavailable')
        self.graph.assert_not_called()
        self.assertIsNone(transport.cached_microsoft_transcript(other, self.job))

    def test_permission_failure_is_visible_and_does_not_return_private_provider_details(self):
        error = RuntimeError('Private provider path and message')
        error.__cause__ = HTTPError('https://graph.microsoft.com', 403, 'Private', {}, None)
        self.graph.side_effect = error
        result = transport.microsoft_transcript(self.record, self.job)
        self.assertEqual(result['code'], 'microsoft_access_denied')
        self.assertEqual(result['state'], 'unavailable')
        self.assertNotIn('Private', str(result))

    def test_retry_can_recover_immediately_after_provider_failure(self):
        self.graph.side_effect = HTTPError('https://graph.microsoft.com', 403, 'Private', {}, None)
        self.assertEqual(transport.microsoft_transcript(self.record, self.job)['state'], 'unavailable')
        self.graph.side_effect = None
        result = transport.microsoft_transcript(self.record, self.job)
        self.assertEqual(result['state'], 'available')
        self.assertEqual(self.graph.call_count, 2)
        self.content.assert_called_once()

    def test_failed_additional_check_keeps_verified_cached_text_for_pdf(self):
        saved = transport.microsoft_transcript(self.record, self.job)['transcript']
        self.graph.side_effect = HTTPError('https://graph.microsoft.com', 403, 'Private', {}, None)
        with patch.object(transport, 'recent_read', side_effect=lambda kind, identity, read, **kwargs: read()):
            self.assertEqual(transport.microsoft_transcript(self.record, self.job)['state'], 'unavailable')
        self.assertEqual(transport.cached_microsoft_transcript(self.record, self.job), saved)

    def test_repeated_or_foreign_pagination_never_returns_partial_transcript(self):
        self.graph.return_value = {'value': [], '@odata.nextLink': 'https://graph.microsoft.com/v1.0/users/foreign/onlineMeetings/other/transcripts'}
        self.assertEqual(transport.microsoft_transcript(self.record, self.job)['state'], 'unavailable')
        self.content.assert_not_called()
        self.graph.assert_called_once()

    def test_saved_report_and_transcript_do_not_trigger_microsoft_or_local_fallback(self):
        saved = {**empty_evidence('matched'), 'transcript': {'content': 'Original source text'}}
        with patch.object(evidence, 'source_evidence', return_value=saved), \
                patch.object(evidence, 'local_transcript', side_effect=AssertionError('No extra reads')):
            self.assertEqual(evidence.saved_evidence(self.record, self.job, part='evidence'), saved)
        self.graph.assert_not_called()

    def test_cached_transcript_recovers_missing_source_without_fabricating_ai(self):
        transport.microsoft_transcript(self.record, self.job)
        self.graph.reset_mock()
        with patch.object(evidence, 'source_evidence', return_value=empty_evidence('not-found')), \
                patch.object(evidence, 'local_transcript', return_value=None):
            result = evidence.saved_evidence(self.record, self.job, part='evidence')
        self.assertEqual(result['state'], 'matched')
        self.assertEqual(result['analysisState'], 'not-found')
        self.assertTrue(result['transcript']['content'])
        self.assertEqual(result['analyses'], [])
        self.graph.assert_not_called()

    def test_local_transcript_uses_owner_event_and_occurrence_across_native_booking_keys(self):
        with patch.object(transport, 'connections') as databases:
            cursor = databases.__getitem__.return_value.cursor.return_value.__enter__.return_value
            cursor.fetchall.return_value = [
                ('same', 'Verified saved text', START, END, None),
                ('duplicate', 'Verified saved text', START, END, None),
                ('other-day', 'Wrong occurrence', START.replace(day=21), END.replace(day=21), None)]
            result = transport.local_transcript(self.record)
            query, parameters = cursor.execute.call_args.args
            self.assertIn('coach_id=COALESCE', query)
            self.assertIn('calendar_event_id IS NOT DISTINCT FROM', query)
            self.assertNotIn('owner_email=', query)
            self.assertNotIn('event_key=%s', query)
            self.assertEqual(parameters, [None, self.context['owner'], None,
                                          self.context['event'], END, START])
            self.assertEqual(result['content'], 'Verified saved text')
            self.assertEqual(result['source'], 'lms')
        self.graph.assert_not_called()

class TranscriptContentTests(SimpleTestCase):
    def test_content_is_bounded_with_existing_safe_redirect_handler(self):
        with patch('coach_api.views.get_graph_settings', return_value={'base_url': 'https://graph.microsoft.com/v1.0'}), \
                patch('coach_api.views.microsoft_graph_token', return_value='synthetic-token'), \
                patch.object(transport.http, 'build_opener') as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b'WEBVTT\n\nSynthetic text'
            self.assertIn('Synthetic text', transport._content('users/owner/onlineMeetings/id', 'a/b'))
            response.read.assert_called_once_with(transport.MAX_BYTES + 1)
            self.assertIn('a%2Fb/content', opener.return_value.open.call_args.args[0].full_url)
            response.read.return_value = b'x' * (transport.MAX_BYTES + 1)
            with self.assertRaises(ValueError):
                transport._content('users/owner/onlineMeetings/id', 'id')
        with patch('coach_api.views.get_graph_settings', return_value={'base_url': 'https://foreign.invalid'}):
            with self.assertRaises(ValueError):
                transport._content('users/owner/onlineMeetings/id', 'id')
