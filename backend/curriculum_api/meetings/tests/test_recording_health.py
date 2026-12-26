"""Synthetic diagnostics only; S3 and publication projections are test doubles."""
from datetime import timedelta
import json
import gzip
from unittest.mock import patch
import uuid

from django.test import TestCase
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from ... import recording_health as health
from ...models import CurriculumVideoImport


class RecordingHealthTests(TestCase):
    def setUp(self):
        self.now=timezone.now()
        self.asset=CurriculumVideoImport.objects.create(target_kind='live_session',target_id='private-series',
            component_id='private-artifact',fingerprint=uuid.uuid4().hex,title='Private learner name',
            source_url='https://private.example/?token=PRIVATE',status='failed',error='PRIVATE provider body',
            scope={'recording_failure':{'type':'KeyError','stage':'publication','raw':'PRIVATE',
                'locations':['curriculum_api.session_bunny:publish_outcome:300','https://PRIVATE']},
                'recording_retry':{'failures':4,'next_at':(self.now+timedelta(minutes=5)).isoformat()},
                'transcript':'PRIVATE','owner_email':'PRIVATE@example.test'})

    def control(self):
        return CurriculumVideoImport.objects.create(pk=health.CONTROL_ID,target_kind=health.CONTROL_KIND,
            fingerprint=uuid.uuid4().hex,status='reserved',scope={'enabled':True})

    def row(self):
        return CurriculumVideoImport.objects.values('pk','target_kind','status','created_at','updated_at',
            'error','scope__recording_failure','scope__recording_retry').get(pk=self.asset.pk)

    def test_public_projection_cannot_export_names_urls_raw_errors_or_scope(self):
        result=health.public_row(self.row(),{},self.now)
        encoded=json.dumps(result)
        for private in ('PRIVATE','private-series','private-artifact',str(self.asset.pk),'Private learner name','@'):
            self.assertNotIn(private,encoded)
        self.assertEqual((result['reason'],result['stage'],result['failures']),('code_failure','publication',4))
        self.assertEqual(result['locations'],['curriculum_api.session_bunny:publish_outcome:300'])
        self.assertEqual(result['retry_in_seconds'],300)

    def test_ready_requires_publication_protected_playback_and_processed_receipt(self):
        row=self.row();row['status']='ready'
        for missing in ('publication','playback','processed'):
            projection={'publication':True,'playback':True,'processed':True,missing:False}
            self.assertFalse(health.public_row(row,projection,self.now)['published'])
        self.assertTrue(health.public_row(row,{'publication':True,'playback':True,'processed':True},self.now)['published'])

    def test_old_missing_source_text_is_visible_without_becoming_an_ai_code_repair(self):
        row=self.row()
        row.update(target_kind='coach_recording',status='ready',created_at=self.now-timedelta(days=2),
            scope__captions_state='pending',scope__captions_reason='waiting_matching_transcript',
            scope__captions_next_check=(self.now+timedelta(hours=6)).isoformat())
        projection={'publication':True,'playback':True,'processed':True,'component':True,'transcript':False,'captions':False}
        result=health.public_row(row,projection,self.now)
        self.assertEqual((result['reason'],result['stage'],result['failures']),('source_unavailable','publication',0))
        self.assertEqual(result['error_type'],'Unknown')
        self.assertEqual(result['retry_in_seconds'],21600)
        self.assertTrue(result['published'])
        self.assertFalse(result['transcript_ready']);self.assertFalse(result['captions_ready'])
        row['created_at']=self.now-timedelta(minutes=10)
        self.assertEqual(health.public_row(row,projection,self.now)['reason'],'none')

    def test_caption_failure_reports_the_actual_code_without_invalidating_the_ready_video(self):
        row = self.row()
        row.update(target_kind='coach_recording',status='ready',scope__captions_state='failed',
            scope__captions_failure={'type':'KeyError','stage':'publication','runtime':'ecs','dispatcher':True,
                'instance':health.hashlib.sha256(health.socket.gethostname().encode()).hexdigest()[:12],
                'locations':['coach_api.recordings_bunny:refresh_captions:300']},
            scope__captions_failures=3,scope__captions_next_check=(self.now+timedelta(minutes=5)).isoformat())
        result = health.public_row(row,{'publication':True,'playback':True,'processed':True,
            'component':True,'transcript':True,'captions':False},self.now)
        self.assertEqual((result['status'],result['reason'],result['error_type']),('ready','code_failure','KeyError'))
        self.assertEqual((result['stage'],result['failures'],result['retry_in_seconds']),('publication',3,300))
        self.assertTrue(result['published']);self.assertTrue(result['current_worker_failure'])
        self.assertFalse(result['captions_ready'])
        row.update(scope__captions_state='ready',scope__captions_text_state='failed')
        result=health.public_row(row,{'publication':True,'playback':True,'processed':True,
            'component':True,'transcript':False,'captions':True},self.now)
        self.assertEqual(result['reason'],'code_failure')
        self.assertTrue(result['published']);self.assertTrue(result['captions_ready'])
        self.assertFalse(result['transcript_ready'])

    def test_unavailable_matching_text_is_not_reported_as_a_code_failure(self):
        row = self.row()
        row.update(target_kind='coach_recording',status='ready',scope__captions_state='pending')
        result = health.public_row(row,{'publication':True,'playback':True,'processed':True},self.now)
        self.assertEqual(result['reason'],'none')
        self.assertTrue(result['published'])

    def test_missing_camera_is_visible_without_falsifying_successful_delivery(self):
        row=self.row();row['status']='ready'
        row['scope__tutor_video_receipt']={'decode_verified':True,'mode':'screen_only',
            'camera_visible_seconds':0,'evidence_reason':'no_eligible_sustained_speaker','name':'PRIVATE'}
        projection={'publication':True,'playback':True,'processed':True,'component':True,'transcript':True,'captions':True}
        self.assertEqual(health.public_row(row,projection,self.now)['reason'],'none')
        result=health.public_row(row,projection,self.now,visual_diagnostics=True)
        self.assertTrue(result['published'])
        self.assertEqual((result['reason'],result['review_reason'],result['stage']),
            ('privacy_review','lecturer_identity_unverified','processing'))
        self.assertNotIn('PRIVATE',json.dumps(result))

    def test_camera_absence_never_claims_that_a_source_camera_was_on(self):
        row=self.row();row['status']='ready'
        row['scope__tutor_video_receipt']={'decode_verified':True,'mode':'screen_only','camera_visible_seconds':0}
        self.assertEqual(health.public_row(row,{},self.now,visual_diagnostics=True)['review_reason'],
            'lecturer_camera_unconfirmed')
        row['scope__live_replacement_import_id']='replacement'
        delivered={key:True for key in ('publication','playback','processed','component','transcript','captions')}
        pending=health.public_row(row,delivered,self.now,visual_diagnostics=True)
        self.assertEqual(pending['reason'],'privacy_review')
        self.assertTrue(pending['published'])
        proven=health.public_row(row,{**delivered,'verified_replacement':True},self.now,visual_diagnostics=True)
        self.assertEqual((proven['status'],proven['review_reason']),('replaced','verified_render_replacement'))
        row.pop('scope__live_replacement_import_id')
        row['target_kind']='coach_recording'
        self.assertEqual(health.public_row(row,{},self.now,visual_diagnostics=True)['reason'],'none')

    def test_verified_camera_and_unmeasured_legacy_receipt_do_not_raise_false_absence(self):
        row=self.row();row['status']='ready'
        for receipt in ({},{'decode_verified':False,'mode':'screen_only','camera_visible_seconds':0},
                        {'decode_verified':True,'mode':'screen_and_tutor','camera_visible_seconds':50}):
            row['scope__tutor_video_receipt']=receipt
            self.assertEqual(health.public_row(row,{},self.now,visual_diagnostics=True)['reason'],'none')

    def test_processor_code_incident_requires_exact_deployed_source_hashes(self):
        projection={'job_state':'review_required','job_reason':'processor_code_requires_review',
            'processor_failure':{'type':'KeyError','stage':'processing','runtime':'ecs',
                'locations':['curriculum_api.tutor_video_pipeline:prepare_and_upload:400']},
            'processor_source_hashes':{'file':'a'*64},'worker_source_hashes':{'file':'b'*64}}
        self.assertEqual(health.public_row(self.row(),projection,self.now)['reason'],'privacy_review')
        projection['worker_source_hashes']=projection['processor_source_hashes']
        row=health.public_row(self.row(),projection,self.now)
        self.assertEqual((row['reason'],row['error_type'],row['stage']),('code_failure','KeyError','processing'))
        self.assertTrue(row['current_worker_failure'])

    def test_privacy_holds_and_provider_throttles_do_not_become_code_incidents(self):
        self.assertEqual(health.public_row(self.row(),{'job_state':'review_required',
            'job_reason':'shared_content_not_confirmed'},self.now)['reason'],'privacy_review')
        row=self.row();row['scope__recording_failure']={'type':'GraphRequestError','http_status':429}
        self.assertEqual(health.public_row(row,{},self.now)['reason'],'provider')
        row['error']='Bunny Stream is not configured. Contact an administrator.'
        self.assertEqual(health.public_row(row,{},self.now)['reason'],'configuration')

    def test_only_enabled_dispatcher_publishes_and_throttles_survive_restarts(self):
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'):
            self.assertFalse(health.publish_if_due())
        self.control()
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='false'):
            self.assertFalse(health.publish_if_due())
        before=CurriculumVideoImport.objects.values().get(pk=self.asset.pk)
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'), \
                patch.object(health,'snapshot',return_value={'schema':1,'rows':[]}), \
                patch('config.blob_storage.s3_enabled',return_value=True), \
                patch('config.blob_storage.s3_bucket',return_value='test-private'), \
                patch('config.blob_storage.s3_client') as client:
            self.assertTrue(health.publish_if_due())
            self.assertFalse(health.publish_if_due())
        request=client.return_value.put_object.call_args.kwargs
        self.assertEqual((request['Key'],request['ServerSideEncryption']),(health.KEY,'AES256'))
        self.assertEqual(client.return_value.put_object.call_count,1)
        self.assertEqual(CurriculumVideoImport.objects.values().get(pk=self.asset.pk),before)

    def test_signal_mode_keeps_heartbeat_fresh_and_coalesces_incident_bursts(self):
        from curriculum_api.session_deadlines import _incident
        control = self.control()
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true', LMS_GRAPH_RECONCILE='true'), \
                patch.object(health, 'snapshot', return_value={'schema': 1, 'rows': []}), \
                patch('config.blob_storage.s3_enabled', return_value=True), \
                patch('config.blob_storage.s3_bucket', return_value='synthetic'), \
                patch('config.blob_storage.s3_client') as client, patch('coach_api.graph_wakeup.notify') as wake:
            self.assertTrue(health.publish_if_due())
            control.refresh_from_db()
            self.assertAlmostEqual((control.lease_until-timezone.now()).total_seconds(), 720, delta=3)
            _incident('default')
            _incident('default')
            self.assertFalse(health.publish_if_due())
            control.refresh_from_db()
            self.assertAlmostEqual((control.lease_until-timezone.now()).total_seconds(), 60, delta=3)
            self.assertEqual(client.return_value.put_object.call_count, 1)
            wake.assert_called_once_with('session', using='default')

    def test_incident_during_s3_upload_requests_one_followup_and_keeps_the_lease(self):
        from curriculum_api.session_deadlines import _incident
        control = self.control()
        def uploading(**kwargs):
            control.refresh_from_db()
            lease = control.lease_until
            _incident('default')
            _incident('default')
            control.refresh_from_db()
            self.assertEqual(control.lease_until, lease)
            self.assertTrue(control.scope['incident_pending'])
        with patch.dict('os.environ', TUTOR_VIDEO_DISPATCH_ENABLED='true', LMS_GRAPH_RECONCILE='true'), patch.object(
                health, 'snapshot', return_value={'schema': 1, 'rows': []}), patch(
                'config.blob_storage.s3_enabled', return_value=True), patch(
                'config.blob_storage.s3_bucket', return_value='synthetic'), patch(
                'config.blob_storage.s3_client') as client:
            client.return_value.put_object.side_effect = uploading
            self.assertTrue(health.publish_if_due())
            control.refresh_from_db()
            self.assertNotIn('incident_pending', control.scope)
            self.assertAlmostEqual((control.lease_until-timezone.now()).total_seconds(), 60, delta=3)
            self.assertFalse(health.publish_if_due())
            client.return_value.put_object.assert_called_once()

    def test_reporting_failure_is_visible_and_cannot_fail_or_requeue_a_video(self):
        self.control()
        before=CurriculumVideoImport.objects.values().get(pk=self.asset.pk)
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'), \
                patch.object(health,'snapshot',side_effect=RuntimeError('PRIVATE')), \
                patch('config.blob_storage.s3_enabled',return_value=True), \
                patch('config.blob_storage.s3_bucket',return_value='test-private'), \
                self.assertLogs(health.logger,level='WARNING') as captured:
            self.assertFalse(health.publish_if_due())
        self.assertIn('RuntimeError',''.join(captured.output));self.assertNotIn('PRIVATE',''.join(captured.output))
        self.assertEqual(CurriculumVideoImport.objects.values().get(pk=self.asset.pk),before)

    def test_snapshot_truncation_is_explicit_and_test_jobs_are_excluded(self):
        CurriculumVideoImport.objects.create(target_kind='tutor_smoke',target_id='',fingerprint=uuid.uuid4().hex,
            status='failed',scope={'private':'PRIVATE'})
        CurriculumVideoImport.objects.create(target_kind='coach_recording',target_id='',fingerprint=uuid.uuid4().hex,
            status='queued',scope={})
        with patch.object(health,'MAX_ROWS',1),patch.object(health,'_live_projections',return_value={}), \
                patch.object(health,'_discovery_health',return_value={'failed':0,'stale':0}), \
                patch.object(health,'_coach_projections',return_value={}):
            result=health.snapshot(self.now)
        self.assertTrue(result['truncated'])
        self.assertEqual(len(result['rows']),1)
        self.assertTrue(result['source_hashes'])
        self.assertNotIn('PRIVATE',json.dumps(result))

    def test_old_completed_openings_do_not_fill_the_current_health_report(self):
        self.asset.status='superseded'
        self.asset.scope={'tutor_part_exclusion':{'published':True}}
        self.asset.save(update_fields=['status','scope'])
        CurriculumVideoImport.objects.filter(pk=self.asset.pk).update(updated_at=self.now-timedelta(days=2))
        with patch.object(health,'_live_projections',return_value={}), \
                patch.object(health,'_coach_projections',return_value={}), \
                patch.object(health,'_discovery_health',return_value={'failed':0,'stale':0}):
            result=health.snapshot(self.now,visual_diagnostics=True)
        self.assertEqual(result['rows'],[])
        self.assertFalse(result['truncated'])

    def test_disabling_during_an_inflight_put_cannot_be_overwritten_by_success_metadata(self):
        self.control()
        def disable(**kwargs):
            CurriculumVideoImport.objects.filter(pk=health.CONTROL_ID).update(scope={'enabled':False})
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'), \
                patch.object(health,'snapshot',return_value={'schema':1,'rows':[]}), \
                patch('config.blob_storage.s3_enabled',return_value=True), \
                patch('config.blob_storage.s3_bucket',return_value='test-private'), \
                patch('config.blob_storage.s3_client') as client:
            client.return_value.put_object.side_effect=disable
            self.assertTrue(health.publish_if_due())
        self.assertIs(CurriculumVideoImport.objects.get(pk=health.CONTROL_ID).scope['enabled'],False)

    def test_large_report_is_explicitly_truncated_instead_of_disabling_all_monitoring(self):
        self.control()
        payload={'schema':1,'at':self.now.isoformat(),'truncated':False,
            'rows':[{'id':'a'*24},{'id':'b'*24},{'id':'c'*24}]}
        with patch.dict('os.environ',TUTOR_VIDEO_DISPATCH_ENABLED='true'),patch.object(health,'MAX_JSON_BYTES',150), \
                patch.object(health,'snapshot',return_value=payload), \
                patch('config.blob_storage.s3_enabled',return_value=True), \
                patch('config.blob_storage.s3_bucket',return_value='test-private'), \
                patch('config.blob_storage.s3_client') as client:
            self.assertTrue(health.publish_if_due())
        body=client.return_value.put_object.call_args.kwargs['Body']
        decoded=gzip.decompress(body)
        self.assertLessEqual(len(decoded),150)
        self.assertTrue(json.loads(decoded)['truncated'])


class RecordingHealthSQLTests(TestCase):
    def test_live_publication_retains_legacy_azure_without_accepting_modern_or_foreign_archives(self):
        if connection.vendor!='postgresql':
            self.skipTest('Requires the verified disposable PostgreSQL runner.')
        self.assertTrue(connection.settings_dict['NAME'].startswith('test_lms_gate_'))
        from contextlib import contextmanager
        from types import SimpleNamespace
        tables={
            'curriculum_video_import':('h_live_import','id uuid,target_kind text,target_id text,component_id text,scope jsonb,video_id text,library_id text,collection_id text'),
            'curriculum.live_session_artifacts':('h_live_artifact','id text,occurrence_id text,artifact_type text,metadata jsonb'),
            'curriculum.live_session_occurrences':('h_live_occurrence','id text,live_session_id text,status text,session_number int'),
            'curriculum.live_sessions':('h_live_series','id text,module_catalogue_id text,status text'),
            'curriculum.modules':('h_live_module','module_catalogue_id text,programme_id text,deleted_at timestamptz,is_programme_deleted bool'),
            'curriculum.programmes':('h_live_programme','programme_id text,status text'),
            'curriculum.session_result_archive':('h_live_archive','artifact_id text,status text,container text,blob_name text,transcript_text text'),
            'curriculum.components':('h_live_component','id text,week_id text,module_catalogue_id text,deleted_at timestamptz,is_programme_deleted bool,library_state text,settings_json jsonb'),
            'curriculum.weeks':('h_live_week','id text,module_catalogue_id text,deleted_at timestamptz,is_programme_deleted bool,library_state text')}
        # Execute the production query unchanged except for isolated TEMP table
        # names; every positive and negative branch runs on real PostgreSQL.
        with connection.cursor() as cursor:
            for name,definition in tables.values():
                cursor.execute('CREATE TEMP TABLE '+name+' ('+definition+') ON COMMIT DROP')
            cursor.execute("INSERT INTO h_live_occurrence VALUES ('O','S','ready',1)")
            cursor.execute("INSERT INTO h_live_series VALUES ('S','M','ready')")
            cursor.execute("INSERT INTO h_live_module VALUES ('M','P',NULL,FALSE)")
            cursor.execute("INSERT INTO h_live_programme VALUES ('P','active')")
            cases=[({},'100','ready','session-recordings','original.mp4',True),
                   ({'tutor_video_version':1},'100','ready','session-recordings','original.mp4',False),
                   ({},'999','ready','session-recordings','original.mp4',False),
                   ({},'100','failed','session-recordings','original.mp4',False),
                   ({},'100','ready','different-container','original.mp4',False),
                   ({},'100','ready','session-recordings','',False),
                   ({},'100','ready','session-recordings','original.mp4',False),
                   ({'tutor_video_version':1},'100','ready','bunny-stream',None,True),
                   ({'tutor_video_version':1},'100','ready','bunny-stream','wrong/pointer',False)]
            rows=[];expected={}
            for index,(scope,library,state,container,blob,valid) in enumerate(cases):
                identifier=str(uuid.uuid4());artifact='R'+str(index);video='video-'+str(index)
                projection={'state':'ready','importId':identifier,'videoId':video,'libraryId':library,'collectionId':'collection'}
                if index==6:projection['videoId']='foreign-video'
                cursor.execute('INSERT INTO h_live_import VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s,%s)',
                    [identifier,'live_session','S',artifact,json.dumps(scope),video,library,'collection'])
                cursor.execute('INSERT INTO h_live_artifact VALUES (%s,%s,%s,%s::jsonb)',
                    [artifact,'O','recording',json.dumps({'lmsBunnyRecording':projection})])
                cursor.execute('INSERT INTO h_live_archive VALUES (%s,%s,%s,%s,NULL)',
                    [artifact,state,container,blob if blob is not None else library+'/'+video])
                rows.append({'pk':identifier,'target_kind':'live_session'});expected[identifier]=valid
        @contextmanager
        def translated_cursor():
            with connection.cursor() as actual:
                def execute(sql,params):
                    for name,(temporary,_) in tables.items():sql=sql.replace(name,temporary)
                    actual.execute(sql,params)
                yield SimpleNamespace(execute=execute,fetchall=actual.fetchall)
        with patch.object(health,'connections',{'default':SimpleNamespace(cursor=translated_cursor)}), \
                patch('curriculum_api.bunny_stream.live_library_id',return_value='999'), \
                patch.dict('os.environ',AZURE_SESSION_RECORDINGS_CONTAINER='session-recordings'):
            result=health._live_projections(rows)
            for marker,ready in (({'version':1,'targetOccurrenceId':'OTHER'},False),
                                 ({'version':1,'targetOccurrenceId':'O'},True),
                                 ({'version':'untrusted','targetOccurrenceId':'OTHER'},True),
                                 (None,True)):
                metadata={'lmsTranscriptTimeline':{'version':1,'cues':[]}}
                if marker is not None:metadata['lmsRetainedDuplicate']=marker
                with connection.cursor() as cursor:
                    cursor.execute("DELETE FROM h_live_artifact WHERE id='T'")
                    cursor.execute("DELETE FROM h_live_archive WHERE artifact_id='T'")
                    cursor.execute("INSERT INTO h_live_artifact VALUES ('T','O','transcript',%s::jsonb)",[json.dumps(metadata)])
                    cursor.execute("INSERT INTO h_live_archive VALUES ('T','ready','private','transcript.vtt','Synthetic saved text')")
                projections=health._live_projections(rows)
                self.assertTrue(all(value['transcript'] is ready for value in projections.values()))
        self.assertEqual({key:value['publication'] for key,value in result.items()},expected)

    def visual_chain(self):
        from ...tutor_video_policy import VERSION, binding
        from ...tutor_video_speaker import VISUAL_REVISION
        scope={'module_id':'M','series_id':'S','occurrence_id':'O','programme_id':'P',
               'cohort_id':'C','group_id':'G','graph_artifact_id':'GRA','tutor_video_version':VERSION}
        source='https://graph.microsoft.com/v1.0/users/u/onlineMeetings/m/recordings/r/content'
        def asset(extra):
            row=CurriculumVideoImport.objects.create(target_kind='live_session',target_id='S',component_id='A',
                source_url=source,source_at_start=source,library_id='123',collection_id='collection',
                video_id=str(uuid.uuid4()),status='ready',fingerprint=uuid.uuid4().hex,scope={**scope,**extra})
            row.scope['tutor_video_receipt']={'version':VERSION,'binding':binding(row),'decode_verified':True,
                'video_id':row.video_id,'library_id':row.library_id,'collection_id':row.collection_id,
                'source_sha256':'a'*64,'output_sha256':'b'*64,'mode':'screen_and_tutor','camera_visible_seconds':30}
            row.scope['tutor_video_receipt']['visual_revision']=extra.get('tutor_render_revision','shared-and-verified-speaker-3')
            row.save(update_fields=['scope']);return row
        parent=asset({})
        head=asset({'previous_live_import_id':str(parent.pk),'tutor_render_revision':VISUAL_REVISION})
        parent.scope['live_replacement_import_id']=str(head.pk);parent.save(update_fields=['scope'])
        row={'pk':parent.pk,'target_kind':'live_session','status':'ready',
             'scope__live_replacement_import_id':str(head.pk)}
        proof={key:True for key in ('publication','playback','processed','component','transcript','captions','eligible')}
        return parent,head,row,proof

    def test_old_render_is_terminal_only_after_its_verified_current_player_is_delivered(self):
        parent,head,row,proof=self.visual_chain();projections={str(parent.pk):{}}
        with patch.object(health,'_live_projections',return_value={str(head.pk):proof}) as read:
            health._verified_replacements([row],projections)
        self.assertTrue(projections[str(parent.pk)]['verified_replacement'])
        read.assert_called_once()
        public=health.public_row({**row,'created_at':timezone.now(),'updated_at':timezone.now()},
                                projections[str(parent.pk)],timezone.now(),visual_diagnostics=True)
        self.assertEqual((public['status'],public['review_reason']),('replaced','verified_render_replacement'))
        self.assertFalse(public['published'])  # The retained file is not the published player.
        self.assertEqual(health.public_row({**row,'created_at':timezone.now(),'updated_at':timezone.now()},
            projections[str(parent.pk)],timezone.now())['status'],'ready')

    def test_pending_misplaced_or_zero_camera_successor_cannot_acknowledge_an_old_render(self):
        parent,head,row,proof=self.visual_chain()
        for missing in ('publication','playback','processed','component','transcript','captions','eligible'):
            with self.subTest(missing=missing),patch.object(health,'_live_projections',return_value={str(head.pk):{**proof,missing:False}}):
                projections={};health._verified_replacements([row],projections)
                self.assertFalse(projections.get(str(parent.pk),{}).get('verified_replacement'))
        head.scope['tutor_video_receipt']['camera_visible_seconds']=0;head.save(update_fields=['scope'])
        with patch.object(health,'_live_projections') as read:
            projections={};health._verified_replacements([row],projections)
        read.assert_not_called();self.assertEqual(projections,{})
        head.scope['tutor_video_receipt']=['damaged'];head.save(update_fields=['scope'])
        with patch.object(health,'_live_projections') as read:
            projections={};health._verified_replacements([row],projections)
        read.assert_not_called();self.assertEqual(projections,{})
        head.status='processing';head.save(update_fields=['status'])
        with patch.object(health,'_live_projections') as read:
            health._verified_replacements([row],{})
        read.assert_not_called()

    def test_foreign_source_or_cycle_stays_visible_without_a_terminal_acknowledgement(self):
        parent,head,row,proof=self.visual_chain()
        for key,value in (('target_id','OTHER'),('source_url','https://graph.microsoft.com/other')):
            with self.subTest(field=key):
                previous=getattr(head,key);setattr(head,key,value);head.save(update_fields=[key])
                with patch.object(health,'_live_projections') as read:
                    projections={};health._verified_replacements([row],projections)
                self.assertEqual(projections,{});read.assert_not_called()
                setattr(head,key,previous);head.save(update_fields=[key])
        head.scope['live_replacement_import_id']=str(parent.pk);head.save(update_fields=['scope'])
        with patch.object(health,'_live_projections') as read:
            projections={};health._verified_replacements([row],projections)
        self.assertEqual(projections,{});read.assert_not_called()

    def test_successor_requires_a_supported_produced_revision_and_exact_forward_acknowledgement(self):
        parent,head,row,proof=self.visual_chain()
        for revision in (None,'unknown','shared-and-verified-speaker-3'):
            head.scope['tutor_video_receipt']['visual_revision']=revision;head.save(update_fields=['scope'])
            with self.subTest(revision=revision),patch.object(health,'_live_projections') as read:
                projections={};health._verified_replacements([row],projections)
                self.assertEqual(projections,{});read.assert_not_called()
        head.scope['tutor_render_revision']='shared-and-verified-speaker-3'
        head.scope['tutor_video_receipt']['visual_revision']='shared-and-verified-speaker-4'
        for acknowledgement in (None,'shared-and-verified-speaker-4','shared-and-verified-speaker-3'):
            head.scope['tutor_video_receipt']['requested_visual_revision']=acknowledgement
            head.save(update_fields=['scope'])
            with self.subTest(acknowledgement=acknowledgement),patch.object(health,'_live_projections',return_value={str(head.pk):proof}):
                projections={};health._verified_replacements([row],projections)
                self.assertEqual(projections.get(str(parent.pk),{}).get('verified_replacement',False),
                                 acknowledgement=='shared-and-verified-speaker-3')

    def test_replacement_parent_survives_the_recent_window_and_current_heads_keep_priority(self):
        parent,head,row,proof=self.visual_chain()
        parent.scope['tutor_video_receipt'].update(mode='screen_only',camera_visible_seconds=0)
        parent.save(update_fields=['scope'])
        now=timezone.now()
        CurriculumVideoImport.objects.filter(pk__in=[parent.pk,head.pk]).update(updated_at=now-timedelta(days=2))
        def projections(rows):
            return {str(item['pk']):proof if item['pk']==head.pk else {} for item in rows}
        with patch.object(health,'_live_projections',side_effect=projections), \
                patch.object(health,'_coach_projections',return_value={}), \
                patch.object(health,'_discovery_health',return_value={'failed':0,'stale':0}):
            result=health.snapshot(now,visual_diagnostics=True)
        self.assertEqual([(item['id'],item['status']) for item in result['rows']],[(health.opaque(parent.pk),'replaced')])
        # A broken old reference remains an explicit camera review.
        parent.scope['live_replacement_import_id']='not-a-valid-id';parent.save(update_fields=['scope'])
        CurriculumVideoImport.objects.filter(pk=parent.pk).update(updated_at=now-timedelta(days=2))
        with patch.object(health,'_live_projections',side_effect=projections), \
                patch.object(health,'_coach_projections',return_value={}), \
                patch.object(health,'_discovery_health',return_value={'failed':0,'stale':0}):
            result=health.snapshot(now,visual_diagnostics=True)
        self.assertEqual(result['rows'][0]['reason'],'privacy_review')
        # Historical parents cannot take a scarce row slot from current heads.
        CurriculumVideoImport.objects.filter(pk=head.pk).update(updated_at=now)
        with patch.object(health,'MAX_ROWS',1),patch.object(health,'_live_projections',side_effect=projections), \
                patch.object(health,'_coach_projections',return_value={}), \
                patch.object(health,'_discovery_health',return_value={'failed':0,'stale':0}):
            result=health.snapshot(now,visual_diagnostics=True)
        self.assertEqual(result['rows'][0]['id'],health.opaque(head.pk))
        self.assertTrue(result['truncated'])

    def test_every_selected_parent_can_receive_a_verified_acknowledgement(self):
        chains=[self.visual_chain() for _ in range(33)]
        ready={str(head.pk):proof for _,head,_,proof in chains}
        with patch.object(health,'_live_projections',return_value=ready):
            result={};health._verified_replacements([row for _,_,row,_ in chains],result)
        self.assertEqual(set(result),{str(parent.pk) for parent,_,_,_ in chains})
        self.assertTrue(all(value['verified_replacement'] for value in result.values()))

    def test_coach_projection_is_one_bounded_query_and_requires_the_exact_destination(self):
        if connection.vendor!='postgresql':
            self.skipTest('PostgreSQL JSONB projection is checked by the isolated PostgreSQL gate.')
        from coach_api.models import CoachingRecordingJob
        table='video_health_coach_projection_test'
        identifier=str(uuid.uuid4())
        rows=[{'pk':identifier,'target_kind':'coach_recording','video_id':'video-one',
            'library_id':'test-library','collection_id':'test-collection','scope__evidence_job':'test-job',
            'scope__graph_artifact_id':'test-artifact','scope__playback_verified_video_id':'video-one',
            'scope__captions_state':'ready'}]
        artifact={'graph_artifact_id':'test-artifact','lmsBunnyRecording':{'state':'ready',
            'importId':identifier,'videoId':'video-one','libraryId':'test-library','collectionId':'test-collection'}}
        with connection.cursor() as cursor:
            cursor.execute('CREATE TEMP TABLE '+table+' (key text PRIMARY KEY,result jsonb) ON COMMIT DROP')
            cursor.execute('INSERT INTO '+table+' VALUES (%s,%s::jsonb)',
                ['test-job',json.dumps({'artifacts':[artifact]})])
        with patch.object(CoachingRecordingJob._meta,'db_table',table), \
                patch.object(health.router,'db_for_read',return_value='default'):
            with CaptureQueriesContext(connection) as queries:
                result=health._coach_projections(rows)
            self.assertEqual(len(queries),1)
            self.assertTrue(all(result[identifier].values()))
            rows[0]['_caption_text_saved']=False
            pending_text=health._coach_projections(rows)[identifier]
            self.assertFalse(pending_text['transcript'])
            self.assertTrue(pending_text['captions']);self.assertTrue(pending_text['publication'])
            rows[0]['_caption_text_saved']=True
            self.assertTrue(health._coach_projections(rows)[identifier]['transcript'])
            rows[0]['collection_id']='different-collection'
            self.assertFalse(health._coach_projections(rows)[identifier]['publication'])
            with connection.cursor() as cursor:
                cursor.execute('UPDATE '+table+' SET result=%s::jsonb',[json.dumps({'artifacts':'not-an-array'})])
            self.assertFalse(health._coach_projections(rows)[identifier]['publication'])
