"""Trusted incident control plane. This code never processes a recording."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

from video_worker_github import GitHub,GitHubFailure,model_budget,parse_state,REPOSITORY
from video_worker_incidents import validate_snapshot,group_incidents,confirmed_delivery,deployed_source_commit,CODE_ERRORS
from video_worker_policy import validate_result,patch_paths,numeric_retry_change_only,existing_tests_preserved,AUTO_SOURCE,AUTO_TEST

MONITOR_KEY=hashlib.sha256(b'video-worker-monitor-reader').hexdigest()[:24]
COVERAGE_KEY=hashlib.sha256(b'video-worker-monitor-coverage').hexdigest()[:24]
DISCOVERY_KEY=hashlib.sha256(b'video-worker-discovery-backlog').hexdigest()[:24]


def outputs(**values):
    path=os.environ.get('GITHUB_OUTPUT')
    if path:
        with open(path,'a',encoding='utf-8') as stream:
            for key,value in values.items():
                text=json.dumps(value,separators=(',',':')) if not isinstance(value,str) else value
                if '\n' in text or '\r' in text:raise ValueError('Invalid control output.')
                stream.write(key+'='+text+'\n')


def git(repository,*args,input=None,raw=False):
    value=subprocess.check_output(['git',*args],cwd=repository,input=input,stderr=subprocess.DEVNULL).decode()
    return value if raw else value.strip()


def state_for(gh,number):
    issue=gh.request('GET','/issues/'+str(int(number)))
    state=parse_state(issue.get('body',''))
    if state is None or not any(item.get('name')=='video-worker-incident' for item in issue.get('labels',[])):
        raise ValueError('Unrecognized worker incident.')
    return issue,state


def fresh_snapshot():
    from video_worker_aws import read_snapshot
    return validate_snapshot(read_snapshot())


def delivery_counts(snapshot, identifiers):
    rows={row['id']:row for row in snapshot['rows']}
    selected=[rows[key] for key in dict.fromkeys(identifiers) if key in rows]
    return {'observed':len(selected),'not_in_snapshot':len(set(identifiers))-len(selected),
        'video_ready':sum(row['status']=='ready' and row['published'] and row['component_linked'] for row in selected),
        'transcript_missing':sum(not row['transcript_ready'] for row in selected),
        'captions_missing':sum(not row['captions_ready'] for row in selected)}


def active_run(gh,workflow,incident):
    title=('Video worker repair #' if workflow=='video-worker-repair.yml' else 'Video worker candidate #')+str(incident)
    runs=gh.request('GET','/actions/workflows/'+workflow+'/runs?branch=main&per_page=30')['workflow_runs']
    return any(run.get('display_title')==title and run.get('status')!='completed' for run in runs)


def dispatch_once(gh,workflow,issue,state,inputs):
    if active_run(gh,workflow,issue['number']):return False
    if state.get('dispatches',0)>=3:
        state['phase']='needs_human';return False
    state['dispatches']=state.get('dispatches',0)+1
    state['run']=None
    gh.save(issue['number'],state)
    gh.dispatch(workflow,inputs)
    return True


def ensure_merged_deployment(gh,state,pr):
    """Recover a lost dispatch after a bot fast-forward, never rerun failed CI."""
    merged=pr.get('merge_commit_sha')
    if not isinstance(merged,str) or not re.fullmatch(r'[a-f0-9]{40}',merged):
        state['phase']='needs_human';return
    latest=gh.request('GET','/branches/main')['commit']['sha']
    comparison=gh.request('GET','/compare/'+merged+'...'+latest)
    if comparison.get('status') not in ('ahead','identical'):
        state['phase']='needs_human';return
    runs=gh.request('GET','/actions/workflows/deploy-aws.yml/runs?head_sha='+latest+'&branch=main&per_page=20')['workflow_runs']
    if runs:
        if all(item.get('status')=='completed' for item in runs) and runs[0].get('conclusion')!='success':
            state['phase']='needs_human'
        return
    if state.get('deploy_attempts',0)>=2:
        state['phase']='needs_human';return
    state['deploy_attempts']=state.get('deploy_attempts',0)+1
    # An explicit SHA is the deployment workflow's intentional rollback path.
    # Automated repairs always retain its latest-main freshness guard.
    gh.dispatch('deploy-aws.yml',{'ref':''})


def collect(gh):
    snapshot=fresh_snapshot()
    groups=group_incidents(snapshot)
    diagnostic_source=hashlib.sha256(json.dumps(snapshot['source_hashes'],sort_keys=True).encode()).hexdigest()
    gh.ensure_label()
    existing={state['key']:(issue,state) for issue,state in gh.incidents()}
    if MONITOR_KEY in existing:
        issue,state=existing[MONITOR_KEY];state['phase']='monitor_restored';gh.save(issue['number'],state,close=True)
    if any(snapshot['discovery'].values()):
        state={'key':DISCOVERY_KEY,'ids':[],'phase':'discovery_attention','pr':None,'run':None,
            'stage':'unknown','validations':0,'month':datetime.now(timezone.utc).strftime('%Y-%m'),
            'discovery':snapshot['discovery']}
        if DISCOVERY_KEY in existing:gh.save(existing[DISCOVERY_KEY][0]['number'],state)
        else:gh.create_incident(state)
    elif DISCOVERY_KEY in existing:
        issue,state=existing[DISCOVERY_KEY];state['phase']='monitor_restored';gh.save(issue['number'],state,close=True)
    if snapshot['truncated']:
        state={'key':COVERAGE_KEY,'ids':[],'phase':'monitor_unavailable','pr':None,'run':None,
            'stage':'unknown','validations':0,'month':datetime.now(timezone.utc).strftime('%Y-%m')}
        if COVERAGE_KEY in existing:gh.save(existing[COVERAGE_KEY][0]['number'],state)
        else:gh.create_incident(state)
    elif COVERAGE_KEY in existing:
        issue,state=existing[COVERAGE_KEY];state['phase']='monitor_restored';gh.save(issue['number'],state,close=True)
    for key,(issue,state) in existing.items():
        if key in (MONITOR_KEY,COVERAGE_KEY,DISCOVERY_KEY):continue
        group=groups.get(key)
        identifiers=list(dict.fromkeys([*state['ids'],*(group['ids'] if group else [])]))
        state['overflow']=state.get('overflow',False) or len(identifiers)>300
        state['ids']=identifiers[:300]
        state['delivery']=delivery_counts(snapshot,state['ids'])
        if not state['overflow'] and confirmed_delivery(snapshot,state['ids']):
            state['phase']='resolved';gh.save(issue['number'],state,close=True)
        elif key not in groups:
            gh.save(issue['number'],state)
    dispatched=False
    for key,group in groups.items():
        if key in existing:issue,state=existing[key]
        else:
            state={'key':key,'ids':[],'phase':'detected','pr':None,'run':None,
                'stage':group['stage'],'validations':0,'month':datetime.now(timezone.utc).strftime('%Y-%m')}
            issue=gh.create_incident(state)
        identifiers=list(dict.fromkeys([*state['ids'],*group['ids']]))
        state['overflow']=state.get('overflow',False) or len(identifiers)>300
        state['ids']=identifiers[:300]
        state['delivery']=delivery_counts(snapshot,state['ids'])
        if (group['reason']=='privacy_review' and group['can_propose'] and not state.get('pr')
                and state['phase']=='needs_human' and state.get('diagnostic_source')!=diagnostic_source):
            state['phase']='detected'
        if state['overflow']:
            state['phase']='needs_human';gh.save(issue['number'],state);continue
        if state.get('pr'):
            pr=gh.request('GET','/pulls/'+str(state['pr']))
            if pr.get('merged'):
                state['phase']='awaiting_processor_release' if state['stage']=='processing' else 'awaiting_worker'
                ensure_merged_deployment(gh,state,pr)
            elif pr.get('state')=='closed':state['phase']='needs_human'
            elif state['phase']=='checking' and state['validations']<3 and not dispatched:
                # The candidate workflow owns the exact-head checks and merge.
                dispatched=dispatch_once(gh,'video-worker-candidate.yml',issue,state,
                    {'pr':str(state['pr']),'incident':str(issue['number'])})
        elif group['can_propose'] and state['phase'] in ('detected','proposing','awaiting_diagnostics','ai_unavailable') and not dispatched:
            if os.environ.get('VIDEO_WORKER_CODEX_ENABLED')!='true':state['phase']='ai_unavailable'
            else:
                state['phase']='proposing'
                if group['reason']=='privacy_review':
                    state['diagnostic_source']=diagnostic_source
                    state['diagnosis_only']=True
                dispatched=dispatch_once(gh,'video-worker-repair.yml',issue,state,
                    {'incident':str(issue['number']),'mode':'repair'})
        elif not group['can_propose'] and state['phase']=='detected':
            state['phase']='awaiting_diagnostics' if group['reason']=='code_failure' and group['error_type'] in CODE_ERRORS else 'needs_human'
        gh.save(issue['number'],state)


def reader_error(gh):
    gh.ensure_label()
    previous=next(((issue,state) for issue,state in gh.incidents() if state['key']==MONITOR_KEY),None)
    state={'key':MONITOR_KEY,'ids':[],'phase':'monitor_unavailable','pr':None,'run':int(os.environ['GITHUB_RUN_ID']),
        'stage':'unknown','validations':0,'month':datetime.now(timezone.utc).strftime('%Y-%m')}
    if previous:gh.save(previous[0]['number'],state)
    else:gh.create_incident(state)


def prepare(gh,number,mode,repository):
    base=git(repository,'rev-parse','HEAD')
    if mode=='smoke':
        packet={'smoke':True,'base_commit':base}
        outputs(active='true',packet=json.dumps(packet,separators=(',',':')),source_ref=base)
        return
    _,state=state_for(gh,number)
    if os.environ.get('VIDEO_WORKER_CODEX_ENABLED')!='true':
        state['phase']='ai_unavailable';gh.save(number,state);outputs(active='false');return
    state['run']=int(os.environ['GITHUB_RUN_ID']);gh.save(number,state)
    snapshot=fresh_snapshot()
    group=group_incidents(snapshot).get(state['key'])
    if not group or not group['can_propose']:
        state['phase']='needs_human';gh.save(number,state);outputs(active='false');return
    source=deployed_source_commit(snapshot['source_hashes'],repository)
    if not source:
        state['phase']='needs_human';gh.save(number,state);outputs(active='false');return
    ref=base
    if state.get('pr'):
        pr=gh.request('GET','/pulls/'+str(state['pr']))
        if pr.get('merged') or pr.get('state')!='open':outputs(active='false');return
        ref=pr['head']['sha']
    packet={**group,'schema':1,'smoke':False,'base_commit':ref,'deployed_source_commit':source,
        'source_hashes':snapshot['source_hashes'],'incident':number}
    outputs(active='true',packet=json.dumps(packet,separators=(',',':')),source_ref=ref)


def publish(gh,number,mode,repository):
    raw=os.environ.get('MODEL_RESULT','')
    if not raw:
        if mode=='smoke':raise ValueError('The Codex connection test did not return a result.')
        _,state=state_for(gh,number);state['phase']='budget_exhausted' if os.environ.get('MODEL_ALLOWED')=='false' else 'needs_human'
        gh.save(number,state);return
    base=git(repository,'rev-parse','HEAD')
    result=validate_result(json.loads(raw),base)
    if mode=='smoke':
        if result['patch']:raise ValueError('A connectivity test cannot publish a patch.')
        outputs(smoke_passed='true');return
    _,state=state_for(gh,number)
    if result['outcome']!='patch':
        if result['outcome']=='already_fixed' and state.get('pr'):
            state['phase']='checking';state['dispatches']=0
            gh.save(number,state)
            gh.dispatch('video-worker-candidate.yml',{'pr':str(state['pr']),'incident':str(number)})
        else:
            state['phase']=('awaiting_processor_release' if state['stage']=='processing' or state.get('diagnosis_only') else 'awaiting_worker') \
                if result['outcome']=='already_fixed' else 'needs_human'
            gh.save(number,state)
        return
    paths=patch_paths(result['patch'],repository)
    existing=gh.request('GET','/pulls/'+str(state['pr'])) if state.get('pr') else None
    if existing and (existing['state']!='open' or existing['head']['sha']!=base):
        raise ValueError('The proposal branch changed; preserve the newer work.')
    branch=existing['head']['ref'] if existing else 'codex/video-worker/'+state['key']+'-'+os.environ['GITHUB_RUN_ID']
    if not re.fullmatch(r'codex/video-worker/[a-f0-9]{24}-[0-9]+',branch):raise ValueError('Invalid proposal branch.')
    subprocess.run(['git','apply','--index','--check'],cwd=repository,input=result['patch'].encode(),check=True,capture_output=True)
    subprocess.run(['git','apply','--index'],cwd=repository,input=result['patch'].encode(),check=True,capture_output=True)
    git(repository,'config','user.name','github-actions[bot]')
    git(repository,'config','user.email','41898282+github-actions[bot]@users.noreply.github.com')
    git(repository,'checkout','-B',branch)
    git(repository,'commit','-m','Repair video worker incident '+state['key'])
    git(repository,'push','origin','HEAD:refs/heads/'+branch)  # Never force or overwrite another writer.
    if existing:pr=existing
    else:
        body=('Proposed worker repair for incident #'+str(number)+'.\n\n'
            'The scheduled worker owns every recording transfer and publication. '
            'This automation does not dispatch, crop, upload or publish media.\n\n'
            'Changed paths:\n'+''.join('- '+path+'\n' for path in paths)+
            '\nTrusted candidate checks and exact-head independent review gate any automatic merge. '
            'Privacy, identity, routing, CPU and infrastructure changes require human review. '
            'The incident stays open until actual publication, component placement, transcript and captions are confirmed.\n\n'
            '<!-- video-worker-incident:'+str(number)+' -->')
        pr=gh.request('POST','/pulls',{'title':'Video worker repair '+state['key'],'base':'main','head':branch,'body':body})
    state.update(pr=pr['number'],phase='checking',run=int(os.environ['GITHUB_RUN_ID']),dispatches=0)
    gh.save(number,state)
    gh.dispatch('video-worker-candidate.yml',{'pr':str(pr['number']),'incident':str(number)})


def candidate_context(gh,pr_number,incident,repository):
    pr=gh.request('GET','/pulls/'+str(pr_number))
    if pr['state']!='open' or pr['base']['ref']!='main' or pr['head']['repo']['full_name']!=REPOSITORY:
        outputs(active='false');return
    _,state=state_for(gh,incident)
    if state.get('pr')!=pr_number or not re.fullmatch('codex/video-worker/'+state['key']+r'-[0-9]+',pr['head']['ref']):
        raise ValueError('The PR is not bound to this worker incident.')
    if state['validations']>=3:
        state['phase']='review_required';gh.save(incident,state);outputs(active='false');return
    git(repository,'fetch','origin','main',pr['head']['ref'])
    controls=git(repository,'rev-parse','HEAD')
    base=git(repository,'rev-parse','origin/main')
    if controls!=base:
        # Reusable workflow definitions also come from github.sha. Merely
        # updating a .control checkout would leave those definitions stale.
        state.update(validations=state['validations']+1,phase='checking',run=int(os.environ['GITHUB_RUN_ID']))
        gh.save(incident,state)
        gh.dispatch('video-worker-candidate.yml',{'pr':str(pr_number),'incident':str(incident)})
        outputs(active='false');return
    head=pr['head']['sha']
    includes=subprocess.run(['git','merge-base','--is-ancestor',base,head],cwd=repository,capture_output=True).returncode==0
    if not includes:
        gh.request('PUT','/pulls/'+str(pr_number)+'/update-branch',{'expected_head_sha':head})
        for _ in range(8):
            time.sleep(1)
            changed=gh.request('GET','/pulls/'+str(pr_number))
            if changed['head']['sha']!=head:head=changed['head']['sha'];break
        git(repository,'fetch','origin',pr['head']['ref'])
    if subprocess.run(['git','merge-base','--is-ancestor',base,head],cwd=repository,capture_output=True).returncode:
        raise ValueError('The candidate does not include the checked main base.')
    patch=git(repository,'diff','--binary',base,head,raw=True)
    paths=patch_paths(patch,repository)
    automatic=set(paths).issubset({AUTO_SOURCE,AUTO_TEST}) and AUTO_SOURCE in paths
    if automatic:
        before=git(repository,'show',base+':'+AUTO_SOURCE);after=git(repository,'show',head+':'+AUTO_SOURCE)
        automatic=numeric_retry_change_only(before,after)
        if AUTO_TEST in paths:
            automatic=automatic and existing_tests_preserved(git(repository,'show',base+':'+AUTO_TEST),git(repository,'show',head+':'+AUTO_TEST))
    state.update(validations=state['validations']+1,phase='checking',run=int(os.environ['GITHUB_RUN_ID']))
    gh.save(incident,state)
    outputs(active='true',base=base,head=head,automatic='true' if automatic else 'false')


def candidate_finish(gh,pr_number,incident,repository):
    head=os.environ['CANDIDATE_HEAD'];base=os.environ['CANDIDATE_BASE']
    results=json.loads(os.environ['CANDIDATE_RESULTS'])
    automatic=(os.environ.get('AUTO_ELIGIBLE')=='true' and os.environ.get('AUTO_MERGE_AUTHORIZED')=='true'
        and os.environ.get('VIDEO_WORKER_CODEX_ENABLED')=='true')
    passed=all(results.get(key)=='success' for key in ('recordings','backend','attachments','teams','policy'))
    if automatic:
        passed=passed and results.get('review')=='success'
        try:review=json.loads(os.environ.get('REVIEW_RESULT') or '{}')
        except (ValueError,TypeError):review={}
        passed=passed and isinstance(review,dict) and set(review)=={'head_commit','base_commit','findings'} \
            and review.get('head_commit')==head and review.get('base_commit')==base and review.get('findings')==[]
    gh.request('POST','/check-runs',{'name':'Video worker candidate gate','head_sha':head,'status':'completed',
        'conclusion':'success' if passed else 'failure','external_id':base,
        'output':{'title':'Verified worker candidate' if passed else 'Worker candidate needs review',
            'summary':'Trusted main workflows checked this exact head against base '+base+'.'}})
    _,state=state_for(gh,incident)
    if not passed:
        state['phase']='review_required';gh.save(incident,state);return
    if not automatic:
        state['phase']='review_required';gh.save(incident,state);return
    pr=gh.request('GET','/pulls/'+str(pr_number))
    branch=gh.request('GET','/branches/main')
    if pr['state']!='open' or pr['head']['sha']!=head:return
    if gh.unresolved_reviews(pr_number):
        state['phase']='review_required';gh.save(incident,state);return
    reviews=list(gh.pages('/pulls/'+str(pr_number)+'/reviews'))
    latest_reviews={}
    for review_item in reviews:
        if review_item.get('state') in ('APPROVED','CHANGES_REQUESTED','DISMISSED'):
            latest_reviews[review_item['user']['id']]=review_item['state']
    if 'CHANGES_REQUESTED' in latest_reviews.values():
        state['phase']='review_required';gh.save(incident,state);return
    if branch.get('protected') is not False or gh.request('GET','/rules/branches/main'):
        state['phase']='review_required';gh.save(incident,state);return  # Never bypass server protections.
    if branch['commit']['sha']!=base:
        gh.dispatch('video-worker-candidate.yml',{'pr':str(pr_number),'incident':str(incident)});return
    # Fail closed for any completed failure from additional checks too.
    checks=list(gh.pages('/commits/'+head+'/check-runs','check_runs'))
    latest={}
    for check in sorted(checks,key=lambda item:item['id']):
        latest[(check.get('app',{}).get('id'),check['name'])]=check
    if any(check.get('status')!='completed' or check.get('conclusion') not in ('success','neutral','skipped')
            for check in latest.values()):
        state['phase']='review_required';gh.save(incident,state);return
    git(repository,'fetch','origin','main',pr['head']['ref'])
    if git(repository,'rev-parse','origin/main')!=base:return
    # A concurrent main advance makes this ordinary fast-forward push fail.
    # No force option, rule bypass or unreviewed base merge is permitted.
    git(repository,'push','origin',head+':refs/heads/main')
    state['phase']='awaiting_worker';gh.save(incident,state)
    gh.dispatch('deploy-aws.yml',{'ref':''})


def verify_candidate(repository):
    """Trusted original retry tests run separately from candidate additions."""
    base=os.environ['CANDIDATE_BASE'];head=os.environ['CANDIDATE_HEAD']
    if any(not re.fullmatch(r'[a-f0-9]{40}',value) for value in (base,head)):
        raise ValueError('Invalid candidate revision.')
    paths=patch_paths(git(repository,'diff','--binary',base,head,raw=True),repository)
    if os.environ.get('AUTO_ELIGIBLE')=='true':
        if not set(paths).issubset({AUTO_SOURCE,AUTO_TEST}) or not numeric_retry_change_only(
                git(repository,'show',base+':'+AUTO_SOURCE),git(repository,'show',head+':'+AUTO_SOURCE)):
            raise ValueError('The candidate exceeds the automatic numeric repair scope.')
        if AUTO_TEST in paths and not existing_tests_preserved(
                git(repository,'show',base+':'+AUTO_TEST),git(repository,'show',head+':'+AUTO_TEST)):
            raise ValueError('Existing regression tests were changed.')
    original=git(repository,'show',base+':'+AUTO_TEST,raw=True)
    runner='''import sys,socket,types,unittest
from unittest.mock import patch
sys.path.insert(0,sys.argv[1])
module=types.ModuleType('curriculum_api.test_trusted_retry')
module.__package__='curriculum_api'
with patch.object(socket.socket,'connect',side_effect=AssertionError('External networking disabled')):
    exec(compile(sys.stdin.read(),'trusted_retry_tests','exec'),module.__dict__)
    result=unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromModule(module))
sys.exit(0 if result.wasSuccessful() else 1)
'''
    subprocess.run(['python','-I','-c',runner,str(Path(repository).resolve()/'backend')],
        input=original.encode(),check=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=('collect','reader-error','prepare','budget','publish','context','finish','verify'))
    parser.add_argument('--incident',type=int,default=0);parser.add_argument('--pr',type=int,default=0)
    parser.add_argument('--mode',choices=('repair','smoke'),default='repair');parser.add_argument('--repository',default='.')
    args=parser.parse_args()
    if args.command=='verify':verify_candidate(args.repository);return
    gh=GitHub()
    if args.command=='collect':collect(gh)
    elif args.command=='reader-error':reader_error(gh)
    elif args.command=='prepare':prepare(gh,args.incident,args.mode,args.repository)
    elif args.command=='budget':
        budget=model_budget(gh,args.incident)
        outputs(allowed='true' if budget['allowed'] else 'false',used=str(budget['used']))
    elif args.command=='publish':publish(gh,args.incident,args.mode,args.repository)
    elif args.command=='context':candidate_context(gh,args.pr,args.incident,args.repository)
    elif args.command=='finish':candidate_finish(gh,args.pr,args.incident,args.repository)


if __name__=='__main__':main()
