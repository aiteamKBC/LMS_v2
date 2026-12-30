"""Synthetic only. No DB, network, AI jobs, or login writes."""
from types import SimpleNamespace
from datetime import date, datetime, timedelta
from unittest.mock import patch, Mock
import json

from django.test import RequestFactory, SimpleTestCase

from .hub_sources import apply_attendance, inventory, matched, UK
from .hub_team import START_DAY
from .hub_views import hub, sessions
from .hub_pilot import pilot, checked_response, submit, verified_context
from .hub_assessment import AssessmentUnavailable, InvalidAssessment
from .test_hub_assessment import fixture


class HubLiveTests(SimpleTestCase):
    def test_team_loads_only_eligible_analysis_ids_and_preserves_call_counts(self):
        now = datetime.combine(START_DAY, datetime.min.time(), UK)
        row = dict(self.attendance_row('PR', 'attended'), actual_start_at=now, date=START_DAY)
        with patch('qms_api.hub_views.inventory', return_value=[
                row, dict(row, id='missed', block='Missed'), dict(row, id='ambiguous', uniqueMeeting=False)
        ]) as read, patch('qms_api.hub_detail.HubAnalysis.objects') as jobs, \
                patch('qms_api.hub_views.linked_calls', return_value={'one': [{'recordings': ['1:00']}]}) as links:
            jobs.order_by.return_value.filter.return_value = []
            result = sessions(team=True)
        read.assert_called_once_with(since=START_DAY)
        jobs.order_by.return_value.filter.assert_called_once_with(session_id__in=['one'])
        links.assert_called_once_with([row])
        self.assertEqual([item['id'] for item in result['sessions']], ['one'])
        self.assertEqual(result['sessions'][0]['callSummary'], {'count': 1, 'recorded': 1})
        self.assertIsNone(result['sessions'][0]['old'])

    def test_team_conflicting_historical_meeting_blocks_current_match_before_attendance(self):
        start = datetime.combine(START_DAY, datetime.min.time(), UK)
        booking = dict(self.attendance_row('PR', 'attended')['lms'], event_key='key',
                       enrolment_id=1, ksb_profile_source_id=1, programme_id=1,
                       instance_programme=1, target_date=START_DAY, native=False)
        current = dict(id='one', meeting_id='shared', event_id='graph', owner='coach', is_cancelled=False,
                       booking='2', learner_key='3', component_type='progress_review',
                       actual_start_at=start, actual_end_at=start+timedelta(hours=1),
                       begins=start, ends=start+timedelta(hours=1), attendance_count=1,
                       attendance_ref='a', latest=start, n=1, synced=True, planned_date=START_DAY)
        earlier = dict(current, id='earlier', booking='other', actual_start_at=start-timedelta(days=1))
        with patch('qms_api.hub_sources.lms', side_effect=[[], [booking], []]), \
                patch('qms_api.hub_sources.external', return_value=[current, earlier]) as read, \
                patch('qms_api.hub_sources.read_evidence') as attendance:
            rows = list(inventory(since=START_DAY))
        self.assertEqual(read.call_args.args[2], [start, start, []])
        self.assertEqual([row['id'] for row in rows], ['one'])
        self.assertFalse(rows[0]['uniqueMeeting'])
        attendance.assert_not_called()

    def attendance_row(self, kind, verdict, *, source=True, learner=3):
        day = date(2026, 10, 5)
        event = 'mcr' if kind == 'MCM' else 'progress-review'
        rec = SimpleNamespace(pk=2, learner_id=learner, owner_email='coach', graph_event_id='graph',
                              scheduled_date=day, event_type=event, status='completed')
        booking = dict(booking='2', learner_key='3', owner='coach', graph_event_id='graph',
                       scheduled_date=day, event_type=event, owner_name='Coach', full_name='Example',
                       programme='Course', lifecycle_status='active')
        row = dict(id='one', kind=kind, block='', ended=True, date=day, native=kind=='MCM',
                   event_key='key', learner_attended=source, lms=booking, synced=True, uniqueMeeting=True,
                   completed=True, rag='green', score=5, prompt_version='old', metrics=[], sourceVersion='v')
        with patch('qms_api.hub_sources.read_evidence', return_value=({'key':rec},{'key':['report']},{2:['link']})), \
                patch('qms_api.hub_sources.ReviewBookingReschedule.objects') as history, \
                patch('qms_api.hub_sources.outcome', return_value=verdict) as read:
            history.filter.return_value.values_list.return_value=[2]
            apply_attendance([row])
            if learner == 3:
                read.assert_called_once_with(rec, ['report'], ['link'], native=row['native'])
            else:
                read.assert_not_called()
        return row

    def test_missed_learner_blocks_analysis_and_both_report_sources(self):
        for kind in ('PR', 'MCM'):
            with self.subTest(kind=kind):
                row = self.attendance_row(kind, 'missed')
                with self.assertRaises(AssessmentUnavailable):
                    verified_context(row)
                saved = SimpleNamespace(result={'answers':[{'score':5}]})
                with patch('qms_api.hub_views.inventory',return_value=[row]), \
                        patch('qms_api.hub_views.current_analyses',return_value={'one':saved}):
                    session = sessions()['sessions'][0]
                self.assertEqual(session['state'], 'Missed')
                self.assertEqual(session['answers'], [])
                self.assertIsNone(session['old'])
                self.assertEqual(saved.result['answers'], [{'score':5}])

    def test_attendance_is_scoped_and_pending_is_not_missed(self):
        self.assertEqual(self.attendance_row('PR','missed',learner=4)['block'],'Verify LMS booking')
        self.assertEqual(self.attendance_row('MCM','attended',source=False)['block'],'')
        self.assertEqual(self.attendance_row('PR','pending')['block'],'')
        self.assertEqual(self.attendance_row('PR','pending',source=None)['block'],'Check attendance')

    def test_missed_after_preparation_never_submits_or_reserves_a_slot(self):
        row = self.attendance_row('PR', 'missed')
        with patch('qms_api.hub_pilot.inventory',return_value=iter([row])), \
                patch('qms_api.hub_pilot.HubAnalysis.objects') as jobs, patch('openai.OpenAI') as provider:
            with self.assertRaises(AssessmentUnavailable):
                submit('test', {}, {'sessionId':'one','sourceVersion':'v'}, {}, 'v', 'key', None)
            provider.assert_not_called()
            jobs.create.assert_not_called()

    def test_identity_is_server_checked_before_read(self):
        request = RequestFactory().get('/coach_api/qms/hub/sessions/?role=super-admin')
        reader = Mock(return_value={'sessions': []})
        with patch.dict('qms_api.hub_views.READERS', sessions=reader):
            for role, grants, expected in [
                    ('learner', ['super-admin'],403), ('employer',[],403),
                    ('staff',['coach'],403),('admin',['advanced-admin'],403),
                    ('admin',['super-admin'],200)]:
                with self.subTest(role=role,grants=grants), patch(
                        'login.permissions.authenticate_request',return_value=SimpleNamespace(role=role)), patch(
                        'login.permissions._accesses_of',return_value=set(grants)):
                    result=hub(request,'sessions')
                    self.assertEqual(result.status_code,expected)
                    self.assertIn('no-store',result['Cache-Control'])
            reader.assert_called_once_with()

    def test_team_detail_routes_refuse_writes_even_with_admin_access(self):
        with patch('login.permissions.authenticate_request',return_value=SimpleNamespace(role='admin')), \
                patch('login.permissions._accesses_of',return_value={'super-admin'}):
            for source in ('sessions','session','session-recording','session-moments'):
                for method in ('POST','PUT','PATCH','DELETE'):
                    with self.subTest(source=source, method=method):
                        request=RequestFactory().generic(method, f'/coach_api/qms/hub/{source}/?scope=team&id=lms-1')
                        response=hub(request,source)
                        self.assertEqual(response.status_code,405)
                        self.assertEqual(response['Allow'],'GET')

    def test_failure_does_not_expose_details_or_report_zero(self):
        request=RequestFactory().get('/')
        with patch('login.permissions.authenticate_request',return_value=SimpleNamespace(role='admin')), patch(
                'login.permissions._accesses_of',return_value={'super-admin'}), patch.dict(
                'qms_api.hub_views.READERS', sessions=Mock(side_effect=ValueError('private error'))):
            result=hub(request,'sessions')
        self.assertEqual(result.status_code,503)
        self.assertNotIn('sessions',json.loads(result.content))
        self.assertNotIn(b'private',result.content)

    def test_booking_requires_a_verified_match(self):
        row=dict(event_id='event',owner='coach',learner_key='A',component_type='progress_review',is_cancelled=False)
        booking=dict(graph_event_id='event',owner='coach',learner_key='A',event_type='progress-review')
        self.assertTrue(matched(row,booking))
        for key in booking:
            self.assertFalse(matched(row,{**booking,key:'other'}))
        self.assertFalse(matched(dict(row,is_cancelled=True),booking))

    def test_existing_slot_never_calls_provider(self):
        with patch('qms_api.hub_pilot.HubAnalysis.objects') as manager, patch('qms_api.hub_pilot.inventory') as read:
            manager.filter.return_value.first.return_value=SimpleNamespace(status='completed')
            self.assertEqual(pilot('PR',True),'completed')
            read.assert_not_called()
            with self.assertRaises(ValueError):
                pilot('PR',True,retry_invalid_mcm=True)

    def test_mcm_locked_result_and_source_resolution(self):
        form,ctx,_=fixture('MCM')
        ctx['evidence'][0]['id']='C1'
        ctx['deterministicResults']['test-0']['evidenceIds']=['C1']
        ctx['deterministicResults']['test-0']['limitations']=[]
        answers={c['id']:dict(score=3,firstCue='C1',otherCues=[],explanation='Supported',limitations=[])
                 for c in form['criteria'][1:]}
        answers['test-1']=dict(score=1,explanation='Not established',evidenceLimitation='No verified answer')
        report=checked_response({'answers':answers},form,ctx)
        self.assertEqual(len(report['answers']),15)
        self.assertEqual(report['answers'][0]['score'],5)
        self.assertEqual(report['answers'][1]['evidence'],[])
        self.assertEqual(report['answers'][2]['evidence'],ctx['evidence'])
        answers['test-2']['firstCue']='C999'
        with self.assertRaises(InvalidAssessment):
            checked_response({'answers':answers},form,ctx)
