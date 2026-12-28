"""Reviewed opening exclusions remain source-bound and never fabricate video readiness."""
from datetime import timedelta
from io import StringIO
import json
from unittest.mock import MagicMock, patch
import uuid

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from ...models import CurriculumVideoImport
from ...tutor_video_evidence import prelecture_exclusion, prelecture_review_id, PART_KIND
from ...tutor_video_policy import VERSION, binding


class PrelecturePartTests(TestCase):
    def setUp(self):
        scope={'module_id':'MODULE','series_id':'SERIES','occurrence_id':'OCC',
               'programme_id':'P','cohort_id':'C','group_id':'G','graph_artifact_id':'SOURCE'}
        self.part=CurriculumVideoImport.objects.create(target_kind='live_session',target_id='SERIES',
            component_id='INTRO',status='failed',fingerprint=uuid.uuid4().hex,scope=scope,
            source_url='https://graph.microsoft.com/v1.0/users/u/onlineMeetings/m/recordings/one/content',
            source_at_start='https://graph.microsoft.com/v1.0/users/u/onlineMeetings/m/recordings/one/content',
            library_id='123',collection_id='collection')
        self.lesson=CurriculumVideoImport.objects.create(target_kind='live_session',target_id='SERIES',
            component_id='LESSON',status='ready',fingerprint=uuid.uuid4().hex,
            scope={**scope,'tutor_video_version':VERSION},library_id='123',collection_id='collection',
            video_id=str(uuid.uuid4()),
            source_url='https://graph.microsoft.com/v1.0/users/u/onlineMeetings/m/recordings/two/content',
            source_at_start='https://graph.microsoft.com/v1.0/users/u/onlineMeetings/m/recordings/two/content')
        self.lesson.scope['tutor_video_receipt']={'version':VERSION,'decode_verified':True,
            'binding':binding(self.lesson),'source_sha256':'b'*64,'output_sha256':'c'*64,
            'video_id':self.lesson.video_id,'library_id':'123','collection_id':'collection'}
        self.lesson.save(update_fields=['scope'])
        self.job=CurriculumVideoImport.objects.create(target_kind='tutor_video_job',target_id=str(self.part.pk),
            status='reserved',fingerprint=uuid.uuid4().hex,scope={'state':'review_required',
            'reason':'shared_content_not_confirmed','binding':binding(self.part)})
        self.begin=timezone.now()-timedelta(hours=2)
        self.part_row={'created_datetime':self.begin,'end_datetime':self.begin+timedelta(minutes=5)}
        self.lesson_row={'created_datetime':self.begin+timedelta(minutes=6),'end_datetime':self.begin+timedelta(hours=1)}
        self.teacher={'id':'teacher','name':'Example Tutor','email':'tutor@example.invalid','role':'presenter',
                      'trusted_staff':True,'intervals':[(0,3600)]}
        self.part_data={'staff_verified':True,'reason':'','people':[],'cues':[]}
        self.lesson_data={'staff_verified':True,'reason':'','people':[self.teacher],
                          'cues':[{'speaker':'Example Tutor','start':0,'end':1000}]}
        command='curriculum_api.management.commands.classify_tutor_prelecture_part'
        self.current=self.enterContext(patch(command+'.current_recording',side_effect=lambda a:self.part_row if a.pk==self.part.pk else self.lesson_row))
        self.evidence=self.enterContext(patch(command+'.evidence',side_effect=lambda a,r:self.part_data if a.pk==self.part.pk else self.lesson_data))

    def approve(self,**changes):
        return call_command('classify_tutor_prelecture_part',import_id=str(self.part.pk),source_sha256='a'*64,
            following_import_id=str(self.lesson.pk),expected_following_video_id=self.lesson.video_id,
            source_reviewed=True,stdout=StringIO(),**changes)

    def test_queue_only_and_exact_replay_preserve_immutable_review(self):
        self.approve()
        journal=CurriculumVideoImport.objects.get(pk=prelecture_review_id(self.part));stamp=journal.updated_at
        self.approve();journal.refresh_from_db()
        self.assertEqual(journal.updated_at,stamp)
        self.part.refresh_from_db();self.job.refresh_from_db()
        self.assertEqual(self.part.status,'failed');self.assertEqual(self.part.video_id,'')
        self.assertEqual(self.job.scope['state'],'review_required')
        self.assertEqual(prelecture_exclusion(self.part)['source_sha256'],'a'*64)

    def test_teacher_speech_even_below_election_threshold_cannot_be_excluded(self):
        self.part_data.update(people=[self.teacher],cues=[{'speaker':'Example Tutor','start':1,'end':2}])
        with self.assertRaises(CommandError):self.approve()
        self.assertFalse(CurriculumVideoImport.objects.filter(target_kind=PART_KIND).exists())

    def test_missing_evidence_overlap_and_active_lease_remain_held(self):
        for kind in ('evidence','overlap','lease'):
            with self.subTest(kind=kind):
                self.part_data['reason']='attendance_unavailable' if kind=='evidence' else ''
                self.lesson_row['created_datetime']=self.begin+timedelta(minutes=4 if kind=='overlap' else 6)
                self.job.lease_until=timezone.now()+timedelta(minutes=1) if kind=='lease' else None
                self.job.save(update_fields=['lease_until'])
                with self.assertRaises(CommandError):self.approve()
                self.assertFalse(CurriculumVideoImport.objects.filter(target_kind=PART_KIND).exists())

    def test_changed_source_or_following_lesson_revokes_the_classification(self):
        self.approve()
        original=self.part.source_url
        self.part.source_url='https://graph.microsoft.com/other'
        self.assertIsNone(prelecture_exclusion(self.part))
        self.part.source_url=original
        self.lesson.scope['occurrence_id']='OTHER';self.lesson.save(update_fields=['scope'])
        self.assertIsNone(prelecture_exclusion(self.part))

    def test_unknown_parts_without_review_are_never_excluded(self):
        self.assertIsNone(prelecture_exclusion(self.part))
        self.assertEqual(self.part.status,'failed')

    def notice(self, **changes):
        self.part.scope['tutor_video_binding'] = binding(self.part)
        self.part.save(update_fields=['scope'])
        self.job.component_id = self.part.component_id
        self.job.save(update_fields=['component_id'])
        opts = dict(import_id=str(self.part.pk), occurrence_id='OCC', source_sha256='a'*64,
                    cancellation_confirmed=True, no_teaching_confirmed=True, source_reviewed=True)
        with patch('curriculum_api.management.commands.classify_tutor_cancellation_notice.current_recording',
                   return_value=self.part_row):
            call_command('classify_tutor_cancellation_notice', stdout=StringIO(), **{**opts, **changes})

    def test_notice_requires_exact_held_source_and_explicit_confirmation(self):
        for changes in ({'source_reviewed':False}, {'no_teaching_confirmed':False},
                        {'cancellation_confirmed':False}, {'source_sha256':'bad'}, {'occurrence_id':'OTHER'}):
            with self.assertRaises(CommandError):
                self.notice(**changes)
        self.part.lease_until = timezone.now()+timedelta(minutes=1)
        self.part.save(update_fields=['lease_until'])
        with self.assertRaises(CommandError):
            self.notice()
        self.assertFalse(CurriculumVideoImport.objects.filter(target_kind=PART_KIND).exists())

    def test_notice_publishes_only_a_retained_hidden_exclusion_and_health_acknowledgement(self):
        from curriculum_api import recording_health as health
        from curriculum_api.session_bunny import publish_outcome
        from curriculum_api.tutor_video_evidence import reviewed_part_exclusion
        from curriculum_api.tutor_video_jobs import transfer_if_required
        self.notice()
        self.notice()
        with self.assertRaises(CommandError):
            self.notice(source_sha256='b'*64)
        self.part.refresh_from_db()
        self.assertIsNone(prelecture_exclusion(self.part))
        self.assertEqual(reviewed_part_exclusion(self.part)['reason'], 'cancellation_notice')
        with patch('curriculum_api.tutor_video_jobs.configuration', return_value={'enabled':True}), \
                patch('curriculum_api.tutor_video_jobs.applies', return_value=True), \
                patch('curriculum_api.tutor_video_jobs.BunnyStream', side_effect=AssertionError('No upload')):
            self.assertTrue(transfer_if_required(self.part, {}, self.part.source_url))
        cursor = MagicMock()
        cursor.fetchall.return_value = [('INTRO',)]
        cursor.rowcount = 1
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cursor
        with patch('curriculum_api.session_bunny.connections', {'default':conn}):
            publish_outcome(self.part)
        self.assertEqual(self.part.status, 'superseded')
        payload = json.loads(cursor.execute.call_args_list[0].args[1][0])
        self.assertEqual(payload['teachingExclusion'], 'cancellation_notice')
        self.assertEqual(payload['state'], 'excluded')
        self.assertFalse(payload['videoId'])
        self.assertIn('lmsHiddenFromLearners', cursor.execute.call_args_list[1].args[0])
        self.assertEqual(cursor.execute.call_args_list[1].args[1], ['INTRO', 'OCC'])
        self.part.save(update_fields=['scope','status'])
        with patch.object(health, '_live_projections', return_value={}), \
                patch.object(health, '_coach_projections', return_value={}), \
                patch.object(health, '_discovery_health', return_value={}), \
                patch.object(health, '_verified_replacements'):
            report = health.snapshot(visual_diagnostics=True)
        row = next(row for row in report['rows'] if row['id']==health.opaque(self.part.pk))
        self.assertEqual((row['status'],row['review_reason']), ('excluded','cancellation_excluded'))
        self.assertFalse(row['published'])
        self.part.source_url += 'changed'
        self.assertIsNone(reviewed_part_exclusion(self.part))

    def test_long_opening_requires_exact_duration_and_a_verified_following_lesson(self):
        self.part_row['end_datetime'] = self.begin + timedelta(milliseconds=654780)
        self.lesson_row['created_datetime'] = self.part_row['end_datetime'] + timedelta(seconds=4)
        for duration in (None, 654779, 654781):
            with self.assertRaises(CommandError):
                self.approve(approved_opening_ms=duration)
        self.lesson_data['cues'] = []
        with self.assertRaises(CommandError):
            self.approve(approved_opening_ms=654780)
        self.assertIsNone(prelecture_exclusion(self.part))
        self.lesson_data['cues'] = [{'speaker':'Example Tutor','start':0,'end':1000}]
        self.approve(approved_opening_ms=654780)
        self.assertEqual(prelecture_exclusion(self.part)['approved_opening_ms'], 654780)

    def test_reenqueued_held_opening_can_be_reviewed_but_running_parent_cannot(self):
        self.part.status='processing';self.part.save(update_fields=['status'])
        with self.assertRaises(CommandError):self.approve()
        self.part.status='queued';self.part.save(update_fields=['status'])
        self.approve()
        self.part.refresh_from_db();self.job.refresh_from_db()
        self.assertEqual(self.part.status,'queued')
        self.assertEqual(self.job.scope['state'],'review_required')
        self.assertIsNotNone(prelecture_exclusion(self.part))

    def test_normal_worker_excludes_without_provider_calls_and_projection_is_retryable(self):
        self.approve()
        from ...tutor_video_jobs import transfer_if_required
        from ...session_bunny import publish_outcome
        with patch('curriculum_api.tutor_video_jobs.configuration',return_value={'enabled':True,'activated_at':'2020-01-01T00:00:00Z'}), \
                patch('curriculum_api.tutor_video_jobs.BunnyStream',side_effect=AssertionError('No provider operation')):
            self.assertTrue(transfer_if_required(self.part,{},self.part.source_url))
        self.assertEqual(self.part.status,'processing')
        cursor=MagicMock();cursor.fetchall.return_value=[('INTRO',)]
        connections={'default':MagicMock()};connections['default'].cursor.return_value.__enter__.return_value=cursor
        with patch('curriculum_api.session_bunny.connections',connections):
            publish_outcome(self.part)
        self.assertEqual(self.part.status,'superseded')
        self.assertTrue(self.part.scope['tutor_part_exclusion']['published'])
        sql,params=cursor.execute.call_args_list[-2].args
        self.assertIn('AND (%s=false OR a.id=%s)',sql)
        self.assertEqual(params[-2:],[True,'INTRO'])
        payload=json.loads(params[0])
        self.assertEqual(payload['state'],'excluded');self.assertEqual(payload['videoId'],'')
        self.assertEqual(payload['teachingExclusion'],'before_verified_teaching')

    def test_failed_projection_never_marks_part_ready_or_finished(self):
        self.approve()
        self.part.scope['tutor_part_exclusion']={'binding':binding(self.part),'source_sha256':'a'*64,'published':False}
        self.part.status='processing'
        from ...session_bunny import publish_outcome
        connections={'default':MagicMock()}
        connections['default'].cursor.side_effect=RuntimeError('Temporary database failure')
        with patch('curriculum_api.session_bunny.connections',connections),self.assertRaises(RuntimeError):
            publish_outcome(self.part)
        self.assertEqual(self.part.status,'processing')
        self.assertFalse(self.part.scope['tutor_part_exclusion']['published'])

    def test_archive_accepts_only_a_published_valid_review_without_new_transfer(self):
        self.approve()
        self.part.status='superseded'
        self.part.scope['tutor_part_exclusion']={'published':True}
        from ...session_archive import archive_series
        rows=[[{'module_catalogue_id':'MODULE'}],[],[{'id':'OCC'}],
              [{'id':'INTRO','occurrence_id':'OCC','artifact_type':'recording'}]]
        with patch('curriculum_api.session_archive.read',side_effect=rows), \
                patch('curriculum_api.meetings.infrastructure.session_bunny_policy.recording_uses_bunny',return_value=True), \
                patch('curriculum_api.session_bunny.enqueue_recording',return_value=self.part), \
                patch('curriculum_api.video_imports.process',return_value=self.part), \
                patch('curriculum_api.session_archive.storage_client',side_effect=AssertionError('No raw fallback')):
            self.assertEqual(archive_series('SERIES',artifact_ids=['INTRO']),[])
        self.lesson.scope['occurrence_id']='OTHER';self.lesson.save(update_fields=['scope'])
        with patch('curriculum_api.session_archive.read',side_effect=rows), \
                patch('curriculum_api.meetings.infrastructure.session_bunny_policy.recording_uses_bunny',return_value=True), \
                patch('curriculum_api.session_bunny.enqueue_recording',return_value=self.part), \
                patch('curriculum_api.video_imports.process',return_value=self.part):
            self.assertTrue(archive_series('SERIES',artifact_ids=['INTRO']))
