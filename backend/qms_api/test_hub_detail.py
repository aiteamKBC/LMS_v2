"""Synthetic only. The session reader must not require live meetings or AI."""
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from .hub_assessment import InvalidAssessment, validate_result, SATISFACTION_SLOT, VERSIONS
from .hub_detail import SUPPORT, feedback, participant, session_detail, assessment, current_analyses
from .hub_pilot import (checked_response, request_body, reassess_satisfaction,
                        revised_result, satisfaction_request)
from .hub_sources import ended, local_occurrence
from .hub_views import hub
from .test_hub_assessment import fixture


class SessionTests(SimpleTestCase):
    def test_report_and_list_select_the_same_completed_revision(self):
        row = dict(id='one', kind='MCM', block='', sourceVersion='v')
        def job(slot, score):
            return SimpleNamespace(session_id='one', pilot_slot=slot, source_version='v',
                                   form_version=VERSIONS['MCM'][0], status='completed',
                                   result=dict(answers=[dict(score=score)], programme=dict(version='A'), ksbFindings=[]))
        latest, original = job(SATISFACTION_SLOT, 5), job('original', 1)
        with patch('qms_api.hub_detail.HubAnalysis.objects') as manager:
            ordered = manager.order_by.return_value
            ordered.__iter__.return_value = ordered.filter.return_value = [latest, original]
            for status, score in [('running', 1), ('failed', 1), ('completed', 5)]:
                latest.status = status
                selected = assessment(row, current_analyses('one'))
                self.assertEqual(selected, assessment(row, current_analyses()))
                self.assertEqual(selected['answers'], [dict(score=score)])
            ordered.filter.assert_called_with(session_id='one')
            self.assertEqual(assessment(dict(row, sourceVersion='changed'), current_analyses('one'))['answers'], [])

    def test_details_are_private_and_require_a_valid_id(self):
        key = '00000000-0000-0000-0000-000000000001'
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='admin')), \
                patch('login.permissions._accesses_of', return_value=set()) as grants, \
                patch('qms_api.hub_views.session_detail',return_value=None) as reader:
            request = RequestFactory().get('/', {'id':key})
            self.assertEqual(hub(request,'session').status_code,403)
            grants.return_value = {'super-admin'}
            self.assertEqual(hub(RequestFactory().get('/?id=bad'),'session').status_code,400)
            reader.assert_not_called()
            result = hub(request,'session')
            self.assertEqual(result.status_code,404)
            self.assertIn('no-store',result['Cache-Control'])
            reader.assert_called_once_with(key)

    def test_no_contact_read_on_ambiguous_meeting(self):
        for row in [dict(lms=None),dict(lms={'booking':'one'},uniqueMeeting=False)]:
            with patch('qms_api.hub_detail.inventory',return_value=iter([row])), patch('qms_api.hub_detail.lms') as read:
                self.assertIsNone(session_detail('wrong'))
                read.assert_not_called()

    def test_only_valid_saved_selections_on_the_exact_form(self):
        for native in (True,False):
            base = (dict(fieldType='list_item',configuration={'options':['Agree']}) if native
                    else dict(aptemType=5,options=['Agree']))
            fields = [dict(base,title='5. '+SUPPORT,id='one',key='one'),
                      dict(base,title='Lecture content',id='two',key='two')]
            section = dict(title='Learner Feedback on Teaching & Curriculum (5 minutes)',fields=fields)
            snapshot = dict(sections=[section],templateSource={'family':'MCM'})
            review = dict(native_id='native' if native else None, snapshot=snapshot,
                          answers=json.dumps({'one':' Agree ','two':'Agree','other':'Agree'}))
            self.assertEqual([item['support'] for item in feedback(review)],[True,False])
            review['answers']={'one':'unlisted'}
            self.assertEqual(feedback(review),[])
            review['answers']={'one':'Agree'}
            section['enabled']=False
            self.assertEqual(feedback(review),[])

    def test_form_evidence_only_supports_satisfaction(self):
        form,ctx,_=fixture('MCM')
        form.update(sourceText='Test', additionalEvidenceInstructions='Test')
        form['criteria'][1]['id']='mcm.satisfaction'
        ctx['model']='gpt-5.4-mini'
        ctx['evidence'][0]['id']='C1'
        ctx['deterministicResults']['test-0'].update(evidenceIds=['C1'],limitations=[])
        ctx['evidence'].append(dict(id='F1',sessionId=ctx['sessionId'],text='Example answer',
                                    sourceReference='lms-review:curriculum:1:test'))
        body=request_body(form,ctx,dict(full_name='Test',owner_name='Coach'))
        content = json.loads(body['messages'][1]['content'])
        self.assertEqual(content['learnerFeedback'], {'id':'F1','text':'Example answer'})
        self.assertNotIn('F1', [cue[0] for cue in content['cues']])
        schema=body['response_format']['json_schema']['schema']
        self.assertNotIn('F1',schema['$defs']['cue']['enum'])
        self.assertIn('F1',json.dumps(schema['properties']['answers']['properties']['mcm.satisfaction']))
        answers={c['id']:dict(score=3,firstCue='C1',otherCues=[],explanation='Supported',limitations=[])
                 for c in form['criteria'][1:]}
        with self.assertRaises(InvalidAssessment):
            checked_response({'answers':answers},form,ctx)
        missing = dict(score=1,explanation='Not discussed',evidenceLimitation='No transcript cue')
        with self.assertRaises(InvalidAssessment):
            checked_response({'answers':{**answers, 'mcm.satisfaction':missing}}, form, ctx)
        answers['mcm.satisfaction']['firstCue']='F1'
        report=checked_response({'answers':answers},form,ctx)
        self.assertEqual(report['answers'][1]['evidence'][0]['id'],'F1')
        answers['test-2']['firstCue']='F1'
        with self.assertRaises(InvalidAssessment):
            checked_response({'answers':answers},form,ctx)

    def test_single_form_revision_excludes_transcript_and_retains_other_answers(self):
        form, ctx, payload = fixture('MCM')
        form['criteria'][6]['id']='mcm.satisfaction'
        payload['ksbFindings']=[]
        payload['answers'][6].update(id='mcm.satisfaction', score=1, evidenceIds=[],
                                     limitations=['No spoken answer'])
        original=SimpleNamespace(result=validate_result(payload,form,ctx),pk='original')
        cue=dict(id='F1',sessionId=ctx['sessionId'],text='Support question. Answer: Agree',
                 sourceReference='lms-review:curriculum:one:5')
        ctx['evidence'].append(cue)
        body=satisfaction_request(form,cue)
        self.assertEqual(json.loads(body['messages'][1]['content']), dict(id='F1',text=cue['text']))
        self.assertNotIn(ctx['sessionId'],json.dumps(body))
        self.assertNotIn(ctx['evidence'][0]['text'],json.dumps(body))
        data=dict(reviewedCue='F1',score=5,explanation='Written support confirmed',limitations=[])
        report=revised_result(data,original,form,ctx)
        self.assertEqual(report['previousFingerprint'],'original')
        self.assertEqual(original.result['answers'][6]['score'],1)
        self.assertEqual(report['answers'][6]['evidence'],[cue])
        self.assertEqual([i for i,a in enumerate(report['answers']) if a!=original.result['answers'][i]],[6])
        for update in [dict(score=4),dict(reviewedCue='C1'),dict(score=1),dict(extra='unexpected')]:
            with self.assertRaises(InvalidAssessment):
                revised_result(dict(data,**update),original,form,ctx)
        negative=revised_result(dict(data,score=1,limitations=['Insufficient support details']),original,form,ctx)
        self.assertEqual(negative['answers'][6]['evidence'],[])
        self.assertEqual(negative['answers'][6]['reviewedForm'],cue)
        cue['sessionId']='another-session'
        with self.assertRaises(InvalidAssessment):
            revised_result(data,original,form,ctx)

    def test_single_revision_never_resubmits_a_consumed_slot(self):
        with patch('qms_api.hub_pilot.HubAnalysis.objects') as manager, patch('qms_api.hub_pilot.submit') as submit:
            for status in ('running','failed','completed'):
                manager.filter.return_value.first.return_value=SimpleNamespace(status=status)
                self.assertEqual(reassess_satisfaction(send=True),status)
            submit.assert_not_called()

    def test_presenter_does_not_infer_a_manager(self):
        row=dict(name='Example',role='employer',expected=True,attended=True,status='attended',
                 seconds=900,actual_record_ids='["record"]')
        roles={'record':'Presenter'}
        self.assertEqual(participant(row,roles)['sessionRole'],'Manager')
        self.assertIsNone(participant(dict(row,expected=False),roles)['sessionRole'])
        self.assertEqual(participant(row,roles)['meetingRole'],'Presenter')

    def test_ended_scope_and_local_transcript_check(self):
        now=datetime(2026,10,1,13,tzinfo=timezone.utc)
        booking=dict(event_type='mcr',programme_id=1,instance_programme=1,enrolment_id=2,ksb_profile_source_id=3)
        report=dict(report_key='12',begins=now-timedelta(hours=1),ends=now,n=0)
        row=local_occurrence(booking,report)
        self.assertEqual(row['block'],'Check transcript')
        self.assertTrue(ended(row,now))
        for update in [dict(uniqueMeeting=False),dict(lms=None),dict(ends=None),dict(ends=now+timedelta(minutes=1)),
                       dict(attendance_count=2),dict(actual_end_at=report['begins'])]:
            self.assertFalse(ended(dict(row,**update),now))
