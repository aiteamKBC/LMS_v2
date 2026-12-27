"""Control-plane recovery regressions with an in-memory GitHub fake only."""
from copy import deepcopy
import json
import os
import unittest
from unittest.mock import patch

import video_worker_automation as automation
from video_worker_github import parse_state,render_state,model_budget
from test_video_worker_incidents import snapshot,NOW
from video_worker_incidents import incident_key


def state():
    return {'key':incident_key(snapshot()['rows'][0]),'ids':['a'*24],'phase':'detected',
        'pr':None,'run':None,'stage':'publication','validations':0,'dispatches':0,'month':'2026-12'}


class FakeGitHub:
    def __init__(self,states=()):
        self.states={i+1:deepcopy(item) for i,item in enumerate(states)}
        self.saved=[];self.dispatched=[];self.closed=[];self.runs=[]
    def ensure_label(self):pass
    def incidents(self):return [({'number':number},deepcopy(value)) for number,value in self.states.items()]
    def save(self,number,value,close=False):
        self.states[number]=deepcopy(value);self.saved.append((number,deepcopy(value)))
        if close:self.closed.append(number)
    def create_incident(self,value):
        number=max(self.states,default=0)+1;self.states[number]=deepcopy(value);return {'number':number}
    def dispatch(self,workflow,inputs):self.dispatched.append((workflow,inputs))
    def request(self,method,path,data=None):
        if path.startswith('/actions/workflows/') and '/runs?' in path:return {'workflow_runs':self.runs}
        if path.startswith('/issues/'):
            value=self.states[int(path.rsplit('/',1)[1])]
            return {'body':render_state(value),'labels':[{'name':'video-worker-incident'}]}
        if path.startswith('/pulls/'):
            return {'state':'open','merged':False,'head':{'sha':'a'*40}}
        raise AssertionError((method,path))


class ControlTests(unittest.TestCase):
    def test_caption_attention_does_not_describe_every_tracked_video_as_missing(self):
        value=snapshot();row=value['rows'][0]
        row.update(status='ready',reason='none',published=True,component_linked=True,
                   captions_ready=False,transcript_ready=False,age_seconds=86400)
        current=state();current.update(key=incident_key(row),ids=[row['id'],'b'*24],phase='needs_human')
        gh=FakeGitHub([current]);self.collect(gh,value)
        counts=gh.states[1]['delivery']
        self.assertEqual(counts,{'observed':1,'not_in_snapshot':1,'video_ready':1,
                                 'transcript_missing':1,'captions_missing':1})
        self.assertEqual(parse_state(render_state(gh.states[1]))['delivery'],counts)
        self.assertIn('فيديو جاهز 1',render_state(gh.states[1]))
        self.assertEqual(gh.dispatched,[]);self.assertEqual(gh.closed,[])

    def test_issue_counters_cannot_include_private_strings_or_invent_observed_delivery(self):
        current=state();current['delivery']={'observed':1,'not_in_snapshot':0,'video_ready':2,
            'transcript_missing':0,'captions_missing':0}
        self.assertNotIn('delivery',parse_state(render_state(current)))
        current['delivery']['video_ready']='PRIVATE'
        self.assertNotIn('delivery',parse_state(render_state(current)))

    def test_absent_tracked_rows_persist_unverified_counters_without_closing_the_incident(self):
        current=state();current['phase']='needs_human'
        value=snapshot();value['rows']=[]
        gh=FakeGitHub([current]);self.collect(gh,value)
        self.assertEqual(gh.states[1]['delivery'],{'observed':0,'not_in_snapshot':1,
            'video_ready':0,'transcript_missing':0,'captions_missing':0})
        self.assertEqual(len(gh.saved),1)
        self.assertEqual(gh.closed,[]);self.assertEqual(gh.dispatched,[])

    def setUp(self):
        enabled=patch.dict(os.environ,VIDEO_WORKER_CODEX_ENABLED='true')
        enabled.start();self.addCleanup(enabled.stop)

    def collect(self,gh,value):
        with patch.object(automation,'fresh_snapshot',return_value=value):automation.collect(gh)

    def test_repeated_failed_lectures_share_one_issue_and_one_active_proposal(self):
        gh=FakeGitHub();value=snapshot()
        self.collect(gh,value)
        self.assertEqual(len(gh.states),1);self.assertEqual(len(gh.dispatched),1)
        gh.runs=[{'display_title':'Video worker repair #1','status':'in_progress'}]
        self.collect(gh,value)
        self.assertEqual(len(gh.dispatched),1)

    def test_unavailable_model_access_keeps_incidents_visible_without_paid_dispatch(self):
        gh=FakeGitHub();value=snapshot()
        with patch.dict(os.environ,VIDEO_WORKER_CODEX_ENABLED='false'):
            self.collect(gh,value)
            self.assertEqual(gh.states[1]['phase'],'ai_unavailable');self.assertEqual(gh.dispatched,[])
            with patch.object(automation,'fresh_snapshot') as remote,patch.object(automation,'outputs') as outputs:
                automation.prepare(gh,1,'repair','.')
            remote.assert_not_called();outputs.assert_called_once_with(active='false')
        self.collect(gh,value)
        self.assertEqual(len(gh.dispatched),1)

    def test_explicit_synthetic_connection_test_is_allowed_while_automatic_calls_are_disabled(self):
        gh=FakeGitHub()
        with patch.dict(os.environ,VIDEO_WORKER_CODEX_ENABLED='false'), \
                patch.object(automation,'git',return_value='a'*40),patch.object(automation,'outputs') as outputs:
            automation.prepare(gh,0,'smoke','.')
        self.assertEqual(outputs.call_args.kwargs['active'],'true')
        self.assertTrue(json.loads(outputs.call_args.kwargs['packet'])['smoke'])

    def test_cancelled_proposals_have_bounded_redispatch_instead_of_staying_stuck(self):
        gh=FakeGitHub([state()]);value=snapshot()
        for _ in range(5):self.collect(gh,value)
        self.assertEqual(len(gh.dispatched),3)
        self.assertEqual(gh.states[1]['phase'],'needs_human')

    def test_foreign_diagnostics_wait_until_the_current_owner_observes_the_same_fault(self):
        gh=FakeGitHub();value=snapshot();value['rows'][0]['current_worker_failure']=False
        self.collect(gh,value)
        self.assertEqual(gh.states[1]['phase'],'awaiting_diagnostics')
        self.assertEqual(gh.dispatched,[])
        value['rows'][0]['current_worker_failure']=True
        self.collect(gh,value)
        self.assertEqual(gh.states[1]['phase'],'proposing')
        self.assertEqual(len(gh.dispatched),1)

    def test_existing_visual_hold_gets_one_diagnosis_per_source_without_repeating_paid_calls(self):
        value=snapshot();value['rows'][0].update(reason='privacy_review',review_reason='shared_content_not_confirmed')
        current=state();current.update(key=incident_key(value['rows'][0]),phase='needs_human')
        gh=FakeGitHub([current])
        self.collect(gh,value)
        self.assertEqual(len(gh.dispatched),1)
        self.assertTrue(gh.states[1]['diagnosis_only'])
        gh.states[1]['phase']='needs_human'
        self.collect(gh,value)
        self.assertEqual(len(gh.dispatched),1)
        value['source_hashes']={key:'b'*64 for key in value['source_hashes']}
        self.collect(gh,value)
        self.assertEqual(len(gh.dispatched),2)

    def test_visual_diagnostic_cannot_close_just_because_file_is_playable(self):
        value=snapshot();value['rows'][0].update(status='ready',reason='privacy_review',
            review_reason='lecturer_camera_unconfirmed',published=True,component_linked=True,
            transcript_ready=True,captions_ready=True)
        current=state();current.update(key=incident_key(value['rows'][0]),phase='needs_human')
        gh=FakeGitHub([current]);self.collect(gh,value)
        self.assertEqual(gh.closed,[])

    def test_new_failure_in_same_group_prevents_closing_old_delivered_incident(self):
        gh=FakeGitHub([state()]);value=snapshot()
        second=deepcopy(value['rows'][0]);second['id']='b'*24
        value['rows'][0].update(published=True,component_linked=True,transcript_ready=True,captions_ready=True)
        value['rows'].append(second)
        self.collect(gh,value)
        self.assertEqual(gh.closed,[])
        self.assertEqual(set(gh.states[1]['ids']),{'a'*24,'b'*24})

    def test_coverage_or_id_overflow_requires_attention_never_false_success(self):
        gh=FakeGitHub([state()]);value=snapshot();value['truncated']=True
        value['rows']=[{**value['rows'][0],'id':format(i,'024x')} for i in range(301)]
        self.collect(gh,value)
        self.assertTrue(gh.states[1]['overflow'])
        self.assertEqual(gh.states[1]['phase'],'needs_human')
        self.assertEqual(gh.closed,[]);self.assertEqual(gh.dispatched,[])
        self.assertTrue(any(item['key']==automation.COVERAGE_KEY for item in gh.states.values()))

    def test_published_but_unlinked_or_missing_captions_cannot_close(self):
        for field in ('component_linked','transcript_ready','captions_ready'):
            gh=FakeGitHub([state()]);value=snapshot()
            value['rows'][0].update(published=True,component_linked=True,transcript_ready=True,captions_ready=True)
            value['rows'][0][field]=False
            self.collect(gh,value);self.assertEqual(gh.closed,[])
        gh=FakeGitHub([state()]);value['rows'][0][field]=True
        self.collect(gh,value);self.assertEqual(gh.closed,[1])

    def test_discovery_stalls_before_import_creation_raise_attention_without_paid_ai(self):
        gh=FakeGitHub();value=snapshot();value['rows']=[];value['discovery']['failed']=1
        self.collect(gh,value)
        self.assertEqual(gh.states[1]['key'],automation.DISCOVERY_KEY)
        self.assertEqual(gh.states[1]['phase'],'discovery_attention');self.assertEqual(gh.dispatched,[])
        self.assertEqual(gh.states[1]['discovery'],{'failed':1,'stale':0})
        value['discovery']['failed']=0
        self.collect(gh,value)
        self.assertEqual(gh.closed,[1]);self.assertEqual(gh.states[1]['phase'],'monitor_restored')

    def test_already_fixed_on_an_open_pr_runs_candidate_checks_not_awaiting_worker(self):
        current=state();current['pr']=100;gh=FakeGitHub([current])
        result={'outcome':'already_fixed','summary':'Synthetic','reason':'Already in candidate',
            'base_commit':'a'*40,'patch':'','checks':[]}
        with patch.dict(os.environ,MODEL_RESULT=json.dumps(result)),patch.object(automation,'git',return_value='a'*40):
            automation.publish(gh,1,'repair','.')
        self.assertEqual(gh.states[1]['phase'],'checking')
        self.assertEqual(gh.dispatched[0][0],'video-worker-candidate.yml')

    def test_untrusted_issue_state_cannot_smuggle_urls_or_ids(self):
        current=state();current.update(month='PRIVATE\ntext',run='https://PRIVATE',pr=None,ids=['a'*24])
        parsed=parse_state('<!-- video-worker-state:v1 '+json.dumps(current)+' -->')
        self.assertEqual(parsed['month'],'');self.assertIsNone(parsed['run'])
        current['ids']=['https://PRIVATE']
        self.assertIsNone(parse_state('<!-- video-worker-state:v1 '+json.dumps(current)+' -->'))

    def test_missing_post_merge_dispatch_recovers_without_rerunning_a_failed_deployment(self):
        from unittest.mock import Mock
        gh=Mock();current=state();pr={'merge_commit_sha':'a'*40}
        gh.request.side_effect=[{'commit':{'sha':'b'*40}},{'status':'ahead'},{'workflow_runs':[]}]
        automation.ensure_merged_deployment(gh,current,pr)
        gh.dispatch.assert_called_once_with('deploy-aws.yml',{'ref':''})
        gh.reset_mock();current=state()
        gh.request.side_effect=[{'commit':{'sha':'b'*40}},{'status':'ahead'},
            {'workflow_runs':[{'status':'completed','conclusion':'failure'}]}]
        automation.ensure_merged_deployment(gh,current,pr)
        gh.dispatch.assert_not_called();self.assertEqual(current['phase'],'needs_human')

    def test_exact_head_all_checks_independent_review_and_native_findings_gate_merge(self):
        from unittest.mock import Mock
        head='a'*40;base='b'*40
        passing={key:'success' for key in ('recordings','backend','attachments','teams','policy','review')}
        for failure in ('none','ci','independent','thread','requested','protected','check_pending','new_head','unauthorized','ai_disabled'):
            with self.subTest(failure=failure):
                gh=Mock();current=state();current['pr']=100
                results={**passing,'teams':'failure'} if failure=='ci' else passing
                review={'head_commit':head,'base_commit':base,'findings':['material bug'] if failure=='independent' else []}
                def request(method,path,data=None):
                    if path=='/check-runs':return {}
                    if path=='/branches/main':return {'protected':failure=='protected','commit':{'sha':base}}
                    if path=='/rules/branches/main':return []
                    if path=='/pulls/100':return {'state':'open','head':{'sha':'c'*40 if failure=='new_head' else head,'ref':'branch'}}
                    raise AssertionError(path)
                def pages(path,key=None):
                    if path.endswith('/reviews'):
                        return [{'state':'CHANGES_REQUESTED','user':{'id':1}}] if failure=='requested' else []
                    return [{'id':1,'name':'other','app':{'id':1},'status':'queued' if failure=='check_pending' else 'completed','conclusion':'success'}]
                gh.request.side_effect=request;gh.pages.side_effect=pages;gh.unresolved_reviews.return_value=failure=='thread'
                with patch.object(automation,'state_for',return_value=({},current)), \
                        patch.object(automation,'git',return_value=base) as git, \
                        patch.dict(os.environ,CANDIDATE_HEAD=head,CANDIDATE_BASE=base,AUTO_ELIGIBLE='true',
                            AUTO_MERGE_AUTHORIZED='false' if failure=='unauthorized' else 'true',
                            VIDEO_WORKER_CODEX_ENABLED='false' if failure=='ai_disabled' else 'true',
                            CANDIDATE_RESULTS=json.dumps(results),REVIEW_RESULT=json.dumps(review)):
                    automation.candidate_finish(gh,100,1,'.')
                pushes=[call for call in git.call_args_list if call.args[1:2]==('push',)]
                self.assertEqual(bool(pushes),failure=='none')
                if failure=='none':gh.dispatch.assert_called_once_with('deploy-aws.yml',{'ref':''})

    def test_candidate_redispatches_before_testing_when_its_trusted_controls_are_stale(self):
        from unittest.mock import Mock
        current=state();current['pr']=100;gh=Mock()
        gh.request.return_value={'state':'open','base':{'ref':'main'},
            'head':{'sha':'c'*40,'ref':'codex/video-worker/'+current['key']+'-123',
                'repo':{'full_name':'aiteamKBC/LMS_v2'}}}
        def git(repository,*args,**kwargs):
            return 'a'*40 if args==('rev-parse','HEAD') else 'b'*40
        with patch.object(automation,'state_for',return_value=({},current)), \
                patch.object(automation,'git',side_effect=git),patch.object(automation,'outputs') as outputs, \
                patch.object(automation.subprocess,'run') as commands,patch.dict(os.environ,GITHUB_RUN_ID='123'):
            automation.candidate_context(gh,100,1,'.')
        gh.dispatch.assert_called_once_with('video-worker-candidate.yml',{'pr':'100','incident':'1'})
        outputs.assert_called_once_with(active='false')
        commands.assert_not_called()
        self.assertEqual(current['validations'],1)

    def test_paid_model_budget_counts_cancelled_and_retry_jobs_and_stops_at_limit(self):
        from unittest.mock import Mock
        gh=Mock()
        def pages(path,key=None):
            if path.endswith('/runs'):return [{'id':1,'display_title':'Video worker repair #1','created_at':'2026-11-01T00:00:00Z'}]
            return [{'name':'Codex repair','started_at':NOW.isoformat(),'conclusion':'cancelled'} for _ in range(11)]
        gh.pages.side_effect=pages
        with patch('video_worker_github.datetime') as clock:
            clock.now.return_value=NOW
            budget=model_budget(gh,1)
        self.assertFalse(budget['allowed']);self.assertGreaterEqual(budget['used'],11)

    def test_alternate_incident_number_formats_cannot_bypass_the_two_attempt_cap(self):
        from unittest.mock import Mock
        gh=Mock()
        def pages(path,key=None):
            if path.endswith('video-worker-candidate.yml/runs'):return []
            if path.endswith('/runs'):
                return [{'id':index,'display_title':'Video worker repair #'+number}
                    for index,number in enumerate(('01','+1',' ١ '),1)]
            return [{'name':'Codex repair','started_at':NOW.isoformat(),'conclusion':'success'}]
        gh.pages.side_effect=pages
        with patch('video_worker_github.datetime') as clock:
            clock.now.return_value=NOW
            budget=model_budget(gh,1)
        self.assertEqual(budget['incident_attempts'],3)
        self.assertFalse(budget['allowed'])


if __name__=='__main__':unittest.main()
