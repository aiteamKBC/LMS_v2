"""Occurrence links: isolated SQLite projection + mocked endpoint services."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import uuid
from django.conf import settings
from django.db import connections,DatabaseError
from django.test import SimpleTestCase,RequestFactory
from django.test.utils import CaptureQueriesContext
from login import permissions
from . import recordings_links as links,recordings_index as index,recordings_link_api as api
from .models import CoachingCalendarIndex,CoachingCalendarMeeting
from .models import CoachingRecordingJob
from curriculum_api.models import CurriculumVideoImport
from .recordings_calendar_media import calendar_key,event_context,read_reference
from .recordings_jobs import job_key
from .recordings_retained import retained_events

OWNER='coach@example.invalid'
START=datetime(2026,10,1,tzinfo=timezone.utc);END=datetime(2026,11,1,tzinfo=timezone.utc)
DAY=datetime(2026,10,20,tzinfo=timezone.utc);STAMP=datetime(2026,10,24,tzinfo=timezone.utc)
EVENT={'id':'event-one','subject':'Synthetic monthly coaching',
 'start':{'dateTime':'2026-10-20T09:00:00Z'},'end':{'dateTime':'2026-10-20T10:00:00Z'},
 'attendees':[{'emailAddress':{'address':'learner@example.invalid'}}]}


class LinkedIndexTests(TestCase):
    @classmethod
    def setUpClass(cls):
        assert settings.COACH_TEST_MODE and all(v['ENGINE']=='django.db.backends.sqlite3' for v in connections.databases.values())
        cls.alias='coaching_links_memory'
        config=deepcopy(connections['default'].settings_dict);config['NAME']=':memory:'
        connections.databases[cls.alias]=config
        with connections[cls.alias].schema_editor() as schema:
            schema.create_model(CoachingCalendarIndex);schema.create_model(CoachingCalendarMeeting)
    @classmethod
    def tearDownClass(cls):
        connections[cls.alias].close();del connections[cls.alias];del connections.databases[cls.alias]
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('socket.socket',side_effect=AssertionError('Network forbidden')).start()
        patch.object(index.router,'db_for_read',return_value=self.alias).start()
        patch.object(index.router,'db_for_write',return_value=self.alias).start()
        CoachingCalendarIndex.objects.all().delete()
    def publish(self,key='month',events=None,stamp=STAMP,start=START,end=END,owner=OWNER):
        index.publish_calendar_index(key,{'owner':owner,'start':start.isoformat(),'end':end.isoformat()},[EVENT] if events is None else events,stamp)
    def test_id_is_stable_across_windows_titles_duration_and_timezone_representation(self):
        identity=links.meeting_id(OWNER,EVENT)
        changed={**EVENT,'subject':'New title','start':{'dateTime':'2026-10-20T10:00:00','timeZone':'GMT Standard Time'},'end':{'dateTime':'2026-10-20T12:00:00Z'}}
        self.assertEqual(identity,links.meeting_id(OWNER.upper(),changed))
        self.publish();self.publish(key='week',start=DAY,end=DAY+timedelta(days=7))
        self.assertEqual(links.linked_meeting(identity,[OWNER],DAY,DAY+timedelta(days=1))['event']['id'],'event-one')
        self.assertNotEqual(identity,links.meeting_id('other@example.invalid',EVENT))
        self.assertNotEqual(identity,links.meeting_id(OWNER,{**EVENT,'start':{'dateTime':'2026-10-20T11:00:00Z'},'end':{'dateTime':'2026-10-20T12:00:00Z'}}))
    def test_resolves_one_day_in_one_sql_query_without_source_jobs(self):
        self.publish()
        with CaptureQueriesContext(connections[self.alias]) as queries:
            row=links.linked_meeting(links.meeting_id(OWNER,EVENT),[OWNER],DAY,DAY+timedelta(days=1))
        self.assertIsNotNone(row);self.assertEqual(len(queries),1)
        self.assertNotIn('recording_job',queries[0]['sql'])
        self.assertIsNone(links.linked_meeting(links.meeting_id(OWNER,EVENT),['other@example.invalid'],DAY,DAY+timedelta(days=1)))
    def test_newer_empty_snapshot_cannot_resurrect_a_removed_meeting(self):
        self.publish();self.publish(key='newer',events=[],stamp=STAMP+timedelta(minutes=1))
        self.assertIsNone(links.linked_meeting(links.meeting_id(OWNER,EVENT),[OWNER],DAY,DAY+timedelta(days=1)))
    def test_newer_duration_and_metadata_are_returned_without_changing_id(self):
        self.publish()
        changed={**EVENT,'subject':'Updated meeting','end':{'dateTime':'2026-10-20T10:30:00Z'}}
        self.publish(key='newer',events=[changed],stamp=STAMP+timedelta(minutes=1))
        row=links.linked_meeting(links.meeting_id(OWNER,EVENT),[OWNER],DAY,DAY+timedelta(days=1))
        self.assertEqual(row['event']['subject'],'Updated meeting')


class LinkedEndpointTests(SimpleTestCase):
    def setUp(self):
        self.factory=RequestFactory();self.staff=SimpleNamespace(id=1,email=OWNER,username='Synthetic Coach',access='curriculum',access_extra='')
        def auth(request):request.login_account=SimpleNamespace(subject_id=1,subject_type='staff',role='staff');return request.login_account
        self.enterContext(patch.object(permissions,'authenticate_request',side_effect=auth))
        self.enterContext(patch.object(permissions,'_accesses_of',return_value=frozenset({'curriculum'})))
        self.enterContext(patch.object(api,'_staff',return_value=self.staff))
        self.enterContext(patch.object(api,'_coaches',return_value=[{'email':OWNER,'name':'Synthetic Coach'}]))
        self.enterContext(patch.object(api,'_learners',return_value=[{'id':1,'email':'learner@example.invalid','full_name':'Synthetic Learner','coach_email':OWNER,'learner_type':'apprenticeship'}]))
        self.enterContext(patch.object(api,'_bookings',return_value=[]))
        self.extra=self.enterContext(patch.object(api,'additional_attendees',return_value=[]))
        self.enterContext(patch.object(api,'lecture_occurrences',return_value=[]))
        self.enterContext(patch.object(api,'source_details',return_value=None))
        self.lookup=self.enterContext(patch.object(api,'linked_meeting',return_value={'event':EVENT,'snapshot__owner_email':OWNER,'snapshot__source_success_at':STAMP}))
        self.enterContext(patch('socket.socket',side_effect=AssertionError('Network forbidden')))
    def get(self,query='date=2026-10-20&timeZone=UTC',identity=None):
        return api.coaching_linked_meeting(self.factory.get('/linked?'+query),identity or links.meeting_id(OWNER,EVENT))
    def test_curriculum_gets_current_signed_reference_and_exact_occurrence(self):
        import json
        from .recordings_calendar_media import read_reference
        response=self.get();self.assertEqual(response.status_code,200)
        value=json.loads(response.content)
        self.assertEqual(value['meeting']['meetingId'],links.meeting_id(OWNER,EVENT))
        self.assertTrue(value['meeting']['readyToAction'])
        self.assertEqual(value['meeting']['media']['readyCount'],0)
        self.assertEqual(read_reference(value['meeting']['recordingsReference'])['event'],'event-one')
        self.assertEqual(value['learners'],[{'id':'1','name':'Synthetic Learner'}])
        self.assertEqual(self.lookup.call_args.args[1],[OWNER])
    def test_revoked_role_is_denied_and_coach_cannot_read_foreign_owner(self):
        self.staff.access='tutor';self.assertEqual(self.get().status_code,403);self.lookup.assert_not_called()
        self.staff.access='coach';self.lookup.return_value={'event':EVENT,'snapshot__owner_email':'other@example.invalid','snapshot__source_success_at':STAMP}
        self.assertEqual(self.get().status_code,404)
        self.extra.assert_not_called()
    def test_curriculum_keeps_cross_coach_invited_learners_but_coach_scope_stays_own(self):
        import json
        self.extra.return_value=[{'id':2,'email':'learner@example.invalid','full_name':'Invited Learner','coach_email':'other@example.invalid','learner_type':'apprenticeship'}]
        data=json.loads(self.get().content)
        self.assertIn('2',data['meeting']['learnerIds'])
        self.extra.reset_mock();self.staff.access='coach'
        data=json.loads(self.get().content)
        self.assertNotIn('2',data['meeting']['learnerIds']);self.extra.assert_not_called()
    def test_invalid_id_missing_and_dst_boundaries_are_explicit(self):
        self.assertEqual(self.get(identity='bad-id').status_code,400);self.lookup.assert_not_called()
        self.lookup.return_value=None
        self.assertEqual(self.get('date=2026-10-25&timeZone=Europe/London').status_code,404)
        args=self.lookup.call_args.args;self.assertEqual((args[3]-args[2]).total_seconds(),25*3600)


class RetainedMeetingLinkTests(TestCase):
    """A moved calendar event must keep its verified original recording playable."""

    @classmethod
    def setUpClass(cls):
        assert settings.COACH_TEST_MODE
        assert all(value['ENGINE']=='django.db.backends.sqlite3' for value in connections.databases.values())
        cls.alias='retained_meeting_links_memory'
        config=deepcopy(connections['default'].settings_dict);config['NAME']=':memory:'
        connections.databases[cls.alias]=config
        with connections[cls.alias].schema_editor() as schema:
            for model in (CoachingCalendarIndex,CoachingCalendarMeeting,CoachingRecordingJob,CurriculumVideoImport):
                schema.create_model(model)

    @classmethod
    def tearDownClass(cls):
        connections[cls.alias].close();del connections[cls.alias];del connections.databases[cls.alias]

    def setUp(self):
        self.enterContext(patch('socket.socket',side_effect=AssertionError('Network forbidden')))
        self.enterContext(patch.object(index.router,'db_for_read',return_value=self.alias))
        self.enterContext(patch.object(index.router,'db_for_write',return_value=self.alias))
        for model in (CoachingCalendarIndex,CoachingRecordingJob):
            model.objects.all().delete()
        # This private in-memory fixture does not provision video-source tables.
        CurriculumVideoImport.objects.all()._raw_delete(self.alias)
        self.event={**deepcopy(EVENT),'start':{'dateTime':'2026-11-30T15:00:00Z'},
                    'end':{'dateTime':'2026-11-30T16:00:00Z'}}
        self.context=event_context(OWNER,self.event)
        self.day=datetime(2026,11,30,tzinfo=timezone.utc)
        self.stamp=datetime(2026,12,5,tzinfo=timezone.utc)
        index.publish_calendar_index('original-month',{'owner':OWNER,'start':'2026-11-01T00:00:00Z',
            'end':'2026-12-01T00:00:00Z'},[],self.stamp)
        self.moved={**self.event,'start':{'dateTime':'2026-12-09T10:00:00Z'},
                    'end':{'dateTime':'2026-12-09T11:00:00Z'}}
        index.publish_calendar_index('current-month',{'owner':OWNER,'start':'2026-12-01T00:00:00Z',
            'end':'2027-01-01T00:00:00Z'},[self.moved],self.stamp)
        self.assets=[];artifacts=[]
        for number in (1,2):
            asset=CurriculumVideoImport.objects.create(id=uuid.uuid5(uuid.NAMESPACE_URL,f'synthetic-retained-{number}'),
                target_kind='coach_recording',target_id=calendar_key(self.context),component_id='',
                fingerprint=f'synthetic-retained-{number}',title='Synthetic recording',library_id='999001',
                video_id=str(uuid.uuid5(uuid.NAMESPACE_URL,f'synthetic-video-{number}')),status='ready')
            asset.scope={'owner_email':OWNER,'context':self.context,'evidence_job':job_key('evidence',self.context),
                'graph_artifact_id':f'recording-{number}','playback_verified_video_id':asset.video_id}
            if number==1:
                asset.scope['original_occurrence_retained']=True
            asset.save(update_fields=['scope']);self.assets.append(asset)
            artifacts.append({'graph_artifact_id':f'recording-{number}','sourceAvailable':True,
                'lmsBunnyRecording':{'state':'ready','importId':str(asset.pk),
                    'videoId':asset.video_id,'libraryId':asset.library_id}})
        self.job=CoachingRecordingJob.objects.create(key=job_key('evidence',self.context),kind='evidence',
            owner_email=OWNER,context=self.context,result={'event':deepcopy(self.event),'artifacts':artifacts},
            state='idle',last_success_at=self.stamp)
        self.staff=SimpleNamespace(id=1,email=OWNER,username='Synthetic Coach',access='curriculum',access_extra='')
        def auth(request):
            request.login_account=SimpleNamespace(subject_id=1,subject_type='staff',role='staff')
            return request.login_account
        self.enterContext(patch.object(permissions,'authenticate_request',side_effect=auth))
        self.enterContext(patch.object(permissions,'_accesses_of',side_effect=lambda account:api.accesses_for_staff(self.staff)))
        self.enterContext(patch.object(api,'_staff',return_value=self.staff))
        self.enterContext(patch.object(api,'_coaches',return_value=[{'email':OWNER,'name':'Synthetic Coach'}]))
        self.learners=[{'id':1,'email':'learner@example.invalid','full_name':'Synthetic Learner',
            'coach_email':OWNER,'learner_type':'apprenticeship'}]
        self.enterContext(patch.object(api,'_learners',return_value=self.learners))
        self.enterContext(patch.object(api,'_bookings',return_value=[]))
        self.enterContext(patch.object(api,'additional_attendees',return_value=[]))
        self.enterContext(patch.object(api,'lecture_occurrences',return_value=[]))

    def get(self,day='2026-11-30',identity=None):
        request=RequestFactory().get('/linked',{'date':day,'timeZone':'Africa/Cairo'})
        return api.coaching_linked_meeting(request,identity or links.meeting_id(OWNER,self.event))

    def test_moved_meeting_renews_original_occurrence_and_both_recording_parts_for_allowed_roles(self):
        self.assertIsNone(links.linked_meeting(links.meeting_id(OWNER,self.event),[OWNER],self.day,self.day+timedelta(days=1)))
        self.assertEqual(len(retained_events(OWNER,self.day,self.day+timedelta(days=1),[])),1)
        for role in ('coach','curriculum','super-admin'):
            for learner_type in ('apprenticeship','commercial'):
                with self.subTest(role=role,learner_type=learner_type):
                    self.staff.access=role;self.learners[0]['learner_type']=learner_type
                    with CaptureQueriesContext(connections[self.alias]) as queries:
                        response=self.get()
                    self.assertEqual(response.status_code,200)
                    self.assertTrue(all(query['sql'].lstrip().startswith('SELECT') for query in queries))
                    data=json.loads(response.content)
                    self.assertEqual(read_reference(data['meeting']['recordingsReference']),self.context)
                    self.assertEqual(data['meeting']['startsAt'],self.context['start'])
                    self.assertEqual(data['meeting']['endsAt'],self.context['end'])
                    self.assertEqual(data['meeting']['media']['readyCount'],2)
                    self.assertEqual({row['id'] for row in data['meeting']['media']['recordings']},{'recording-1','recording-2'})
                    self.assertEqual(data['syncedAt'],self.stamp.isoformat())
        current=links.linked_meeting(links.meeting_id(OWNER,self.moved),[OWNER],
            datetime(2026,12,9,tzinfo=timezone.utc),datetime(2026,12,10,tzinfo=timezone.utc))
        self.assertEqual(event_context(OWNER,current['event']),event_context(OWNER,self.moved))

    def test_current_calendar_keeps_precedence_without_reading_historical_assets(self):
        with patch.object(api,'retained_meeting') as lookup:
            response=self.get(day='2026-12-09',identity=links.meeting_id(OWNER,self.moved))
        self.assertEqual(response.status_code,200);lookup.assert_not_called()
        self.assertEqual(read_reference(json.loads(response.content)['meeting']['recordingsReference']),
                         event_context(OWNER,self.moved))

    def test_historical_storage_failure_is_visible_and_does_not_claim_missing_access(self):
        with patch.object(api,'retained_meeting',side_effect=DatabaseError('Synthetic unavailable store')):
            response=self.get()
        self.assertEqual(response.status_code,503)
        self.assertEqual(json.loads(response.content)['code'],'meeting_link_unavailable')

    def test_other_owner_revoked_access_wrong_day_and_wrong_id_remain_denied(self):
        self.staff.access='coach';self.staff.email='other@example.invalid'
        self.assertEqual(self.get().status_code,404)
        self.staff.email=OWNER;self.staff.access='tutor'
        self.assertEqual(self.get().status_code,403)
        self.staff.access='coach'
        self.assertEqual(self.get(day='2026-11-29').status_code,404)
        self.assertEqual(self.get(identity='b'*32).status_code,404)

    def test_unretained_unpublished_or_unverified_assets_do_not_restore_removed_meetings(self):
        original=deepcopy(self.assets[0].scope)
        for change in ('retained','status','playback','context','target','artifact','owner','library'):
            with self.subTest(change=change):
                asset=self.assets[0];asset.scope=deepcopy(original);asset.status='ready'
                asset.target_id=calendar_key(self.context);asset.library_id='999001'
                if change=='retained':asset.scope.pop('original_occurrence_retained')
                if change=='status':asset.status='queued'
                if change=='playback':asset.scope['playback_verified_video_id']='another-video'
                if change=='context':asset.scope['context']={**self.context,'event':'another-event'}
                if change=='target':asset.target_id='another-target'
                if change=='artifact':asset.scope['graph_artifact_id']='another-recording'
                if change=='owner':asset.scope['owner_email']='other@example.invalid'
                if change=='library':asset.library_id='999002'
                asset.save()
                self.assertEqual(self.get().status_code,404)

    def test_cancelled_changed_or_unsuccessful_saved_evidence_is_not_restored(self):
        original=deepcopy(self.job.result)
        for change in ('cancelled','event','published','video','import','success','owner'):
            with self.subTest(change=change):
                self.job.result=deepcopy(original);self.job.last_success_at=self.stamp;self.job.owner_email=OWNER
                if change=='cancelled':self.job.result['event']['isCancelled']=True
                if change=='event':self.job.result['event']['start']['dateTime']='2026-12-09T10:00:00Z'
                if change=='published':self.job.result['artifacts'][0]['lmsBunnyRecording']['state']='pending'
                if change=='video':self.job.result['artifacts'][0]['lmsBunnyRecording']['videoId']='other-video'
                if change=='import':self.job.result['artifacts'][0]['lmsBunnyRecording']['importId']=str(uuid.uuid4())
                if change=='success':self.job.last_success_at=None
                if change=='owner':self.job.owner_email='other@example.invalid'
                self.job.save()
                self.assertEqual(self.get().status_code,404)

    def test_calendar_display_deduplicates_current_and_retained_occurrences(self):
        retained=retained_events(OWNER,self.day,self.day+timedelta(days=1),[])
        self.assertTrue(retained[0]['lmsHistoricalRecording'])
        self.assertEqual(retained_events(OWNER,self.day,self.day+timedelta(days=1),[self.event]),[self.event])
