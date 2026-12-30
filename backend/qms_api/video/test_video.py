"""Synthetic only. Use a fresh isolated store via the documented runner."""
import json
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from django.conf import settings
from django.test import RequestFactory
from django.utils.timezone import now

from .core import Blocked, Part, captions, digest, span, webvtt
from .views import actor_id, endpoint

TEXT = """WEBVTT

00:00:01.000 --> 00:00:02.250
<v Learner>I can now apply this at work.</v>

00:00:02.250 --> 00:00:03.000
<v Tutor>Show us how.</v>
"""


class ClockTests(unittest.TestCase):
    def test_practice_needs_more_than_a_topic(self):
        from .moments import passages
        def tags(phrase):
            content=TEXT.replace('Show us how.',phrase)
            return [item['categories'] for item in passages(content,'Other')]
        for topic in ('Safeguarding and mental health.', 'We discussed reasonable adjustments.',
                      'Do you need extra time?', 'If I gave you extra time, you could participate.',
                      'I have not arranged counselling for you.', 'I will give you extra time.',
                      'For example, the consultants did a fantastic job.', 'My manager said excellent work.',
                      'I shared the safeguarding policy.', 'I sent the wellbeing form.',
                      'If I reported this to the safeguarding lead.',
                      'We discussed how to report bullying.', 'I gave you extra time?'):
            with self.subTest(topic=topic):
                self.assertEqual(tags(topic),[])
        for practice,expected in (
                ('I reported your concern to the safeguarding lead.','safeguarding'),
                ('If you feel unsafe, you can contact the safeguarding lead.','safeguarding'),
                ('I arranged counselling for you.','wellbeing'),
                ('We made sure everyone could contribute.','inclusiveness'),
                ('I gave you extra time.','reasonable_adjustments'),
                ("I'm giving you an extra 15 minutes.",'reasonable_adjustments'),
                ('Excellent work on your assessment.','excellence')):
            with self.subTest(practice=practice):
                self.assertEqual(tags(practice),[[expected]])
        split=TEXT.replace('I can now apply this at work.','I gave you extra').replace('Show us how.','time so you could participate.')
        self.assertEqual(passages(split,'Other'),[])
        joined=passages(split.replace('<v Learner>','<v Tutor>'),'Other')
        self.assertEqual(len(joined),1)
        self.assertEqual((joined[0]['start'],joined[0]['end'],joined[0]['categories']),
                         (1000,3000,['inclusiveness','reasonable_adjustments']))

    def test_praise_continues_to_sentence_end_without_a_new_category(self):
        from .moments import passages
        from .reports import report_moments
        from .excerpts import timing
        content = """WEBVTT

00:00:01.000 --> 00:00:08.920
<v Learner>That was really helpful because I can use this to</v>

00:00:11.640 --> 00:00:14.000
<v Learner>plan my tasks</v>

00:00:14.100 --> 00:00:16.960
<v Learner>at work.</v>

00:00:17.000 --> 00:00:18.000
<v Learner>Next topic.</v>
"""
        item, = passages(content, 'Learner')
        self.assertEqual(item['quote'], 'That was really helpful because I can use this to plan my tasks at work.')
        self.assertEqual(item['categories'], ['excellence'])
        row = dict(ref='key', learner_name='Learner', actual=datetime(2026,12,23).date())
        source = dict(status='synced', exact=True, recorded_at='2026-12-23T10:00:00Z',
                      date_mismatch=False, content=content)
        moment, = report_moments(row, [source])['items']
        self.assertEqual(timing(row, [source], moment['quoteKey']), (1000,16960,True))

    def test_unfinished_or_reversed_praise_is_not_a_clip(self):
        from .moments import passages
        start = "WEBVTT\n\n00:00:00.000 --> 00:00:04.000\n<v Tutor>Excellent work on</v>"
        continuation = "\n\n00:00:04.500 --> 00:00:06.000\n<v Tutor>the project.</v>"
        for tail in ('', continuation.replace('Tutor','Learner'),
                     continuation.replace('04.500','07.001').replace('06.000','09.000'),
                     continuation.replace('06.000','45.001'),
                     continuation.replace('the project.', 'the project...'),
                     continuation.replace('the project.', 'the project?'),
                     continuation.replace('the project.', 'the project was not demonstrated.'),
                     continuation.replace('the project.', 'x'*600+'.')):
            with self.subTest(tail=tail):
                self.assertEqual(passages(start+tail, 'Learner'), [])
        self.assertEqual(passages(start+continuation.replace('06.000','45.000'), 'Learner')[0]['end'],45000)

    def test_multipart(self):
        cues = webvtt(TEXT)
        parts = [Part(0,2000,(),'a'),Part(2000,2000,(),'b')]
        with self.assertRaisesRegex(Blocked,'ambiguous_part'):
            span(cues,parts,dict(first=0,last=1))
        p,s = span(cues,parts,dict(first=1,last=1,shift=50))
        self.assertEqual((p.revision,s['start'],s['end']),('b',2000,4000))
        self.assertEqual(webvtt(captions(cues,2000,4000,50).decode())[1]['start'],300)

    def test_invalid(self):
        for bad in ['no header',TEXT.replace('01.000','02.250'),TEXT.replace('02.250','99.000')]:
            with self.assertRaises(Blocked):
                webvtt(bad)
        with self.assertRaises(Blocked):
            span(webvtt(TEXT),[],dict(first=0,last=1,shift=True))
        with self.assertRaises(Blocked):
            span(webvtt(TEXT.replace('00:00:03','00:12:03')), [Part(0,800000,(),'v')],dict(first=0,last=1))

    def test_range(self):
        from .media import interval,private
        self.assertEqual(interval('bytes=-2',10),(8,9))
        self.assertEqual(interval('bytes=2-',10),(2,9))
        for h in ['bytes=10-','bytes=0-1,3-4','bytes=-0','bytes=5-2']:
            self.assertEqual(private(h,10,None).status_code,416)


@unittest.skipUnless(getattr(settings,'VIDEO_SYNTHETIC_TEST',False),'Needs isolated private store')
class VideoTests(unittest.TestCase):
    def test_overview_does_not_grant_access_to_media(self):
        from .overview import overview
        from .sources import reader
        self.grant.delete()
        row = dict(kind='progress_review',held=7,reports=1,paired=0,
                   held_learners=6,matched_learners=4,matched=5,unmatched=2,transcripts=4,matched_reports=3,
                   unlinked=4,unlinked_pairs=1)
        with patch('qms_api.video.sources.reader') as read, patch('qms_api.video.reports.authorised_rows',return_value=[]):
            db=read.return_value.__enter__.return_value
            db.execute.return_value.fetchall.return_value=[row]
            result=json.loads(self.request('overview',{}).content)
            self.assertEqual(result['groups'][0]['held'],7)
            self.assertEqual(result['groups'][0]['matched_reports'],0)
            self.assertEqual(result['matchedLearners'],4)
            self.assertEqual(result['groups'][0]['matched'],5)
            self.assertNotIn('planned_learners',result['groups'][0])
            self.assertEqual(result['pairs'],1)
            self.assertEqual(result['start'],'2026-12-14')
            read.assert_called_once_with('sessions')
            with patch('login.permissions._accesses_of',return_value=set()):
                self.assertEqual(self.request('overview',{}).status_code,403)
            read.assert_called_once()
        self.assertEqual(self.request('media',self.ids).status_code,403)
        for name in ('site','live'):
            with self.assertRaisesRegex(Blocked,'new_era_only'),reader(name):
                self.fail('Unexpected connection')

    def test_cache_matching_and_actual_window(self):
        from django.db import connections, transaction
        from .overview import SUMMARY
        db=connections['video']
        if db.vendor!='postgresql':
            # The isolated SQLite runner has no PostgreSQL time zone operators.
            return
        with transaction.atomic(using='video'), db.cursor() as c:
            c.execute("""create temporary table all_sessions_cache (
              id int, component_type text, learner_id int, matching_state text, has_transcript bool,
              ai_status text, report_ai jsonb, planned_date date, actual_start_at timestamptz,
              actual_end_at timestamptz, meeting_id int, superseded_by_id int) on commit drop""")
            c.execute("""insert into all_sessions_cache values
              (1,'progress_review',1,'matched',true,'completed','{}','2020-12-23','2020-12-22 10:00Z','2020-12-22 11:00Z',5,null),
              (2,'progress_review',1,'unmatched',false,'pending',null,'2020-12-24',null,null,null,null),
              (3,'progress_review',2,'matched',true,'completed','{}','2020-12-23','2020-12-23 10:00Z','2020-12-23 11:00Z',6,1),
              (4,'monthly_coaching',1,'matched',true,'completed','{}','2020-12-24','2020-12-24 10:00Z','2020-12-24 11:00Z',7,null)""")
            for table in (
                'report_ai (session_id int,component_type text,ai_status text)',
                'meeting_transcripts (id int,meeting_id int,status text,transcript_id text,metadata jsonb)',
                'transcripts (id text,date_mismatch bool,artifact_id text,correlation_id text)',
                'meeting_recordings (meeting_id int, metadata jsonb,status text)',
                'attendance_reports (meeting_id int,status text,meeting_start_at timestamptz,meeting_end_at timestamptz)',
            ):
                c.execute(f'create temporary table {table} on commit drop')
            c.execute("""insert into attendance_reports
                         select n,'synced','2020-12-24 10:00Z','2020-12-24 11:00Z' from generate_series(6,7) n""")
            sql=SUMMARY.replace('public.','pg_temp.').replace('kbc_quality_media.','pg_temp.')
            c.execute(sql,('2020-12-23','2020-12-28'))
            rows={r[0]:dict(zip([d[0] for d in c.description],r)) for r in c.fetchall()}
            pr=rows['progress_review']
            self.assertEqual([pr[k] for k in ('matched','unmatched','held','transcripts','paired')],
                             [0,0,0,0,0])
            self.assertEqual((pr['held_learners'],pr['matched_learners'],pr['unlinked']),(1,1,1))
            self.assertEqual(rows['monthly_coaching']['held'],1)

    @patch('qms_api.video.reports.current_reports',return_value={'s':[dict(label='Current',rag='green',
        score=4,explanation='Current assessment',evidence=[dict(id='C1',timestamp='00:00:12',text='Sample')])]})
    def test_saved_report_requires_access_and_returns_only_selected_fields(self, current):
        row=dict(sid='s',ref='d'*64,learner_key='101',email='example@example.invalid',
                 learner_name='Example',coach_name='Test',component_type='progress_review',
                 planned='2026-12-16',actual='2026-12-24',rating='green',score='4',criterion_count=1,
                 report={'executive_summary':'Stored summary','other':'private',
                         'qa':[dict(metric='Test criterion',rag='green',rating_1_to_5=4,
                                    evidence=[dict(timecode='00:00:12',quote='Sample',other='private')])]})
        self.grant.delete()
        with patch('qms_api.video.reports.excluded_profiles',return_value=[]) as exclusions, \
                patch('qms_api.video.reports.reader') as read:
            with patch('login.permissions._accesses_of',return_value=set()):
                for action in ['reports','report','moments','moment-counts']:
                    self.assertEqual(self.request(action,dict(key=row['ref'])).status_code,403)
            read.assert_not_called()
            self.assertEqual(self.request('report',{}).status_code,400)
            self.assertEqual(self.request('report',{},True).status_code,405)
            db=read.return_value.__enter__.return_value
            db.execute.return_value.fetchall.return_value=[row]
            listing=json.loads(self.request('reports',{}).content)['rows'][0]
            self.assertEqual(listing['actual'],'2026-12-24')
            self.assertNotIn('report',listing)
            self.assertNotIn('email',listing)
            row['report']=json.dumps(row['report'])
            response=self.request('report',dict(key=row['ref']))
            self.assertEqual(response.status_code,200)
            self.assertIn('no-store',response['Cache-Control'])
            self.assertNotIn(b'private',response.content)
            self.assertEqual(json.loads(response.content)['criteria'][0]['evidence'],['00:00:12 · Sample'])
            self.assertEqual(self.request('report',dict(key='e'*64)).status_code,404)
            self.assertEqual(json.loads(response.content)['criteria'][0]['name'],'Current')
            current.return_value = {}
            self.assertEqual(self.request('report',dict(key=row['ref'])).status_code,404)
            current.return_value = {'s':[{}]}
            exclusions.return_value=[dict(learner_key='101',email=None)]
            self.assertEqual(json.loads(self.request('reports',{}).content),{'rows':[]})
            self.assertEqual(self.request('report',dict(key=row['ref'])).status_code,404)
            exclusions.side_effect=RuntimeError()
            self.assertEqual(self.request('report',dict(key=row['ref'])).status_code,503)

    @patch('qms_api.video.reports.current_reports',return_value={'s':[{}],'t':[{}]})
    def test_authorised_moments_recheck_report_and_limit_excerpts(self, current):
        key='b'*64
        row=dict(sid='s',ref=key,meeting_id=101,learner_key='1',email=None,learner_name='Learner',
                 actual=datetime(2026,12,16).date())
        source=dict(meeting_id=101,status='synced',exact=True,recorded_at='2026-12-16T10:00:00Z',
                    date_mismatch=False,content=TEXT)
        with patch('qms_api.video.reports.excluded_profiles',return_value=[]) as excluded, \
                patch('qms_api.video.reports.reader') as read:
            db=read.return_value.__enter__.return_value
            db.execute.return_value.fetchall.side_effect=[[row],[source],[row],[source],[row],[row]]
            counts=self.request('moment-counts',{})
            self.assertEqual(json.loads(counts.content),{'counts':{key:1}})
            response=self.request('moments',dict(key=key))
            passage=json.loads(response.content)['items'][0]
            self.assertEqual(passage.pop('categories'),['excellence'])
            self.assertEqual(len(passage.pop('quoteKey')),64)
            self.assertEqual(passage,dict(
                start=1000,end=2250,kind='learner_impact',speaker='Learner',quote='I can now apply this at work.'))
            self.assertNotIn(b'Show us how',response.content)
            self.assertIn('no-store',response['Cache-Control'])
            excluded.return_value=[dict(learner_key='1',email=None)]
            self.assertEqual(self.request('moments',dict(key=key)).status_code,404)
            self.assertEqual(json.loads(self.request('moment-counts',{}).content),{'counts':{}})
            self.assertEqual(db.execute.call_count,6)
            self.assertEqual(self.request('moments',{}).status_code,400)
            self.assertEqual(self.request('moments',dict(key=key),True).status_code,405)

    @patch('qms_api.video.reports.current_reports',return_value={'s':[{}],'t':[{}]})
    def test_cross_report_clips_share_authorisation_timing_and_identity(self, current):
        key='a'*64
        row=dict(sid='s',ref=key,meeting_id=101,learner_key='1',email=None,learner_name='Other',
                 actual=datetime(2026,12,16).date())
        source=dict(meeting_id=101,status='synced',exact=True,recorded_at='2026-12-16T10:00:00Z',
                    date_mismatch=False,content=TEXT.replace('Show us how.','I gave you extra time so you could participate.'))
        with patch('qms_api.video.reports.excluded_profiles',return_value=[]) as excluded, \
                patch('qms_api.video.reports.reader') as read:
            db=read.return_value.__enter__.return_value
            db.execute.return_value.fetchall.side_effect=[[row,dict(row,sid='t',ref='b'*64,meeting_id=102)],[source],[row],[source],[row]]
            response=self.request('moment-counts',dict(clips='1'))
            self.assertIn('no-store',response['Cache-Control'])
            result=json.loads(response.content)
            self.assertEqual(result['counts'],{key:1,'b'*64:None})
            individual=json.loads(self.request('moments',dict(key=key)).content)
            self.assertEqual(result['clips'],{key:individual['items']})
            clip,=result['clips'][key]
            self.assertEqual(clip['categories'],['inclusiveness','reasonable_adjustments'])
            self.assertEqual(clip['kind'],'positive_practice')
            self.assertEqual((clip['start'],clip['end']),(2250,3000))
            excluded.return_value=[dict(learner_key='1',email=None)]
            self.assertEqual(json.loads(self.request('moment-counts',dict(clips='1')).content),{'counts':{},'clips':{}})

    def test_moments_distinguish_unverified_from_no_positive_passages(self):
        from .reports import report_moments
        row=dict(ref='key',learner_name='Another learner',actual=datetime(2026,12,16).date())
        source=dict(status='synced',exact=True,recorded_at='2026-12-16T10:00:00Z',date_mismatch=False,content=TEXT)
        for matches in ([],[source,source],[dict(source,exact=False)],[dict(source,content='bad')],
                        [dict(source,date_mismatch=True)],[dict(source,recorded_at='2026-12-15T10:00:00Z')]):
            self.assertEqual(report_moments(row,matches),dict(key='key',state='unverified',items=[]))
        for phrase in ('Thanks.',"That wasn't excellent work.",'If it was really helpful.', 'Was it really useful?'):
            current=dict(source,content=TEXT.replace('Show us how.',phrase))
            self.assertEqual(report_moments(row,[current]),dict(key='key',state='ready',items=[]))
        current=dict(source,content=TEXT.replace('Show us how.','Excellent work on your project.'))
        self.assertEqual(report_moments(row,[current])['items'][0]['kind'],'explicit_praise')

    def test_quoted_criteria_require_exact_unambiguous_words(self):
        from .excerpts import locate
        cues=webvtt(TEXT)
        self.assertEqual(locate('NOW apply this at work!',cues),(1000,2250))
        for quote in ('at work','work show us how','not actually spoken'):
            with self.assertRaisesRegex(Blocked,'quote_unmatched'):
                locate(quote,cues)
        with self.assertRaisesRegex(Blocked,'quote_unmatched'):
            locate('now apply this',cues+cues)

    def test_quote_preview_rechecks_grant_and_recording(self):
        from django.http import JsonResponse
        from .reports import report_moments
        from . import excerpts
        t=datetime(2026,12,16,10,tzinfo=timezone.utc)
        row=dict(ref='b'*64,meeting_id=101,learner_name='Learner',actual=t.date(),sid=1,report={'qa':[]})
        source=dict(status='synced',exact=True,recorded_at=t,date_mismatch=False,content=TEXT)
        params=dict(key=row['ref'],quote=report_moments(row,[source])['items'][0]['quoteKey'])
        record=dict(recorded_at=t,start=t.isoformat())
        candidate=self.sources.Source('sessions',self.key,'a'*64,'meeting','2026-12-16','v',
                                      state='matched',parts=[self.part])
        with patch.object(excerpts,'authorised_rows',return_value=[row]), \
                patch.object(self.sources,'candidate',return_value=candidate), \
                patch.object(self.sources,'reader') as reader, \
                patch.object(self.media,'stream',return_value=JsonResponse({})) as stream:
            reader.return_value.__enter__.return_value.execute.return_value.fetchall.side_effect=(
                [[record],[source]]*3+[[record]])
            result=self.request('excerpt',params)
            self.assertEqual(result.status_code,200)
            manifest=json.loads(result.content)
            self.assertEqual((manifest['start'],manifest['end']),(1000,2250))
            self.assertEqual(set(manifest),{'start','end','version'})
            self.assertEqual(self.request('excerpt-media',dict(**params,version='stale')).status_code,409)
            params.update(version=manifest['version'])
            self.assertEqual(self.request('excerpt-media',params,header='bytes=0-10').status_code,200)
            self.grant.delete()
            self.assertEqual(self.request('excerpt-media',params).status_code,403)
            stream.assert_called_once_with(self.part,'bytes=0-10')

    def test_local_coach_quote_gate_is_opt_in_and_read_only(self):
        import os
        from django.test import override_settings
        from django.http import JsonResponse
        from . import views

        with override_settings(DEBUG=True, ALLOWED_HOSTS=['localhost','testserver']), \
             patch.dict(os.environ, QH_NEWERA_QUOTE_PREVIEW='1'), \
             patch('qms_api.video.excerpts.preview',return_value=JsonResponse({})) as preview:
            def get(host='localhost', address='127.0.0.1'):
                request=RequestFactory().get('/',HTTP_HOST=host,REMOTE_ADDR=address)
                request.login_account=self.account
                return endpoint(request,'excerpt')
            self.assertEqual(get().status_code,200)
            self.assertNotIn('coach_request',preview.call_args.kwargs)
            preview.reset_mock()
            with patch.object(views.apps,'is_installed',return_value=False):
                self.assertEqual(get('testserver').status_code,503)
                self.assertEqual(get(address='192.0.2.1').status_code,503)
                with override_settings(DEBUG=False):
                    self.assertEqual(get().status_code,503)
                with patch.dict(os.environ,QH_NEWERA_QUOTE_PREVIEW='0'):
                    self.assertEqual(get().status_code,503)
                self.assertEqual(self.request('queue',self.body,post=True).status_code,503)
                with patch('login.permissions._accesses_of',return_value={'coach'}):
                    self.assertEqual(get().status_code,403)
                preview.assert_not_called()
                self.assertEqual(get().status_code,200)
                self.assertIs(preview.call_args.kwargs['coach_request'].login_account,self.account)

    def test_coach_preview_matches_original_and_rechecks_access_per_range(self):
        from . import coach_preview as cp
        from django.http import HttpResponse
        start=datetime(2026,12,16,10,tzinfo=timezone.utc)
        end=start+timedelta(hours=1)
        row=dict(coach_email='coach@example.invalid',event_id='event',start_at=start,end_at=end)
        context=cp.calendar_context(*row.values())
        event=dict(id='event',start={'dateTime':context['start']},end={'dateTime':context['end']})
        record=dict(recording_id='rec',correlation_id='pair',start=context['start'],finish=context['end'])
        meta=dict(id='rec',contentCorrelationId='pair',createdDateTime=context['start'],endDateTime=context['end'])
        artifact=dict(graph_artifact_id='rec',metadata=meta,created_datetime=context['start'],end_datetime=context['end'])
        job=SimpleNamespace(kind='evidence',owner_email=row['coach_email'],context=context,
                            result=dict(event=event,base='users/owner/onlineMeetings/meeting',artifacts=[artifact]))
        item=SimpleNamespace(parts=[Part(0,3600000,('meeting','owner','meeting','rec'),'v')])
        request=RequestFactory().get('/',{'reference':'not-trusted'},HTTP_RANGE='bytes=100-299')
        request.login_account=self.account
        def play(stream=False):
            return cp.play(request,row,record,item,1000,2250,stream,'binding')
        with patch.object(cp.recordings_api,'_authorised_record',return_value=(object(),None)) as auth, \
             patch.object(cp.recordings_api,'source_details',return_value=job), \
             patch.object(cp.media,'fetch') as fetch, \
             patch.object(cp.recordings_transport,'recording_response',return_value=HttpResponse(status=206)) as deliver:
            for bad in (dict(base='users/other/onlineMeetings/meeting'),dict(artifacts=[artifact,artifact]),
                        dict(event=dict(event,isCancelled=True)),dict(artifacts=[dict(artifact,graph_artifact_id='other')])):
                with patch.dict(job.result,bad),self.assertRaises(Blocked):
                    play()
            fetch.assert_not_called()
            graph=fetch.return_value.__enter__.return_value
            graph.json.return_value=dict(meta,contentCorrelationId='other')
            with self.assertRaises(Blocked):
                play()
            graph.json.return_value=meta
            manifest=json.loads(play().content)
            self.assertEqual(set(manifest),{'start','end','version'})
            lookup=auth.call_args.args[0]
            self.assertIs(lookup.login_account,self.account)
            self.assertNotEqual(lookup.GET['reference'],'not-trusted')
            with self.assertRaises(Blocked):
                play(True)
            deliver.assert_not_called()
            request.GET={'version':manifest['version']}
            self.assertEqual(play(True).status_code,206)
            self.assertEqual(deliver.call_args.kwargs['byte_range'],'bytes=100-299')
            def moment(stream=False):
                return cp.play(request,row,record,item,1000,2250,stream,'binding',moment=True)
            with patch('qms_api.video.clip_encoder.render',return_value=b'only the clip') as render:
                clip=json.loads(moment().content)
                self.assertTrue(clip['clipOnly'])
                self.assertNotEqual(clip['version'],manifest['version'])
                with self.assertRaisesRegex(Blocked,'source_changed'):
                    moment(True)
                request.GET={'version':clip['version']}
                with self.assertRaisesRegex(Blocked,'range'):
                    moment(True)
                render.assert_not_called()
                request=RequestFactory().get('/',request.GET)
                request.login_account=self.account
                response=moment(True)
                self.assertEqual(response.content,b'only the clip')
                self.assertIn('no-store',response['Cache-Control'])
                render.assert_called_once_with(job.result['base'],'rec',1000,2250)
                render.side_effect=Blocked('clip_failed',503)
                with self.assertRaisesRegex(Blocked,'clip_failed'):
                    moment(True)
                deliver.assert_called_once()
            auth.return_value=(None,HttpResponse(status=403))
            fetch.reset_mock()
            with self.assertRaises(Blocked) as denied:
                play(True)
            self.assertEqual(denied.exception.status,403)
            fetch.assert_not_called()
            deliver.assert_called_once()

    def test_monitor_requires_local_csrf_and_a_live_session_and_starts_once(self):
        import os
        from django.test import override_settings
        from . import auto_clips as auto, views
        self.account.pk=self.account.id
        def start(method='POST',csrf=True,host='localhost'):
            request=RequestFactory().generic(method,'/',HTTP_HOST=host)
            request.login_account=self.account
            request.login_session=SimpleNamespace(pk=7,account_id=self.account.id)
            request._dont_enforce_csrf_checks=csrf
            return endpoint(request,'watch-moments').status_code
        with override_settings(DEBUG=True,ALLOWED_HOSTS=['localhost','testserver']), \
             patch.dict(os.environ,QH_NEWERA_QUOTE_PREVIEW='1',QH_NEWERA_AUTO_CLIPS='1'), \
             patch.object(views.apps,'is_installed',return_value=False), \
             patch.object(auto,'_sessions',set()),patch.object(auto.threading,'Thread') as worker:
            self.assertEqual(start('GET'),405)
            self.assertEqual(start(csrf=False),403)
            self.assertEqual(start(host='testserver'),503)
            with patch.dict(os.environ,QH_NEWERA_AUTO_CLIPS='0'):
                self.assertEqual(start(),503)
            with patch('login.permissions._accesses_of',return_value={'coach'}):
                self.assertEqual(start(),403)
            worker.assert_not_called()
            self.assertEqual(start(),202)
            self.assertEqual(start(),202)
            worker.return_value.start.assert_called_once()
            self.assertEqual(worker.call_args.kwargs['args'],(7,self.account.id))

    def test_monitor_stops_without_current_session_and_executive_grant(self):
        from . import auto_clips as auto
        with patch.object(auto.LoginSession.objects,'select_related') as sessions, \
             patch.object(auto,'_accesses_of',return_value={'super-admin'}) as grants, \
             patch.object(auto,'_changes',return_value=[]) as scan:
            matched=sessions.return_value.filter
            matched.return_value.first.return_value=SimpleNamespace(account=self.account)
            self.assertTrue(auto._scan(9,self.account.id,{}))
            check=matched.call_args.kwargs
            self.assertEqual((check['pk'],check['account_id']),(9,self.account.id))
            self.assertTrue(check['revoked_at__isnull'] and check['account__is_active'])
            self.assertLessEqual(check['expires_at__gt'],now())
            grants.return_value={'coach'}
            self.assertFalse(auto._scan(9,self.account.id,{}))
            matched.return_value.first.return_value=None
            self.assertFalse(auto._scan(9,self.account.id,{}))
            scan.assert_called_once()

    def test_monitor_retries_failed_cuts_without_blocking_other_reports(self):
        from . import auto_clips as auto
        known={}
        changes=[('v1','pr',['a']),('v2','mcm',['b'])]
        with patch.object(auto,'_account',return_value=self.account), \
             patch.object(auto,'_changes',side_effect=[changes,changes[:1]]), \
             patch('qms_api.video.excerpts.preview',side_effect=[Blocked('clip_busy',503),None,None]) as cut:
            self.assertTrue(auto._scan(9,self.account.id,known))
            self.assertEqual(known,{'mcm':'v2'})
            self.assertTrue(auto._scan(9,self.account.id,known))
            self.assertEqual(known,{'pr':'v1','mcm':'v2'})
            self.assertEqual([call.args[1]['quote'] for call in cut.call_args_list],['a','b','a'])

    def test_completion_monitor_cuts_after_extraction_and_playback_reuses_verified_bytes(self):
        import os
        from . import auto_clips as auto, coach_preview, excerpts, moment_store
        row=dict(ref=self.key,sid=1,meeting_id=2,actual=datetime(2026,12,24).date(),learner_name='Example')
        source=dict(meeting_id=2,status='synced',exact=True,recorded_at='2026-12-24T10:00:00Z',
                    date_mismatch=False,content=TEXT.replace('Show us how.','I gave you extra time so you could participate.'))
        record=dict(recording_id='recording',correlation_id='pair',start=source['recorded_at'],
                    finish='2026-12-24T11:00:00Z',recorded_at=source['recorded_at'])
        meta=dict(id='recording',contentCorrelationId='pair',createdDateTime=record['start'],
                  endDateTime=record['finish'])
        item=SimpleNamespace(state='matched',parts=[self.part],version='v',original='origin')
        cache={}
        from collections import OrderedDict
        with patch.dict(os.environ,QH_MOMENT_STORE=''),patch.object(auto,'_sessions',{7}), \
             patch.object(auto,'_clips',OrderedDict()),patch.object(auto,'_account',return_value=self.account) as account, \
             patch.object(auto.reports,'authorised_rows',side_effect=[[],[row],[row],[row]]), \
             patch.object(auto.reports,'reader') as monitor,patch.object(excerpts,'authorised_rows',return_value=[row]), \
             patch.object(self.sources,'reader') as reader,patch.object(self.sources,'candidate',return_value=item), \
             patch.object(coach_preview,'authorised_source',return_value=('base','url')) as access, \
             patch.object(self.media,'fetch') as graph,patch.object(moment_store,'retrieve') as azure, \
             patch('qms_api.video.clip_encoder.render',return_value=b'short clip') as render:
            revision=[dict(meeting_id=2,updated_at='first')]
            monitor.return_value.__enter__.return_value.execute.return_value.fetchall.side_effect=[
                revision,[source],revision,[dict(meeting_id=2,updated_at='second')],[source]]
            reader.return_value.__enter__.return_value.execute.return_value.fetchall.side_effect=[[record],[source]]*5
            graph.return_value.__enter__.return_value.json.return_value=meta
            self.assertTrue(auto._scan(7,self.account.id,cache))
            render.assert_not_called()
            self.assertTrue(auto._scan(7,self.account.id,cache))
            render.assert_called_once_with('base','recording',2250,3000)
            self.assertTrue(auto._scan(7,self.account.id,cache))
            access.assert_called_once()
            (session,version),=auto._clips
            self.assertEqual(session,7)
            moment,=auto.reports.report_moments(row,[source])['items']
            params=dict(key=self.key,quote=moment['quoteKey'],version=version)
            request=SimpleNamespace(login_account=self.account,login_session=SimpleNamespace(pk=7),GET=params,headers={})
            def play():
                return excerpts.preview(self.actor,params,None,stream=True,coach_request=request)
            self.assertEqual(play().content,b'short clip')
            render.assert_called_once()
            access.side_effect=Blocked('inaccessible',403)
            with self.assertRaisesRegex(Blocked,'inaccessible'):
                play()
            access.side_effect=None
            meta['@odata.etag']='new'
            with self.assertRaisesRegex(Blocked,'source_changed'):
                play()
            self.assertTrue(auto._scan(7,self.account.id,cache))
            self.assertEqual(render.call_count,2)
            azure.assert_not_called()
            account.return_value=None
            with patch.object(auto.connections,'close_all'):
                auto._watch(7,self.account.id)
            self.assertFalse(auto._sessions)
            self.assertFalse(auto._clips)

    def test_azure_sdk_round_trip_with_offline_http_transport(self):
        import io
        import os
        import requests
        import urllib3
        from qms_api.video import moment_store as store
        asset={}
        def send(session,req,**kwargs):
            result=requests.Response()
            result.request=req
            result.url=req.url
            result.status_code=200
            data=b''
            if 'restype=container' in req.url:
                result.headers['x-ms-meta-qh_purpose']='positive-moments-dev'
            elif req.method=='PUT':
                self.assertFalse(asset)
                self.assertEqual(req.headers.get('If-None-Match'),'*')
                asset.update(data=req.body,meta={k:v for k,v in req.headers.items() if k.lower().startswith('x-ms-meta-')})
                result.status_code=201
            elif not asset:
                result.status_code=404
                result.headers['x-ms-error-code']='BlobNotFound'
            else:
                result.headers.update(asset['meta'])
                result.headers.update({'Content-Type':'video/mp4','Content-Length':str(len(asset['data'])),'ETag':'"stub"'})
                if req.method=='GET':
                    self.assertEqual(req.headers['If-Match'],'"stub"')
                    result.status_code=206
                    data=asset['data']
                    result.headers['Content-Range']='bytes 0-%s/%s'%(len(data)-1,len(data))
            result.raw=urllib3.HTTPResponse(body=io.BytesIO(data),request_method=req.method,preload_content=False,headers=result.headers,status=result.status_code)
            return result
        with patch.dict(os.environ, QH_MOMENT_STORE='azure-dev', QH_MOMENT_DEV_ACCOUNT='onlytest',
                        QH_MOMENT_DEV_CONTAINER='test-only', QH_MOMENT_DEV_SAS='ss=b&srt=co&sp=rc&spr=https&sig=synthetic'), \
             patch.object(requests.Session,'send',send), \
             patch('socket.socket.connect',side_effect=AssertionError('no network')):
            args=('1'*64,'a'*64,'2'*64)
            first=store.retrieve(*args,lambda:b'synthetic')
            self.assertEqual(first,store.retrieve(*args))
            with patch.dict(os.environ,QH_MOMENT_DEV_SAS=''):
                with self.assertRaisesRegex(Blocked,'clip_storage_unavailable'):
                    store.retrieve(*args)

    def test_azure_moment_first_play_reuse_and_protected_link(self):
        import os
        from urllib.parse import urlencode, urlsplit
        from django.test import override_settings
        from azure.core.exceptions import ResourceNotFoundError
        from . import coach_preview, views, moment_store
        params={'key':self.key,'quote':digest('synthetic quote')}
        row=dict(ref=self.key,sid=1,meeting_id=2)
        record=dict(recording_id='recording',correlation_id='pair',start='2026-12-24T10:00:00Z',
                    finish='2026-12-24T11:00:00Z',recorded_at='2026-12-24T10:00:00Z')
        meta=dict(id='recording',contentCorrelationId='pair',createdDateTime=record['start'],
                  endDateTime=record['finish'])
        item=SimpleNamespace(state='matched',parts=[self.part],version='v',original='origin')
        missing=ResourceNotFoundError('Missing')
        missing.error_code='BlobNotFound'
        def call(action,query=None,method='GET',csrf=True,**extra):
            url='/'+action+'/?'+urlencode(params) if query is None else query
            request=RequestFactory().generic(method,url,HTTP_HOST='localhost',**extra)
            request.login_account=self.account
            request._dont_enforce_csrf_checks=csrf
            return endpoint(request,action)
        with override_settings(DEBUG=True,ALLOWED_HOSTS=['localhost']), \
             patch.dict(os.environ,QH_NEWERA_QUOTE_PREVIEW='1',QH_MOMENT_STORE='azure-dev'), \
             patch.object(views.apps,'is_installed',return_value=False), \
             patch('qms_api.video.excerpts.authorised_rows',return_value=[row]), \
             patch.object(self.sources,'reader') as reader, \
             patch.object(self.sources,'candidate',return_value=item), \
             patch('qms_api.video.excerpts.timing',return_value=(1000,2250,True)) as timing, \
             patch.object(coach_preview,'authorised_source',return_value=('base','url')) as access, \
             patch.object(self.media,'fetch') as graph, \
             patch('qms_api.video.clip_encoder.render',return_value=b'only a short clip') as render, \
             patch.object(moment_store,'_container') as azure:
            reader.return_value.__enter__.return_value.execute.return_value.fetchall.return_value=[record]
            graph.return_value.__enter__.return_value.json.return_value=meta
            container=azure.return_value.__enter__.return_value
            container.get_container_properties.return_value=SimpleNamespace(
                public_access=None,metadata={'qh_purpose':'positive-moments-dev'})
            blob=container.get_blob_client.return_value
            blob.get_blob_properties.side_effect=missing
            self.assertEqual(call('save-moment').status_code,405)
            self.assertEqual(call('save-moment',method='POST',csrf=False).status_code,403)
            with patch.dict(os.environ,QH_MOMENT_STORE=''):
                self.assertEqual(call('save-moment',method='POST').status_code,503)
            manifest=json.loads(call('excerpt').content)
            self.assertTrue(manifest['saveOnPlay'])
            self.assertEqual(call('save-moment',method='POST').status_code,409)
            azure.assert_not_called()
            params['version']=manifest['version']
            first=call('save-moment',method='POST')
            self.assertEqual(first.status_code,200)
            data=b''.join(first.streaming_content)
            link=first['X-Moment-Link']
            self.assertEqual(urlsplit(link).path,'/coach_api/qms/hub/video/saved-moment/')
            self.assertNotIn('version=',link)
            render.assert_called_once_with('base','recording',1000,2250)
            upload=blob.upload_blob.call_args
            self.assertEqual(upload.args,(data,))
            self.assertIs(upload.kwargs['overwrite'],False)
            self.assertEqual(upload.kwargs['metadata']['link'],link)
            self.assertEqual(call('saved-moment',link).status_code,404)
            blob.get_blob_properties.side_effect=None
            blob.get_blob_properties.return_value=SimpleNamespace(size=len(data),etag='revision',
                metadata=upload.kwargs['metadata'],content_settings=upload.kwargs['content_settings'])
            blob.download_blob.return_value.readall.return_value=data
            second=call('save-moment',method='POST')
            self.assertEqual(second['X-Moment-Link'],link)
            self.assertEqual(b''.join(second.streaming_content),data)
            reopened=call('saved-moment',link,HTTP_RANGE='bytes=1-3')
            self.assertEqual(reopened.status_code,206)
            self.assertEqual(b''.join(reopened.streaming_content),data[1:4])
            blob.download_blob.return_value.readall.return_value=b'x'*len(data)
            self.assertEqual(call('saved-moment',link).status_code,409)
            container.get_container_properties.return_value.public_access='blob'
            self.assertEqual(call('save-moment',method='POST').status_code,503)
            azure.reset_mock()
            meta['@odata.etag']='changed'
            self.assertEqual(call('saved-moment',link).status_code,409)
            with patch('login.permissions._accesses_of',return_value={'coach'}):
                self.assertEqual(call('saved-moment',link).status_code,403)
            graph.reset_mock()
            access.side_effect=Blocked('inaccessible',403)
            self.assertEqual(call('saved-moment',link).status_code,403)
            timing.return_value=(1000,2250,False)
            self.assertEqual(call('save-moment',method='POST').status_code,400)
            graph.assert_not_called()
            azure.assert_not_called()
            render.assert_called_once()

    def test_saved_report_sql_enforces_booking_scope(self):
        from django.db import connections, transaction
        from .reports import REPORTS
        db=connections['video']
        if db.vendor!='postgresql':
            return
        with transaction.atomic(using='video'), db.cursor() as c:
            c.execute("""create temporary table all_sessions_cache on commit drop as
              select n id, n meeting_id, n learner_id, n lms_review_id, 'PR learner' learner_name,
              'coach' coach_name, '' learner_email, 'progress_review' component_type,
              date '2020-12-24' planned_date, timestamptz '2020-12-16 10:00Z' actual_start_at,
              timestamptz '2020-12-16 11:00Z' actual_end_at, true learner_attended,
              'matched' matching_state, null::int superseded_by_id, 'completed' ai_status,
              '{"qa":[{}]}'::jsonb report_ai from generate_series(1,6) n""")
            c.execute("""create temporary table report_ai on commit drop as select id, id session_id,
              component_type,ai_status,report_ai report,report_ai->'qa' metrics from all_sessions_cache""")
            c.execute("""create temporary table lms_reviews on commit drop as
                         select id,id learner_lms_id from all_sessions_cache""")
            c.execute("""create temporary table meetings on commit drop as
                         select id,false is_cancelled from all_sessions_cache""")
            sql='select * from ('+REPORTS.replace('public.','pg_temp.')+') r where copies=1'
            period=['2020-12-23','2020-12-28']
            c.execute(sql,period)
            keys={row['learner_key']:row['ref'] for row in
                  (dict(zip([d[0] for d in c.description],r)) for r in c.fetchall())}
            self.assertEqual(keys,{})  # All planned in range, all held earlier.
            c.execute("update all_sessions_cache set actual_start_at='2020-12-23 00:00Z', actual_end_at='2020-12-23 01:00Z',planned_date='2020-12-16'")
            c.execute(sql,period)
            keys={row['learner_key']:row['ref'] for row in
                  (dict(zip([d[0] for d in c.description],r)) for r in c.fetchall())}
            self.assertEqual(len(keys),6)
            c.execute("update all_sessions_cache set actual_start_at='2020-12-22 23:59Z' where id=2")
            c.execute("update all_sessions_cache set matching_state='unmatched' where id=3")
            c.execute("update all_sessions_cache set superseded_by_id=1 where id=4")
            c.execute("update all_sessions_cache set meeting_id=5 where id=6")
            for learner,key in keys.items():
                c.execute(sql+' and ref=%s',period+[key])
                self.assertEqual(len(c.fetchall()),int(learner=='1'))

    def test_december_boundary_and_negative_evidence(self):
        from . import moments
        for kind in ('PR', 'MCM'):
            self.assertFalse(moments.enabled(datetime(2026,12,13,23,59,tzinfo=timezone.utc), kind=kind))
            self.assertTrue(moments.enabled(datetime(2026,12,14,tzinfo=timezone.utc), kind=kind))
        self.assertFalse(moments.enabled(datetime(2026,12,22,23,59,tzinfo=timezone.utc)))
        self.assertTrue(moments.enabled(datetime(2026,12,23,tzinfo=timezone.utc)))
        d=json.loads(self.request('detail',self.ids).content)
        self.assertEqual(d['positiveMoments'],[dict(first=0,last=0,start=1000,end=2250,
                                                  kind='learner_impact',local=True)])
        item=self.sources.Source('live','x','y','z','2026-12-23','v')
        item.cues=webvtt(TEXT.replace('I can now apply this at work.',"That wasn't an excellent session."))
        self.assertEqual(moments.suggestions(item),[])

    def test_live_positive_cannot_change_ratings(self):
        from qms_api import hub_lecture_pilot as pilot
        prep=dict(timed=webvtt(TEXT),day='2026-12-23',clips={},scrub=str)
        answers={k:dict(rating=pilot.choices(v)[0],reason='Synthetic',clips=[])
                 for k,v in pilot.observations().items()}
        no_moments=pilot.validate(dict(answers,positiveMoments=[]),prep)
        x=dict(kind='learner_impact',first=0,last=0)
        result=pilot.validate(dict(answers,positiveMoments=[x,x,dict(x,last=500)]),prep)
        self.assertEqual(result['observations'],no_moments['observations'])
        self.assertEqual(len(result['positiveMoments']['items']),1)
        self.assertNotIn('apply this',str(result))
        self.assertEqual(result['positiveMoments']['invalid'],1)

    def test_pr_mcm_same_request_and_reject_form_evidence(self):
        from qms_api.hub_pilot import checked_response,request_body
        from qms_api.test_hub_assessment import fixture
        for kind in ('PR','MCM'):
            form,ctx,_=fixture(kind)
            form.update(sourceText='Form',additionalEvidenceInstructions='Test')
            ctx.update(model='gpt-5.4-mini',momentDay='2026-12-23')
            ctx['evidence'][0].update(id='C1',end='00:01:04.000')
            ctx['deterministicResults']['test-0'].update(evidenceIds=['C1'],limitations=[])
            body=request_body(form,ctx,dict(full_name='Student',owner_name='Coach'))
            self.assertIn('positiveMoments',body['response_format']['json_schema']['schema']['required'])
            payload={'answers':{}}
            if kind=='PR':
                payload['ksbFindings']=[]
            for criterion in form['criteria'][1:]:
                refs=dict(evidenceIds=['C1']) if kind=='PR' else dict(firstCue='C1',otherCues=[])
                payload['answers'][criterion['id']]=dict(score=5,explanation='Synthetic',limitations=[],**refs)
            x=dict(kind='explicit_praise',first='C1',last='C1')
            result=checked_response(dict(payload,positiveMoments=[x,dict(x,last='F1')]),form,ctx)
            self.assertEqual(result['positiveMoments']['invalid'],1)
            self.assertEqual(result['positiveMoments']['items'][0]['start'],62500)
            self.assertEqual(result['answers'],checked_response(dict(payload,positiveMoments=[]),form,ctx)['answers'])

    def setUp(self):
        from . import sources,media,jobs
        from .models import Grant
        self.jobs,self.media,self.sources = jobs,media,sources
        self.account=SimpleNamespace(role='admin',id=uuid.uuid4(),email='reviewer@example.invalid')
        self.actor=actor_id(self.account)
        self.key=digest(str(self.account.id))
        self.grant=Grant.objects.create(actor=self.actor,source=self.key,original='a'*64,
             expires=now()+timedelta(hours=1),evidence='Offline synthetic',can_review=True,can_cut=True)
        self.part=Part(0,5000,('drive','x','y'),'v')
        self.version='a'
        def records(kind,actor,key):
            return [sources.Source(kind,key,'a'*64,'Workshop','2026-12-23',self.version,
                                   parts=[self.part],cues=webvtt(TEXT))]
        for mock in (patch.object(sources,'inventory',side_effect=records),
                     patch.object(media,'verify',side_effect=lambda x:x),
                     patch('login.permissions._accesses_of',return_value={'super-admin'})):
            mock.start()
            self.addCleanup(mock.stop)
        self.ids=dict(key=self.key,kind='sessions')
        self.body=dict(**self.ids,confirmed=True,selection=dict(first=0,last=1,context=0),
                       version=sources.resolve('sessions',self.actor,self.key)[0].version)

    def request(self,action,data,post=False,header=''):
        factory=RequestFactory()
        request=(factory.post('/',data,content_type='application/json') if post else
                 factory.get('/',data,HTTP_RANGE=header))
        request.login_account=self.account
        request._dont_enforce_csrf_checks=True
        return endpoint(request,action)

    def test_source_revision_and_grants(self):
        self.assertEqual(self.request('detail',self.ids).status_code,200)
        self.assertEqual(self.request('queue',{**self.body,'confirmed':False},True).status_code,400)
        self.version='b'
        self.assertEqual(self.request('queue',self.body,True).status_code,409)
        self.grant.expires=now()
        self.grant.save()
        for act in ('captions','media','detail'):
            self.assertEqual(self.request(act,self.ids).status_code,403)
        with patch('login.permissions._accesses_of',return_value=set()):
            self.assertEqual(self.request('list',dict(kind='live')).status_code,403)

    def test_session_duplicates_and_dates(self):
        t=datetime(2026,12,23,10,tzinfo=timezone.utc)
        r=dict(component_type='monthly_coaching',sid='s',learner_id=3,meeting_id=5,id=8,artifact_id='t',
               recording_id='r',online_meeting_id='m',artifact_owner_user_id='o',correlation_id='c',
               title='Meeting',actual_start_at=t,actual_end_at=t+timedelta(minutes=10),copies=1,matches=1,
               versions=1,status='synced',recording_status='synced',transcript_id='t',is_cancelled=False,
               date_mismatch=False,start=t.isoformat(),finish=(t+timedelta(minutes=10)).isoformat(),
               scheduled_at=t,start_at=t,recorded_at=t,duration_seconds=600,reports=0)
        candidate=lambda **kw:self.sources.candidate('sessions',{**r,**kw})
        self.assertEqual(candidate().state,'matched')
        for k in ('copies','matches','versions'):
            self.assertEqual(candidate(**{k:2}).state,'ambiguous')
        self.assertEqual(candidate(recorded_at=t+timedelta(days=1)).state,'wrong_date')
        self.assertNotEqual(candidate().key,candidate(learner_id=4).key)

    def test_existing(self):
        r=dict(session_id='s',clip_key='x',clip_drive_id='d',clip_item_id='i',recording_drive_id='D',
               recording_item_id='I',source_recording_drive_id='D',source_recording_item_id='I',
               title='Example',day='2026-12-23',trim_status='completed',nk=1,nf=1,trim_start_seconds='1.12',
               trim_end_seconds='3.4',pipeline_status='pending',jobs='')
        self.assertEqual(self.sources.candidate('existing',r).parts[0].duration,2280)
        self.assertEqual(self.sources.candidate('existing',dict(r,source_recording_item_id='no')).state,'unverified')

    def test_website_pointer_integrity_and_hold(self):
        from . import site
        data=b'0000ftypSafety'
        checksum=sha256(data).hexdigest()
        row=dict(id='abc',title='Example',date='2026-12-23',membership_verified=True,audience_allowed=True,
                 status_allowed=True,audit_verified=True,holds=[],sha256=checksum,status='allowed',audience='staff')
        with patch.object(site,'binding',return_value=lambda k,n:json.dumps({'sha256':checksum}).encode()
                   if k.endswith('.json') else data):
            media=site.site_item('testimonials',row,True).parts[0].media
            self.assertEqual(site.object_bytes(media),data)
            self.assertEqual(media[1],'quality-testimonials/abc/'+checksum+'.mp4')
            with self.assertRaises(Blocked):
                site.site_item('testimonials',dict(row,holds=['hold']),True)
            with self.assertRaises(Blocked):
                site.site_item('testimonials',dict(row,sha256='b'*64),True)
            with self.assertRaises(Blocked):
                site.object_bytes(('archive',media[1],'a'*64))

    def test_lease_and_retries(self):
        jobs=self.jobs
        job=jobs.queue(self.actor,self.body)
        old=jobs.claim()
        self.assertIsNone(jobs.claim())
        jobs.Render.objects.filter(pk=job.pk).update(lease=now()-timedelta(seconds=2))
        new=jobs.claim()
        jobs.finish(old,error='worker_error')
        job.refresh_from_db()
        self.assertEqual(job.attempt,new.attempt)
        jobs.finish(new,error='worker_error')
        jobs.finish(jobs.claim(),error='worker_error')
        job.refresh_from_db()
        self.assertEqual((job.state,job.attempts),('failed',3))

    def test_clip_seek_can_open_a_range_while_previous_socket_is_open(self):
        import io
        import socket
        from urllib.parse import urlsplit
        from urllib.request import urlopen, Request
        from . import clip_encoder
        data=b'0000ftyp'+bytes(4096)
        def remote(base, recording_id, header, if_range=None):
            a,b=self.media.interval(header,len(data))
            response=io.BytesIO(data[a:b+1])
            response.headers={'Content-Range':f'bytes {a}-{b}/{len(data)}','ETag':'v1'}
            response.status=206
            return response
        with patch.object(clip_encoder.recordings_transport,'open_source',side_effect=remote):
            with clip_encoder.seekable_source('test','rec') as url:
                target=urlsplit(url)
                with socket.create_connection((target.hostname,target.port),timeout=2) as old:
                    old.sendall(f'GET {target.path} HTTP/1.0\r\n'.encode())
                    with urlopen(Request(url,headers={'Range':'bytes=100-119'}),timeout=2) as new:
                        self.assertEqual(new.status,206)
                        self.assertEqual(new.read(),data[100:120])

    def test_ffmpeg_clip_reads_verified_ranges_and_returns_only_selected_time(self):
        import io
        import tempfile
        from pathlib import Path
        from . import clip_encoder
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)/'source.mp4'
            self.jobs.run('ffmpeg',['-f','lavfi','-i','testsrc=size=320x180:rate=25','-f','lavfi',
                '-i','sine=frequency=400','-t','7','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',source])
            data = source.read_bytes()
            def remote(base, recording_id, byte_range, if_range=None):
                self.assertEqual((base,recording_id),('verified','meeting'))
                first,last = self.media.interval(byte_range,len(data))
                result = io.BytesIO(data[first:last+1])
                result.status = 206
                result.headers = {'Content-Range':f'bytes {first}-{last}/{len(data)}','ETag':'v1'}
                return result
            with patch.object(clip_encoder.recordings_transport,'open_source',side_effect=remote) as fetch:
                clip = clip_encoder.render('verified','meeting',3000,4750)
                self.assertGreaterEqual(fetch.call_count,2)
                self.assertTrue(all(call.args[2] for call in fetch.call_args_list))
                self.assertNotEqual(clip,data)
                output = Path(folder)/'result.mp4'
                output.write_bytes(clip)
                self.assertLess(abs(self.jobs.probe(output,True)-1750),100)
                fetch.reset_mock()
                with self.assertRaisesRegex(Blocked,'invalid_timing'):
                    clip_encoder.render('verified','meeting',0,46000)
                fetch.assert_not_called()
                invalid=remote('verified','meeting','bytes=0-63')
                invalid.status=200
                fetch.side_effect=[invalid]
                with self.assertRaisesRegex(Blocked,'range_unverified'):
                    clip_encoder.render('verified','meeting',3000,4750)

    def test_real_ffmpeg(self):
        jobs=self.jobs
        def synthetic(part,path):
            jobs.run('ffmpeg',['-f','lavfi','-i','testsrc=size=320x180:rate=25','-f','lavfi',
                     '-i','sine=frequency=400','-t','5','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',path])
        def queue():
            res=self.request('queue',self.body,True)
            self.assertEqual(res.status_code,200,res.content)
            return json.loads(res.content)['job']
        pk=queue()
        self.assertEqual(queue(),pk)
        with patch.object(self.media,'download',side_effect=synthetic):
            self.assertTrue(jobs.work())
            job=jobs.Render.objects.get(pk=pk)
            self.assertEqual(job.state,'needs_review',job.error)
            video,track=jobs.paths(job)
            self.assertLess(abs(jobs.probe(video,True)-2000),100)
            c=webvtt(track.read_text(encoding='utf8'))
            self.assertEqual((c[0]['start'],c[-1]['end'],c[0]['speaker']),(0,2000,'Learner'))
            args=dict(**self.ids,job=pk,version=job.version,attempt=str(job.attempt))
            response=self.request('media',args,header='bytes=5-33')
            self.assertEqual(response.status_code,206)
            self.assertIn('no-store',response['Cache-Control'])
            self.assertEqual(b''.join(response.streaming_content),video.read_bytes()[5:34])
            self.assertEqual(b''.join(self.request('captions',args).streaming_content),track.read_bytes())
            self.assertEqual(self.request('approve',args,True).status_code,400)
            args['reason']='Timing'
            self.assertEqual(self.request('reject',args,True).status_code,200)
            self.assertEqual(self.request('render',args,True).status_code,200)
            self.assertTrue(jobs.work())
            job.refresh_from_db()
            self.assertEqual(job.state,'needs_review')
            self.assertEqual(self.request('approve',args,True).status_code,409)
            args['attempt']=str(job.attempt)
            self.assertEqual(self.request('approve',args,True).status_code,200)
            job.refresh_from_db()
            self.assertEqual(job.state,'approved')
            self.assertEqual(job.event_set.filter(event='needs_review').count(),2)
            jobs.paths(job)[0].write_bytes(b'changed')
            self.assertEqual(self.request('media',args).status_code,409)
            self.grant.delete()
            self.assertEqual(self.request('captions',args).status_code,403)
