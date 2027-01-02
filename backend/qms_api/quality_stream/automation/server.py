"""AWS adapter for the existing finite clip processor.

The existing coach coordinator makes a bounded readiness check. An exclusive
S3 conditional write precedes RunTask and a second one precedes processing.
No database queue, filesystem shared across hosts, or always-on model process.
"""
from contextlib import closing, contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import time, sleep
from uuid import UUID, uuid4

from django.conf import settings
from django.db import connections

from ...video.core import Blocked
from . import runner, sources
from ..client import StreamError
from ..intake import check

PREFIX = 'QUALITY_HUB_AWS_'
LIMIT = 4 * 1024 * 1024
COLUMNS = {
    'jobs': 'video,source,status,tries,due,rev,note,held,edited',
    'outputs': 'id,video,category,state,checks,created,start_ms,end_ms',
    'page': 'id,cursor',
}
LAUNCH = 30 * 60
RUN = 2 * 3600


def env(field, pattern, fallback=''):
    value = os.environ.get(PREFIX + field, fallback)
    check(re.fullmatch(pattern, value), 'check_' + field.lower())
    return value


def enabled():
    return os.environ.get(PREFIX + 'ENABLED') == 'true'


def runtime():
    # Accident guard only. IAM permissions and S3 conditions enforce access.
    check(enabled(), 'server_disabled')
    ecs = os.getenv('AWS_EXECUTION_ENV')=='AWS_ECS_FARGATE' and os.getenv('ECS_CONTAINER_METADATA_URI_V4')
    # An independently scheduled function can wake the lightweight control
    # path while coach-jobs sleeps. Never allow a model worker in this runtime.
    external = (os.getenv(PREFIX+'EXTERNAL_TICKS')=='true' and
                os.getenv(PREFIX+'ROLE') in ('dispatcher','receipts') and
                os.getenv('AWS_LAMBDA_FUNCTION_NAME') and os.getenv('AWS_LAMBDA_RUNTIME_API'))
    check(os.name=='posix' and (ecs or external) and
          os.getenv('AWS_REGION')==env('REGION','[a-z]{2}-[a-z]+-[0-9]'), 'expected_aws_runtime')


def role(name):
    runtime()
    check(env('ROLE', 'dispatcher|worker|receipts') == name, 'wrong_server_role')
    check(not getattr(settings, 'INTEGRATIONS_TEST_MODE', True), 'integration_test_mode')


def scope():
    return dict(
        target=env('TARGET', r'br-[a-z0-9-]+/[A-Za-z0-9_]+|loopback/qh_foundation_test'),
        collection=str(UUID(env('COLLECTION', '[a-f0-9-]{36}'))),
        coach=env('COACH', r'[^\x00-\x1f]{1,120}').strip(),
        mode=env('MODE', 'preview|deliver', 'preview'),
    )


def identity(cfg):
    return runner.token([cfg, runner.ai.SHA, runner.clips.PROMPT, '822010'])


def client(name):
    import boto3
    from botocore.config import Config
    config = Config(connect_timeout=3, read_timeout=10,
                    retries={'mode': 'standard', 'total_max_attempts': 2},
                    ignore_configured_endpoint_urls=True)
    return boto3.Session(region_name=env('REGION', '[a-z]{2}-[a-z]+-[0-9]')).client(name, config=config)


class Store:
    def __init__(self, cfg):
        account = env('ACCOUNT', '[0-9]{12}')
        key = runner.token([cfg['target'], cfg['collection'], cfg['mode']])
        self.args = dict(Bucket=env('BUCKET', '[a-z0-9][a-z0-9-]{1,61}[a-z0-9]'),
                         Key=f'quality-hub/automation/v1/{key}.json', ExpectedBucketOwner=account)
        self.s3 = client('s3')

    def read(self):
        response = self.s3.get_object(**self.args)
        with closing(response['Body']) as stream:
            raw = stream.read(LIMIT+1)
        check(len(raw) <= LIMIT, 'state_too_large')
        return json.loads(raw), response['ETag']

    def save(self, data, etag):
        # Every transition has a distinct revision, including pause and resume.
        data['revision'] = uuid4().hex
        raw = json.dumps(data, allow_nan=False, separators=(',', ':')).encode()
        check(len(raw) <= LIMIT, 'state_too_large')
        match = {'IfMatch':etag} if etag else {'IfNoneMatch':'*'}
        return self.s3.put_object(**self.args, **match, Body=raw,
             ContentType='application/json')['ETag']


def create(authorize=False):
    role('worker')
    cfg = scope()
    check(bool(authorize) == (cfg['mode']=='deliver'), 'explicit_mode_approval_required')
    runner.prerequisites()
    # Use database time. Do not auto-enrol recordings from before provisioning.
    with TemporaryDirectory() as tmp:
        doc = runner.init(Path(tmp)/'config.json', cfg['target'], cfg['collection'], cfg['coach'], authorize)
        runner.load(Path(tmp)/'config.json')
        sources.list_ready(doc, '')
    state = dict(version=1, scope=identity(cfg), since=doc['since'], binding=doc['binding'],
                 paused=False, claim=None, launches=[], jobs=[], outputs=[], page=[[1,'']])
    Store(cfg).save(state, None)
    return {'state':'initialised','mode':cfg['mode'],'since':doc['since']}


def read():
    cfg = scope()
    store = Store(cfg)
    state, etag = store.read()
    check(state['version']==1 and state['scope']==identity(cfg) and
          datetime.fromisoformat(state['since']).tzinfo and cfg['coach'], 'scope_mismatch')
    return store, state, etag, dict(cfg, version=1, since=state['since'], binding=state['binding'])


def write_rows(state, db):
    for name, fields in COLUMNS.items():
        state[name] = [list(row) for row in db.execute(f'SELECT {fields} FROM {name} ORDER BY rowid')]


@contextmanager
def workspace(state, cfg):
    # Only numeric metadata, opaque identifiers and controlled status codes are
    # persisted. The scratch database and media are private to this invocation.
    with TemporaryDirectory(prefix='qh-job-') as tmp:
        path = Path(tmp)/'scope.json'
        path.write_text(json.dumps(cfg), encoding='utf-8')
        with closing(runner.ledger(path.parent)) as db:
            db.execute('BEGIN')
            for name, fields in COLUMNS.items():
                db.execute('DELETE FROM '+name)
                params = ','.join('?' for _ in fields.split(','))
                db.executemany(f'INSERT INTO {name} ({fields}) VALUES ({params})',state[name])
            db.commit()
            check(db.execute('SELECT COUNT(*) FROM page WHERE id=1').fetchone()[0]==1, 'invalid_page')
            yield db, path


def status():
    if not enabled():
        return {'state':'disabled'}
    runtime()
    _, state, _, cfg = read()
    with workspace(state, cfg) as (db, _):
        report = runner.summary(db)
    # No transcripts, learner names, links, tokens, clip ids or coach names in logs.
    return dict(mode=cfg['mode'], since=cfg['since'], paused=state['paused'],
                active=(state['claim'] or {}).get('phase'), jobs=report['jobs'],
                receipt_busy=state.get('receipt_until',0)>time(),
                outputs=report['outputs'], recent=[{k:v for k,v in r.items() if k!='id'} for r in report['recent']],
                launches_24h=sum(t>time()-86400 for t in state['launches']))


def set_pause(value):
    role('dispatcher')
    store, state, etag, _ = read()
    if value != state['paused']:
        state['paused'] = value
        store.save(state, etag)
    return {'paused':value}


def launch_spec(nonce):
    region = env('REGION', '[a-z]{2}-[a-z]+-[0-9]')
    account = env('ACCOUNT', '[0-9]{12}')
    arn = f'arn:aws:ecs:{region}:{account}:'
    task = env('TASK', re.escape(arn) + r'task-definition/[a-zA-Z0-9_-]*quality-hub[a-zA-Z0-9_-]*:[1-9][0-9]*')
    subnets = env('SUBNETS', r'subnet-[a-f0-9]{8,17}(,subnet-[a-f0-9]{8,17}){0,15}').split(',')
    group = env('SECURITY_GROUP', 'sg-[a-f0-9]{8,17}')
    # Only a random single-use nonce crosses the control plane. The task
    # definition supplies the image and secrets. Never pass caller commands.
    command = ['timeout','--kill-after=30s','90m','python','manage.py',
               'quality_server','work','--nonce',nonce]
    return dict(cluster=env('CLUSTER', re.escape(arn)+r'cluster/[A-Za-z0-9_-]+'),
                taskDefinition=task, launchType='FARGATE', count=1,
                clientToken=nonce, startedBy='quality-hub', enableExecuteCommand=False,
                overrides=dict(containerOverrides=[dict(name='quality-hub',command=command)]),
                networkConfiguration=dict(awsvpcConfiguration=dict(
                    subnets=subnets,securityGroups=[group],assignPublicIp='DISABLED')))


def get_job(db, video):
    row = db.execute('SELECT * FROM jobs WHERE video=?',(video,)).fetchone()
    check(row is not None, 'invalid_claim')
    return row


def tick():
    role('dispatcher')
    store, state, etag, cfg = read()
    if state['paused']:
        return {'state':'paused'}
    now = int(time())
    claim = state['claim']
    if (claim and claim['until'] > now) or state.get('receipt_until',0)>now:
        return {'state':'busy'}
    with workspace(state, cfg) as (db, _):
        if claim:
            # An expired worker can have reached Bunny. Never recreate media on uncertainty.
            job = get_job(db, claim['video'])
            uncertain = job['status']=='sending'
            if uncertain or job['status'] in ('waiting','retry') and claim['phase']!='receipts':
                runner.retry(db, job, 'interrupted_send' if uncertain else 'claim_expired', uncertain)
            state['claim'] = None
        recent = [t for t in state['launches'] if t>now-86400]
        maximum = int(env('MAX_RUNS_24H','[1-3]','3'))
        if len(recent) >= maximum:
            if claim:
                write_rows(state, db)
                store.save(state, etag)
            return {'state':'daily_limit'}
        old_page = state['page']
        old_jobs = state['jobs']
        runner.discover(db,cfg)
        job = db.execute("""SELECT * FROM jobs WHERE status IN ('waiting','retry')
                          AND due<=? ORDER BY rowid LIMIT 1""",(now,)).fetchone()
        if job is not None:
            # Recheck playback, transcript and recording before spending Fargate time.
            # No Graph/Stream request and no model load in this process.
            try:
                src = sources.get(cfg, job['source'], job['video'])
                check(not job['rev'] or src['rev']==job['rev'], 'changed_source')
                graph = src['graph']
                check(all(isinstance(graph[k],str) and re.fullmatch('[a-zA-Z0-9_!$=.-]{1,512}',graph[k])
                          and graph[k] not in ('.','..') for k in ('drive','item'))
                      and isinstance(graph['version'],str) and 0<len(graph['version'])<=1024, 'graph_source')
                # Check attribution/timestamps locally before the task is requested.
                sources.roles(src, cfg['coach'])
            except (StreamError, runner.ai.Refuse, Blocked, ValueError, LookupError, TypeError, ArithmeticError) as e:
                hard = str(e) in ('changed_source','speaker_ambiguity','clock_mismatch')
                runner.retry(db, job, str(e) if hard else 'not_ready', hard)
                job = None
            else:
                db.execute('UPDATE jobs SET rev=? WHERE video=?',(src['rev'],job['video']))
        write_rows(state,db)
        if job is None:
            if claim or old_jobs!=state['jobs'] or old_page!=state['page']:
                store.save(state,etag)
            return {'state':'idle'}
        nonce = uuid4().hex
        params = launch_spec(nonce)
        state['launches'] = recent+[now]
        state['claim'] = dict(nonce=nonce, video=job['video'], phase='queued', until=now+LAUNCH)
        # Losing a simultaneous conditional write prevents the ECS call entirely.
        store.save(state,etag)
    connections.close_all()
    result = client('ecs').run_task(**params)
    check(not result.get('failures') and len(result.get('tasks',[]))==1, 'launch_uncertain')
    return {'state':'requested'}


def work(nonce):
    role('worker')
    check(re.fullmatch('[a-f0-9]{32}',nonce or ''), 'nonce_required')
    store, state, etag, cfg = read()
    claim = state['claim']
    if (not claim or state['paused'] or claim['phase']!='queued' or
        claim['nonce']!=nonce or claim['until']<=time()):
        return {'state':'stale_or_paused'}
    with workspace(state, cfg) as (db, path):
        runner.guard(path,cfg)
        job = get_job(db, claim['video'])
        check(job['status'] in ('waiting','retry'),'invalid_job_state')
        claim.update(phase='working', until=int(time())+RUN)
        etag = store.save(state, etag)

        def checkpoint(writing):
            nonlocal etag
            check(claim['until']>time()+60, 'lease_expiring')
            if writing:
                # Persist 'sending' BEFORE any external submission. This includes
                # previous confirmed receipts if preparing a second clip.
                write_rows(state, db)
                etag = store.save(state, etag)
            else:
                latest, current = store.read()
                check(current==etag and not latest['paused'], 'state_changed')

        try:
            runner.prerequisites()
            checkpoint(False)
            runner.process(db,path.parent,path,cfg,job,checkpoint=checkpoint)
        except Exception as exc:
            code = str(exc) if isinstance(exc,(StreamError,runner.ai.Refuse,runner.graph_media.GraphError)) else 'process_failed'
            if not re.fullmatch('[a-zA-Z0-9_]{1,65}', code):
                code = 'process_failed'
            uncertain = db.execute('SELECT status FROM jobs WHERE video=?',(job['video'],)).fetchone()[0]=='sending'
            runner.retry(db,job,code,uncertain or code in (
                'changed_source','speaker_ambiguity','clock_mismatch','graph_revision_mismatch'))
        if cfg['mode']=='preview':
            # The rendered files are ephemeral. Retain only counts, categories and timing.
            db.execute("UPDATE outputs SET state='preview_checked' WHERE state='preview'")
        claim['phase'] = 'receipts'
        write_rows(state, db)
        etag = store.save(state, etag)
        if cfg['mode']=='deliver':
            # Check receipts during the existing invocation, never launch another
            # inference task just to wait for an encoder.
            # Use one immediate check when the independent receipt job is
            # provisioned, leaving late encodes to its dedicated GET-only role.
            delays = (0,) if os.getenv(PREFIX+'RECEIPTS_ENABLED')=='true' else (0, 5, 10, 15, 30)
            for delay in delays:
                if not db.execute("SELECT 1 FROM outputs WHERE state='processing' LIMIT 1").fetchone():
                    break
                if delay:
                    sleep(delay)
                checkpoint(False)
                runner.poll(db,path,cfg)
                write_rows(state, db)
                etag = store.save(state,etag)
        state['claim'] = None
        store.save(state,etag)
        report = runner.summary(db)
        return {'state':'finished','jobs':report['jobs'],'outputs':report['outputs']}
