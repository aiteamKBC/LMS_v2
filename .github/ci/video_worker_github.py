"""Small GitHub control client. No model text is executed or used as API paths."""
from datetime import datetime,timezone
import json
import os
import re
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request,urlopen

REPOSITORY='aiteamKBC/LMS_v2'
LABEL='video-worker-incident'
PHASES=frozenset({'detected','needs_human','proposing','checking','review_required','awaiting_worker','awaiting_diagnostics',
    'awaiting_processor_release','budget_exhausted','monitor_unavailable','resolved','monitor_restored','discovery_attention','ai_unavailable'})
PHASE_AR={'detected':'تم رصد العطل','needs_human':'يحتاج تدخل المسؤول','proposing':'Codex يجهّز إصلاحًا',
    'awaiting_diagnostics':'بانتظار تشخيص من الوركر الحالي',
    'monitor_restored':'تم استئناف متابعة الوركر','discovery_attention':'اكتشاف تسجيلات Teams يحتاج مراجعة',
    'ai_unavailable':'بانتظار تفعيل وصول حساب Codex؛ المتابعة مستمرة',
    'checking':'الإصلاح تحت الاختبار','review_required':'بانتظار مراجعة PR','awaiting_worker':'بانتظار استكمال الوركر',
    'awaiting_processor_release':'بانتظار إصدار المعالج عبر Terraform','budget_exhausted':'توقف طلبات AI عند حد التشغيل',
    'monitor_unavailable':'تعذّرت قراءة تقرير الوركر','resolved':'تم التحقق من الوصول'}


class GitHubFailure(RuntimeError):
    def __init__(self,status):
        self.status=status
        super().__init__('GitHub control request failed (HTTP '+str(status)+').')


class GitHub:
    def __init__(self,token=None):
        self.token=token or os.environ['GH_TOKEN']

    def request(self,method,path,data=None):
        if not path.startswith('/') or '://' in path:raise ValueError('Invalid control API path.')
        request=Request('https://api.github.com/repos/'+REPOSITORY+path,method=method,
            data=json.dumps(data).encode() if data is not None else None,
            headers={'Authorization':'Bearer '+self.token,'Accept':'application/vnd.github+json',
                'Content-Type':'application/json','X-GitHub-Api-Version':'2022-11-28','User-Agent':'lms-video-worker-monitor'})
        try:
            with urlopen(request,timeout=25) as response:
                body=response.read(2_000_001)
        except HTTPError as error:
            raise GitHubFailure(error.code) from None
        if len(body)>2_000_000:raise GitHubFailure(502)
        return json.loads(body) if body else None

    def pages(self,path,key=None):
        page=1
        while True:
            join='&' if '?' in path else '?'
            result=self.request('GET',path+join+urlencode({'per_page':100,'page':page}))
            rows=result[key] if key else result
            yield from rows
            if len(rows)<100:return
            page+=1

    def ensure_label(self):
        try:self.request('GET','/labels/'+LABEL)
        except GitHubFailure as error:
            if error.status!=404:raise
            try:self.request('POST','/labels',{'name':LABEL,'color':'6f42c1','description':'Sanitized video worker recovery tracking'})
            except GitHubFailure as conflict:
                if conflict.status!=422:raise

    def incidents(self):
        return [(issue,state) for issue in self.pages('/issues?state=open&labels='+LABEL)
                if not issue.get('pull_request') and (state:=parse_state(issue.get('body',''))) is not None]

    def save(self,number,state,*,close=False):
        self.request('PATCH','/issues/'+str(int(number)),{'body':render_state(state),
            **({'state':'closed','state_reason':'completed'} if close else {})})

    def create_incident(self,state):
        return self.request('POST','/issues',{'title':'Video worker '+state['key'],
            'body':render_state(state),'labels':[LABEL]})

    def dispatch(self,workflow,inputs):
        if workflow not in ('video-worker-repair.yml','video-worker-candidate.yml','deploy-aws.yml'):
            raise ValueError('Unknown automation workflow.')
        self.request('POST','/actions/workflows/'+workflow+'/dispatches',{'ref':'main','inputs':inputs})

    def unresolved_reviews(self,number):
        """Native review comments are a separate gate, never a model confidence score."""
        cursor=None
        query='''query($number:Int!,$cursor:String){repository(owner:"aiteamKBC",name:"LMS_v2"){
          pullRequest(number:$number){reviewThreads(first:100,after:$cursor){nodes{isResolved}
          pageInfo{hasNextPage endCursor}}}}}'''
        while True:
            request=Request('https://api.github.com/graphql',method='POST',
                data=json.dumps({'query':query,'variables':{'number':int(number),'cursor':cursor}}).encode(),
                headers={'Authorization':'Bearer '+self.token,'Content-Type':'application/json','User-Agent':'lms-video-worker-monitor'})
            try:
                with urlopen(request,timeout=25) as response:raw=response.read(2_000_001)
            except HTTPError as error:raise GitHubFailure(error.code) from None
            if len(raw)>2_000_000:raise GitHubFailure(502)
            result=json.loads(raw)
            if result.get('errors'):raise GitHubFailure(403)
            threads=result['data']['repository']['pullRequest']['reviewThreads']
            if any(not item['isResolved'] for item in threads['nodes']):return True
            if not threads['pageInfo']['hasNextPage']:return False
            cursor=threads['pageInfo']['endCursor']


def parse_state(body):
    match=re.search(r'<!-- video-worker-state:v1 (\{[^\n]+\}) -->',body or '')
    if not match:return None
    try:
        raw=json.loads(match.group(1))
        if not isinstance(raw,dict) or not re.fullmatch(r'[a-f0-9]{24}',str(raw.get('key',''))):return None
        if raw.get('phase') not in PHASES:return None
        ids=raw.get('ids',[])
        if not isinstance(ids,list) or len(ids)>300 or any(not isinstance(item,str) or not re.fullmatch(r'[a-f0-9]{24}',item) for item in ids):return None
        pr=raw.get('pr')
        if pr is not None and (type(pr) is not int or not 0<pr<1_000_000_000):return None
        counters=raw.get('discovery')
        if not isinstance(counters,dict):counters={}
        discovery={key:counters[key] if type(counters.get(key)) is int and 0<=counters[key]<=1_000_000 else 0
            for key in ('failed','stale')}
        result = {'key':raw['key'],'ids':list(dict.fromkeys(ids)),'phase':raw['phase'],'pr':pr,
            'stage':raw.get('stage') if raw.get('stage') in ('transfer','publication','processing','unknown') else 'unknown',
            'run':raw.get('run') if type(raw.get('run')) is int and raw['run']>0 else None,
            'validations':min(3,max(0,int(raw.get('validations',0)))),
            'dispatches':min(3,max(0,int(raw.get('dispatches',0)))),
            'deploy_attempts':min(2,max(0,int(raw.get('deploy_attempts',0)))),
            'overflow':raw.get('overflow') is True,
            'discovery':discovery,
            'month':raw.get('month') if re.fullmatch(r'20[0-9]{2}-(?:0[1-9]|1[0-2])',str(raw.get('month',''))) else ''}
        delivery=raw.get('delivery')
        if (isinstance(delivery,dict) and set(delivery)=={'observed','not_in_snapshot','video_ready','transcript_missing','captions_missing'}
                and all(type(value) is int and 0<=value<=300 for value in delivery.values())
                and delivery['observed']+delivery['not_in_snapshot']==len(result['ids'])
                and all(delivery[key]<=delivery['observed'] for key in ('video_ready','transcript_missing','captions_missing'))):
            result['delivery']=delivery
        return result
    except (ValueError,TypeError,OverflowError):return None


def render_state(state):
    phase=state['phase'] if state['phase'] in PHASES else 'needs_human'
    lines=['متابعة ورْكر تسجيلات Teams','','الحالة: **'+PHASE_AR[phase]+'**.',
        'الوركر يستكمل المعالجة والربط؛ Codex يراجع الكود ويقترح الإصلاح.']
    if state['ids']:lines+=['التسجيلات المعنية: '+str(len(state['ids']))+'.']
    delivery=state.get('delivery') or {}
    if delivery:
        lines+=['من الحالات المرصودة: فيديو جاهز '+str(delivery['video_ready'])+
            '؛ نص يحتاج تحقق '+str(delivery['transcript_missing'])+
            '؛ كلمات الشاشة CC تحتاج تحقق '+str(delivery['captions_missing'])+'.']
        if delivery['not_in_snapshot']:
            lines+=['حالات تحتاج تقريرًا أحدث للتحقق: '+str(delivery['not_in_snapshot'])+'.']
    if phase=='discovery_attention':
        counters=state.get('discovery',{})
        lines+=['مهام اكتشاف متعثرة: '+str(int(counters.get('failed',0)))+
            '؛ مهام متأخرة: '+str(int(counters.get('stale',0)))+'.']
    if state.get('pr'):lines+=['','[مراجعة الإصلاح](https://github.com/'+REPOSITORY+'/pull/'+str(int(state['pr']))+')']
    if state.get('run'):lines+=['','[تشغيل المتابعة](https://github.com/'+REPOSITORY+'/actions/runs/'+str(int(state['run']))+')']
    lines+=['','<!-- video-worker-state:v1 '+json.dumps(state,ensure_ascii=True,separators=(',',':'))+' -->']
    return '\n'.join(lines)


def model_budget(gh,incident=0):
    """Count started isolated model jobs, including cancelled/retried attempts."""
    month=datetime.now(timezone.utc).strftime('%Y-%m')
    used=attempts=0
    for workflow in ('video-worker-repair.yml','video-worker-candidate.yml'):
        # A rerun can start this month even when its workflow run was created
        # last month. Count actual job start times, not workflow creation dates.
        path='/actions/workflows/'+workflow+'/runs'
        for run in gh.pages(path,'workflow_runs'):
            title=run.get('display_title','')
            try:
                named_incident=int(title.removeprefix('Video worker repair #')) \
                    if title.startswith('Video worker repair #') else None
            except (ValueError,TypeError,OverflowError):named_incident=None
            for job in gh.pages('/actions/runs/'+str(run['id'])+'/jobs?filter=all','jobs'):
                if job.get('name') not in ('Codex repair','Agent repair','Independent numeric review') \
                        or not str(job.get('started_at','')).startswith(month+'-') \
                        or job.get('conclusion')=='skipped':continue
                used+=1
                if workflow=='video-worker-repair.yml' and named_incident==incident:attempts+=1
    return {'allowed':used<=10 and (not incident or attempts<=2),'used':used,'incident_attempts':attempts,'month':month}
