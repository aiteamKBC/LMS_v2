"""Owner-approved synthetic acceptance using copied persisted pilot vectors.

Creates a labelled disposable PostgreSQL container only. No shared database
connection is permitted. --live permits only OpenAI question embeddings and
bounded answer generation from verified approved excerpts; it never indexes.
"""
import argparse
from decimal import Decimal
from contextlib import ExitStack
import importlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import statistics
import sys
import time
import uuid
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend'),str(ROOT/'backend/tmp/hybrid-rag-tools')]
from test_studio_knowledge_postgres import docker,IMAGE
PRIVATE=ROOT/'backend/tmp/hybrid-rag-audit'
OUT=ROOT/'docs/frontend-features/studio-ai/hybrid-rag'
QUESTIONS=[
 ('COMP-20261004235918652DY7RV5','How should the project team manage stakeholder engagement when stakeholders disagree?'),
 ('COMP-20261004235918652XULUPJ','How can the team check whether a communication was understood?'),
 ('COMP-20261004235918653TS4BKI','How do listening and facilitation help resolve stakeholder conflict?'),
 ('COMP-20261004235918653T83XKJ','How should management reports and dashboards be tailored to their audience?'),
 ('COMP-20261004235918653A4NL1X','How should recommendations connect to benefits and strategic alignment?'),
 ('COMP-2026100423591865335783Y','What engagement problems does The Room Divided case illustrate?'),
]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live',action='store_true')
    parser.add_argument('--budget-usd',type=Decimal,help='Explicitly approved paid-call cap; required with --live (maximum 0.75 USD)')
    parser.add_argument('--optimization',action='store_true',help='No-paid-call final retrieval comparison and scale measurements')
    parser.add_argument('--skip-scale',action='store_true',help='Run the optimization pilot comparison without repeating synthetic index construction')
    parser.add_argument('--report-name',help='Local JSON report basename; preserves prior acceptance evidence')
    args=parser.parse_args()
    if args.report_name and not re.fullmatch(r'[a-z0-9-]+\.json',args.report_name):
        parser.error('--report-name must be a simple JSON basename.')
    if args.optimization and args.live:
        parser.error('Optimization benchmarks forbid paid calls.')
    if args.live and (args.budget_usd is None or not 0 < args.budget_usd <= Decimal('0.75')):
        parser.error('--live requires an explicitly approved --budget-usd between 0 and 0.75.')
    capsule=json.loads((PRIVATE/'persisted-pilot-capsule.json').read_text(encoding='utf-8'))
    assert len(capsule['index']['embeddings'])==103
    values=dict(os.environ)
    for line in (ROOT/'backend/.env').read_text().splitlines():
        if line.strip() and not line.lstrip().startswith('#') and '=' in line:
            k,v=line.split('=',1);values.setdefault(k.strip(),v.strip().strip('"').strip("'"))
    assert values.get('STUDIO_AI_MODEL')=='gpt-5.4-mini'
    if args.live: assert values.get('STUDIO_AI_API_KEY')
    nonce=uuid.uuid4().hex
    name,database='lms-studio-rag-'+nonce[:12],'studio_rag_'+nonce[:12]
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0));port=listener.getsockname()[1]
    docker('image','inspect',IMAGE)
    started=False
    try:
        docker('run','--detach','--rm','--name',name,'--label','lms.studio.disposable='+nonce,
            '--publish',f'127.0.0.1:{port}:5432','--env','POSTGRES_HOST_AUTH_METHOD=trust','--env','POSTGRES_DB='+database,IMAGE)
        started=True
        details=json.loads(docker('inspect',name))[0]
        assert details['Config']['Labels']['lms.studio.disposable']==nonce
        assert docker('port',name,'5432/tcp')==f'127.0.0.1:{port}'
        assert not any(m['Type']=='bind' for m in details['Mounts'])
        import psycopg
        params=dict(host='127.0.0.1',port=port,user='postgres',dbname=database,connect_timeout=5)
        deadline=time.monotonic()+45
        while True:
            try:
                with psycopg.connect(**params,autocommit=True) as db:
                    assert db.execute("SELECT current_database(),current_setting('neon.branch_id',true)").fetchone()==(database,None)
                    assert db.execute("SELECT count(*) FROM pg_namespace WHERE nspname IN ('curriculum','Learner','studio_knowledge')").fetchone()[0]==0
                    db.execute('CREATE EXTENSION vector')
                break
            except psycopg.OperationalError:
                if time.monotonic()>deadline:raise
                time.sleep(.5)
        from django.apps import AppConfig
        from django.conf import settings
        app_names=['quiz_api','coach_api','learner_api','audit_api','manual_audit_api','curriculum_api','engagement_api',
            'enrolment_api','progress_reviews_api','knowledge_base','mobile_comms','studio_community','integrations','read_models','mcp_api','login','qms_api']
        config=dict(ENGINE='django.db.backends.postgresql',HOST='127.0.0.1',PORT=port,USER='postgres',NAME=database)
        settings.configure(SECRET_KEY=secrets.token_hex(32),USE_TZ=True,DEFAULT_AUTO_FIELD='django.db.models.BigAutoField',
            INSTALLED_APPS=['django.contrib.admin.apps.SimpleAdminConfig','django.contrib.auth','django.contrib.contenttypes','django.contrib.sessions']+
                [AppConfig(app,importlib.import_module(app)) for app in app_names]+['studio_knowledge_index.apps.StudioKnowledgeIndexConfig'],
            DATABASES={'default':config,'enrolment':dict(config)},DATABASE_ROUTERS=['learner_api.routers.EnrolmentRouter'],
            CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}},
            STUDIO_KNOWLEDGE_MODE='legacy',STUDIO_KNOWLEDGE_NAMESPACE='neon-development:br-raspy-sky-abvs8lq9',
            STUDIO_KNOWLEDGE_ALLOW_PAID=args.live,STUDIO_AI_CONTENT_PROVIDER_ENABLED=True,
            STUDIO_AI_API_KEY=values.get('STUDIO_AI_API_KEY'),
            STUDIO_KNOWLEDGE_QUERY_PROFILE=capsule['index']['embedding_profiles'][0]['id'])
        original_connect=psycopg.connect
        def database_guard(*a,**kw):
            assert not a and kw.get('host')=='127.0.0.1' and int(kw.get('port'))==port and kw.get('dbname')==database
            return original_connect(**kw)
        api_ips={item[4][0] for item in socket.getaddrinfo('api.openai.com',443)} if args.live else set()
        original_socket=socket.socket.connect
        def network_guard(sock,address):
            if isinstance(address,tuple) and (address[:2]==('127.0.0.1',port) or (args.live and address[1]==443 and address[0] in api_ips)):
                return original_socket(sock,address)
            raise AssertionError('Network outside disposable DB and approved OpenAI host')
        import httpx
        original_send=httpx.Client.send
        sent={'/v1/embeddings':0,'/v1/chat/completions':0}
        reserved_usd=Decimal(0)
        def http_guard(client,request,*a,**kw):
            nonlocal reserved_usd
            assert args.live and request.url.scheme=='https' and request.url.host=='api.openai.com'
            assert request.url.path in ('/v1/embeddings','/v1/chat/completions')
            sent[request.url.path]+=1
            assert sent[request.url.path] <= (18 if request.url.path=='/v1/embeddings' else 12), 'Live benchmark request budget'
            body=json.loads(request.content)
            if request.url.path=='/v1/embeddings':
                assert body['model']=='text-embedding-3-small'
                reserve=Decimal(sum(len(t.encode('utf-8')) for t in body['input']))*Decimal('0.02')/1000000
            else:
                assert body['model']=='gpt-5.4-mini' and body['max_completion_tokens']<=1200
                # Byte count bounds byte-token inputs; 256 reserves message framing.
                # Reserve full output capacity and never release reservations, even
                # after a timeout. No automatic retries are enabled by this runner.
                reserve=(Decimal(len(json.dumps(body['messages'],ensure_ascii=False).encode('utf-8'))+256)*Decimal('0.75')+
                         Decimal(body['max_completion_tokens'])*Decimal('4.50'))/1000000
            assert reserved_usd+reserve<=args.budget_usd,'Approved dollar budget exhausted before send'
            reserved_usd+=reserve
            return original_send(client,request,*a,**kw)
        with patch.object(psycopg,'connect',database_guard),patch.object(socket.socket,'connect',network_guard),patch.object(httpx.Client,'send',http_guard):
            import django
            django.setup()
            report=run(capsule,args.live,values)
            if args.optimization:
                from benchmark_studio_optimization import compare, scale
                report={'pilot_regression':report,'comparison':compare(capsule),'scalability':None if args.skip_scale else scale()}
            report['http_requests']=sent
            report['reserved_cost_upper_bound_usd']=str(reserved_usd)
            from django.db import connections
            connections.close_all()
        report['disposable_database']=database
        report['database_location']='local Docker; latency is not Neon or deployed HTTP latency'
        path=OUT/(args.report_name or ('optimization-local.json' if args.optimization else 'live-synthetic-benchmark.json' if args.live else 'synthetic-benchmark-preflight.json'))
        path.write_text(json.dumps(report,indent=2,default=str),encoding='utf-8')
        print(json.dumps({'result_file':str(path),'live':args.live,'authorization':report.get('authorization'),'summary':report.get('summary')},default=str),flush=True)
    finally:
        if started:
            details=json.loads(docker('inspect',name))[0]
            assert details['Config']['Labels']['lms.studio.disposable']==nonce
            docker('rm','--force',name)
            print('Removed verified disposable synthetic acceptance container.',flush=True)


def run(capsule,live,values):
    from django.db import connections,connection,transaction
    from learner_api.studio_ai.knowledge.tests_postgres import install
    from learner_api.studio_ai.knowledge.store import Store
    from learner_api.studio_ai.knowledge.text import normalize
    from learner_api.studio_ai.knowledge.integration import HybridRetriever
    from learner_api.studio_ai.knowledge.provider import OpenAIEmbeddings
    from learner_api.studio_ai.retrieval import Retriever
    from learner_api.studio_ai.tools import AuthorizedTools
    from learner_api.studio_ai.context import authorize
    from learner_api.studio_ai.agent import Turn
    from learner_api.studio_ai import sources
    from learner_api import canonical_learning
    from login.models import LoginAccount
    from login.security import hash_password,verify_password
    from old_otjh.service import ServiceError
    from django.utils import timezone
    install();store=Store()
    def insert(table,row):
        columns=store.rows("SELECT column_name,data_type FROM information_schema.columns WHERE table_schema=%s AND table_name=%s",table.split('.'))
        types={c['column_name']:c['data_type'] for c in columns}
        names=list(row)
        value=[json.dumps(row[k]) if types[k] in ('json','jsonb') else row[k] for k in names]
        placeholders=[('%s::jsonb' if types[k]=='jsonb' else '%s') for k in names]
        store.rows('INSERT INTO '+table+'('+','.join('"'+k+'"' for k in names)+') VALUES('+','.join(placeholders)+')',value)
    for key,table in [('module','curriculum.modules'),('week','curriculum.weeks'),('points','curriculum.web_week_points')]:insert(table,capsule[key])
    for row in capsule['components']:insert('curriculum.components',row)
    for table,data in capsule['index'].items():
        for row in data:insert('studio_knowledge.'+table,row)
    profile_id=capsule['index']['embedding_profiles'][0]['id']
    store.rows("UPDATE studio_knowledge.embedding_profiles SET state='active' WHERE id=%s",[profile_id])
    assert store.one('SELECT count(*) AS n FROM studio_knowledge.embeddings')['n']==103
    assert store.one('''SELECT count(*) AS n FROM studio_knowledge.source_associations WHERE
        indexed_revision_sha256 IS DISTINCT FROM studio_knowledge.source_revision(module_id,week_id,component_id)''')['n']==0
    store.rows('''CREATE SCHEMA login; CREATE SCHEMA enrolment;
      CREATE TABLE enrolment."Created_users"(id bigint PRIMARY KEY,"Email" text,aptem_id text);
      CREATE TABLE curriculum.programmes(programme_id text PRIMARY KEY,name text);
      CREATE TABLE "Learner".learners(id bigint PRIMARY KEY,enrolment_id bigint,aptem_id text,programme_id text,
        full_name text,email text,start_date date,end_date date,learner_type text,coach_name text,coach_email text,
        planned_hours numeric,learner_start_date date,learner_end_date date);
      CREATE TABLE "Learner".progress_transfer_requests(enrolment_id bigint);
      INSERT INTO curriculum.programmes VALUES('SYNTHETIC','Synthetic acceptance');
      INSERT INTO enrolment."Created_users" VALUES(900000001,'pilot@example.test',''),(900000002,'other@example.test','');
      INSERT INTO "Learner".learners(id,enrolment_id,programme_id,full_name,email,learner_type)
        VALUES(800000001,900000001,'SYNTHETIC','Synthetic pilot','pilot@example.test','commercial'),
          (800000002,900000002,'SYNTHETIC','Synthetic other','other@example.test','commercial');''')
    with connection.schema_editor() as editor:editor.create_model(LoginAccount)
    password=secrets.token_urlsafe(32)
    account=LoginAccount.objects.using('default').create(id=700000001,subject_type='learner',subject_id=900000001,
        email='pilot@example.test',display_name='Synthetic pilot',role='learner',is_active=True,
        password_hash=hash_password(password),password_set_at=timezone.now())
    other=LoginAccount.objects.using('default').create(id=700000002,subject_type='learner',subject_id=900000002,
        email='other@example.test',display_name='Synthetic other',role='learner',is_active=True,password_hash=hash_password(secrets.token_urlsafe(32)))
    account=LoginAccount.objects.using('default').get(pk=account.pk,is_active=True)
    assert verify_password(password,account.password_hash) and not verify_password('wrong',account.password_hash)
    del password
    module,week=capsule['module']['module_catalogue_id'],capsule['week']['id']
    store.rows('INSERT INTO "Learner".learner_training_plan_modules VALUES(1,800000001,%s)',[module])
    store.rows('INSERT INTO "Learner".learner_training_plan_weeks VALUES(1,1,%s)',[week])
    for i,c in enumerate(capsule['components'],1):
        store.rows('INSERT INTO "Learner".learner_training_plan_components VALUES(%s,1,%s)',[i,c['id']])
    activities=[dict(id=c['id'],type=c['type'],title=c['title'],status='not_started',available=True,isQuiz=False,
        required=False,pointNumber=None,tutorConversation=False,readingComponentIds=[]) for c in capsule['components']]
    context=dict(moduleId=module,moduleTitle=capsule['module']['title'],weekId='slot:'+module+':16',
        weekTitle=capsule['week']['title'],weekNumber=16,_physicalWeekId=week,activeActivityId=None,
        learningPoints=[],activities=activities,_weekContent=[('Introduction',capsule['week']['summary'])])
    assert canonical_learning.require_profile(account.subject_id)['id']==800000001
    authorize(account,'commercial',account.subject_id)
    report={'scope':'Synthetic service-level acceptance; no shared learner identities or assignments',
        'authorization':{},'persisted_document_embeddings':103,'queries':[],'query_embedding_calls':[],'live':live,
        'limitations':['Not deployed HTTP/session authentication or browser acceptance','No shared-Neon learner-query latency claim',
            'Synthetic selected-week context is built from stored local assignments; full dashboard context projection is not exercised']}
    def checkpoint():
        path=PRIVATE/('synthetic-benchmark-live-progress.json' if live else 'synthetic-benchmark-dry-progress.json')
        path.write_text(json.dumps(report,indent=2,default=str),encoding='utf-8')
    original_embed=OpenAIEmbeddings.embed
    def query_embed(provider,texts):
        assert live and len(texts)==1 and texts[0] in {q for _,q in QUESTIONS},'Only approved question embedding is permitted'
        assert len(report['query_embedding_calls'])<18
        call={'status':'started'};report['query_embedding_calls'].append(call);checkpoint()
        start=time.perf_counter()
        try: vectors,billed=original_embed(provider,texts)
        except Exception as exc:
            call.update(status='failed',error_type=type(exc).__name__);checkpoint();raise
        call.update(status='success',tokens=billed,elapsed_ms=(time.perf_counter()-start)*1000);checkpoint()
        return vectors,billed
    flat=lambda t:' '.join(t.split())
    approved=json.loads((OUT/'pilot-candidate-manifest.json').read_text(encoding='utf-8'))
    by_id={c['id']:c for c in capsule['components']}
    approved_texts={}
    for s in approved['sources']:
        if s['component_id']:
            c=by_id[s['component_id']]
            raw=c['description'] if s['locator']=='description' else c['settings_json'][s['locator']]
        elif s['locator']=='summary':raw=capsule['week']['summary']
        else:
            points=json.loads(capsule['points']['points_json']) if isinstance(capsule['points']['points_json'],str) else capsule['points']['points_json']
            raw=next(p['title'] for p in points if 'point:'+p['id']==s['locator'])
        approved_texts.setdefault(s['component_id'],[]).append(flat(normalize(raw,html=True)))
    def validate(answer):
        for source in answer['sources']:
            assert source['moduleId']==module and source['physicalWeekId']==week
            assert flat(source['excerpt']) and any(flat(source['excerpt']) in body for body in approved_texts.get(source['componentId'],[])), 'Citation excerpt outside approved source'
    before=store.rows('SELECT chunk_text_id,input_sha256,vector::text,created_at FROM studio_knowledge.embeddings ORDER BY chunk_text_id')
    with ExitStack() as stack:
        stack.enter_context(patch.object(OpenAIEmbeddings,'embed',query_embed))
        blocked_operations={}
        def forbid_document_operation(target):
            blocked_operations[target]=0
            def forbidden(*args,**kwargs):
                blocked_operations[target]+=1
                raise AssertionError('No document extraction/indexing during questions')
            return forbidden
        for target in ('learner_api.studio_ai.knowledge.indexing.Indexer.build',
                       'learner_api.studio_ai.knowledge.indexing.Indexer.embed',
                       'learner_api.studio_ai.knowledge.extraction.extract',
                       'learner_api.studio_ai.knowledge.extraction.NativeFiles.read',
                       'learner_api.studio_ai.sources.read_upload',
                       'learner_api.studio_ai.sources.document_sections'):
            stack.enter_context(patch(target,side_effect=forbid_document_operation(target)))
        for name,a,pk in [('anonymous',None,900000001),('cross_learner',other,900000001)]:
            try:HybridRetriever(AuthorizedTools(a,'commercial',pk,context)).search(QUESTIONS[0][1])
            except ServiceError:report['authorization'][name]='denied'
            else:raise AssertionError('Unauthorized account accepted')
        blocked=HybridRetriever(AuthorizedTools(other,'commercial',other.subject_id,context)).search(QUESTIONS[0][1])
        assert not blocked['sources'] and not report['query_embedding_calls']
        report['authorization']['unassigned_learner']='zero sources and zero provider calls'
        wrong={**context,'_physicalWeekId':'UNASSIGNED-WEEK'}
        assert not HybridRetriever(AuthorizedTools(account,'commercial',account.subject_id,wrong)).search(QUESTIONS[0][1])['sources']
        report['authorization']['wrong_selected_week']='zero sources and zero provider calls'
        stale_component = next(s['component_id'] for s in approved['sources'] if s['component_id'])
        with transaction.atomic(using='enrolment'):
            store.rows("UPDATE curriculum.components SET description=description||' Synthetic stale revision' WHERE id=%s",[stale_component])
            stale=HybridRetriever(AuthorizedTools(account,'commercial',account.subject_id,context)).search(QUESTIONS[0][1],component_id=stale_component)
            assert not stale['sources'] and not report['query_embedding_calls']
            transaction.set_rollback(True,using='enrolment')
        report['authorization']['stale_source']='zero sources and zero provider calls; synthetic edit rolled back'
        from learner_api.studio_ai.routing import prepare
        platform=prepare(AuthorizedTools(account,'commercial',account.subject_id,context),[{'role':'user','content':'How do I use Reading Room?'}])
        assert platform and not report['query_embedding_calls']
        report['platform_guidance_provider_calls']=0
        if live:
            from openai import OpenAI
            client=stack.enter_context(OpenAI(api_key=values['STUDIO_AI_API_KEY'],timeout=20,max_retries=0))
        # Protect every benchmark query against accidental database mutation.
        for alias in ('default','enrolment'):
            stack.enter_context(transaction.atomic(using=alias))
            with connections[alias].cursor() as cursor:cursor.execute('SET TRANSACTION READ ONLY')
        for cid,question in QUESTIONS:
            for lane,klass in [('legacy',Retriever),('hybrid',HybridRetriever)]:
                timings=[];query_counts=[];sql_times=[];answer=None
                blocked_before=dict(blocked_operations)
                for repeat in range(3 if live else 1):
                    tools=AuthorizedTools(account,'commercial',account.subject_id,context)
                    tools.retriever=klass(tools)
                    count=0;sql_ms=0
                    def counted(execute,sql,params,many,ctx):
                        nonlocal count,sql_ms
                        count+=1;start=time.perf_counter()
                        try:return execute(sql,params,many,ctx)
                        finally:sql_ms+=(time.perf_counter()-start)*1000
                    with connections['enrolment'].execute_wrapper(counted),connections['default'].execute_wrapper(counted):
                        start=time.perf_counter();answer=tools.retriever.search(question);elapsed=(time.perf_counter()-start)*1000
                    validate(answer)
                    assert answer['sources'],(lane,question,answer)
                    if live and lane=='hybrid':
                        assert not any('lexical_only' in gap for gap in answer.get('limitations',[])), 'Live semantic retrieval unavailable'
                    timings.append(elapsed);query_counts.append(count);sql_times.append(sql_ms)
                item={'lane':lane,'question':question,'expected_component':cid,
                    'expected_component_hit_at_4':cid in [s['componentId'] for s in answer['sources']],
                    'retrieval_ms':timings,'sql_counts':query_counts,'sql_ms':sql_times,
                    'sources':answer['sources'],'limitations':answer.get('limitations',[]),'citation_checks':'passed'}
                item['blocked_document_operation_attempts']={k:blocked_operations[k]-blocked_before[k] for k in blocked_operations}
                if lane=='hybrid':assert not any(item['blocked_document_operation_attempts'].values())
                report['queries'].append(item);checkpoint()
                tools.prepared_evidence={**answer,'sources':[{k:s.get(k) for k in ('id','title','reference','componentId','excerpt','contextComplete')} for s in answer['sources']]}
                turn=Turn(tools,[{'role':'user','content':question}])
                request=turn.request('gpt-5.4-mini',0)
                item['request_budget_preflight_tokens_estimate']=turn.input_bound
                if live:
                    item['generation_status']='started';checkpoint()
                    with client.chat.completions.create(**request) as stream:
                        for chunk in stream:
                            if getattr(chunk,'model',None):item['returned_model']=chunk.model
                            turn.filter_text(turn.chunk(chunk,{}))
                    turn.filter_text('',final=True)
                    done=turn.done()
                    assert done['metrics']['usageComplete']
                    assert '[unverified source]' not in turn.text
                    item.update(answer=turn.text,metrics=done['metrics'],generated_citations=done['sources'],
                        generation_status='complete',
                        first_response_including_retrieval_ms=elapsed+done['metrics']['firstTokenMs'],
                        total_including_retrieval_ms=elapsed+done['metrics']['completionMs'])
                checkpoint()
                print(json.dumps({'benchmark_lane':lane,'question':len(report['queries']),'retrieval_ms':round(statistics.median(timings),2),'sources':len(answer['sources'])}),flush=True)
        assert store.rows('SELECT chunk_text_id,input_sha256,vector::text,created_at FROM studio_knowledge.embeddings ORDER BY chunk_text_id')==before
        assert store.one('SELECT count(*) AS n FROM studio_knowledge.index_jobs')['n']==0
        report['document_embeddings_unchanged']=True
        report['document_extractions']=report['document_re_embedding_calls']=0
        report['blocked_document_operation_attempts']=blocked_operations
        report['limitations'].append('Legacy baseline is restricted to approved inline text; its upload-read attempts are blocked and reported as retrieval gaps')
    report['summary']={lane:{'expected_component_hits_at_4':sum(r['expected_component_hit_at_4'] for r in report['queries'] if r['lane']==lane),
        'questions':len(QUESTIONS),'median_retrieval_ms':statistics.median(t for r in report['queries'] if r['lane']==lane for t in r['retrieval_ms']),
        'sql_counts':sorted({n for r in report['queries'] if r['lane']==lane for n in r['sql_counts']})} for lane in ('legacy','hybrid')}
    return report


if __name__=='__main__':main()
