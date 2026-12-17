"""No-network final comparison; called inside the verified disposable runner."""
from contextlib import ExitStack
import importlib.util
import json
import math
import os
from pathlib import Path
import random
import statistics
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'docs/frontend-features/studio-ai/hybrid-rag'
PRIVATE=ROOT/'backend/tmp/hybrid-rag-audit'

def summary(samples):
    ordered=sorted(samples)
    return {'p50_ms':round(statistics.median(ordered),3),'p95_ms':round(ordered[math.ceil(.95*len(ordered))-1],3),'samples':len(ordered)}

def baseline():
    # Immutable pre-edit code saved with git show; no checkout or worktree.
    def load(name):
        spec=importlib.util.spec_from_file_location('learner_api.studio_ai.knowledge.baseline_'+name,PRIVATE/('baseline_'+name+'.py'))
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        return module
    search=load('search');integration=load('integration')
    integration.retrieve=search.retrieve
    return integration.HybridRetriever

def compare(capsule, store=None, neon=False):
    from django.db import connections
    from django.test import override_settings
    from types import SimpleNamespace as NS
    from learner_api.studio_ai.knowledge.integration import HybridRetriever
    from learner_api.studio_ai.retrieval import Retriever
    from learner_api.studio_ai.tools import AuthorizedTools
    from learner_api.studio_ai.knowledge.text import tokens
    from benchmark_studio_pilot_disposable import QUESTIONS
    module,week=capsule['module']['module_catalogue_id'],capsule['week']['id']
    context=dict(moduleId=module,moduleTitle=capsule['module']['title'],weekId='slot:'+module+':16',weekTitle=capsule['week']['title'],
        weekNumber=16,_physicalWeekId=week,activeActivityId=None,learningPoints=[],
        activities=[dict(id=c['id'],title=c['title'],type=c['type'],available=True,isQuiz=False) for c in capsule['components']],
        _weekContent=[('Introduction',capsule['week']['summary'])])
    cases=[('direct',q,[cid]) for cid,q in QUESTIONS]+[
        ('paraphrase','How can a team tell if its message made sense to the recipients?',[QUESTIONS[1][0]]),
        ('multi_source','Compare how listening resolves conflict with how dashboards communicate to their audience.',[QUESTIONS[2][0],QUESTIONS[3][0]]),
        ('unsupported','What is the approved quantum teleportation safety protocol?',[]),
        ('acronym','PMO',[]),('acronym','RACI',[]),('acronym','PRAM',[])]
    result={'scope':'Same approved pilot, lexical-only comparison; mock/disabled query provider, no answer generation. Acronym questions are coverage probes; synthetic regression supplies known definitions.',
        'queries':[],'summary':{}}
    lanes=[('legacy',Retriever),('hybrid_before',baseline()),('hybrid_after',HybridRetriever)]
    if neon:lanes=lanes[1:]
    from learner_api.studio_ai import sources
    with ExitStack() as stack:
        stack.enter_context(override_settings(STUDIO_KNOWLEDGE_QUERY_PROFILE=''))
        if neon:
            stack.enter_context(patch('learner_api.canonical_learning.require_profile',return_value={'id':800000001,'learner_type':'commercial'}))
        for target in ('learner_api.studio_ai.knowledge.indexing.Indexer.build','learner_api.studio_ai.knowledge.indexing.Indexer.embed',
                'learner_api.studio_ai.knowledge.extraction.extract','learner_api.studio_ai.knowledge.extraction.NativeFiles.read'):
            stack.enter_context(patch(target,side_effect=AssertionError('Document work forbidden')))
        stack.enter_context(patch.object(sources,'read_upload',side_effect=AssertionError('Files outside approved inline comparison')))
        for category,question,expected in cases:
            for lane,klass in lanes:
                timings=[];counts=[];sql_times=[]
                for repeat in range(1+int(os.environ.get('STUDIO_BENCHMARK_REPEATS','10'))):
                    t=AuthorizedTools(NS(role='learner',subject_id=900000001),'commercial',900000001,context)
                    r=klass(t,store=store) if store is not None else klass(t)
                    statements=[]
                    def counted(execute,sql,params,many,ctx):
                        start=time.perf_counter()
                        try:return execute(sql,params,many,ctx)
                        finally:statements.append((time.perf_counter()-start)*1000)
                    with ExitStack() as measuring:
                        if store is None:
                            measuring.enter_context(connections['enrolment'].execute_wrapper(counted))
                        else:store.captures=[]
                        start=time.perf_counter();answer=r.search(question);elapsed=(time.perf_counter()-start)*1000
                    if repeat:
                        timings.append(elapsed)
                        measured=store.captures if store is not None else statements
                        counts.append(len(measured));sql_times.append(sum(measured))
                ids=[s['componentId'] for s in answer['sources']]
                item=dict(lane=lane,category=category,question=question,expected=expected,
                    expected_hits=sum(cid in ids for cid in expected),ranks=[ids.index(cid)+1 if cid in ids else None for cid in expected],
                    returned=len(ids),returned_components=ids,latency=summary(timings),sql=summary(sql_times),sql_counts=sorted(set(counts)),
                    samples_ms=timings,sql_samples_ms=sql_times,
                    context_tokens=sum(tokens(s['excerpt']) for s in answer['sources']),limitations=answer.get('limitations'))
                result['queries'].append(item)
        for lane,_ in lanes:
            rows=[r for r in result['queries'] if r['lane']==lane]
            result['summary'][lane]={'direct_recall':str(sum(r['expected_hits'] for r in rows if r['category']=='direct'))+'/6',
                'latency':summary([v for r in rows for v in r['samples_ms']]),
                'p50_of_question_p50_ms':statistics.median(r['latency']['p50_ms'] for r in rows),
                'sql_counts':sorted({n for r in rows for n in r['sql_counts']})}
    return result

def scale():
    """1536-dimensional synthetic exact/HNSW probe plus full authorized retrieval."""
    from django.conf import settings
    from django.db import connections
    from learner_api.studio_ai.knowledge.store import Store
    assert settings.DATABASES['enrolment']['NAME'].startswith('studio_rag_')
    store=Store();rng=random.Random(809)
    # Benchmark-only session settings prevent the default 64 MB build spill;
    # no application/deployment setting or shared index is changed.
    store.rows("SET maintenance_work_mem='512MB'; SET max_parallel_maintenance_workers=0; SET statement_timeout='300s'")
    store.rows('CREATE TEMP TABLE optimization_vectors(id integer PRIMARY KEY,embedding vector(1536))')
    output={'dimensions':1536,'seed':809,'maintenance_work_mem':'512MB','scope':'Synthetic random unit vectors; full set and selective authorization predicates. HNSW is experimental local TEMP index only, never installed on Neon. No model recall claim.','cases':[]}
    queries=[];previous=0
    for count in (103,1000,5000,14440,50000):
        store.rows('DROP INDEX IF EXISTS pg_temp.optimization_hnsw')
        with connections['enrolment'].connection.cursor().copy('COPY optimization_vectors(id,embedding) FROM STDIN') as copy:
            for number in range(previous+1,count+1):
                values=[rng.gauss(0,1) for _ in range(1536)]
                norm=math.sqrt(sum(v*v for v in values));value='['+','.join(format(v/norm,'.7g') for v in values)+']'
                copy.write_row((number,value))
                if len(queries)<10:queries.append(value)
        previous=count
        start=time.perf_counter()
        store.rows('CREATE INDEX optimization_hnsw ON optimization_vectors USING hnsw(embedding vector_cosine_ops)')
        build_ms=(time.perf_counter()-start)*1000
        store.rows('ANALYZE optimization_vectors')
        case={'chunks':count,'build_ms':round(build_ms,2),'modes':{}}
        for fraction in (1,10):
            exact=[]
            for mode in ('exact','hnsw'):
                times=[];recalls=[];used=[]
                for q in queries:
                    if mode=='exact':
                        sql='WITH allowed AS MATERIALIZED (SELECT * FROM optimization_vectors WHERE id %% %s=0) SELECT id FROM allowed ORDER BY embedding <=> %s::vector,id LIMIT 10'
                    else:
                        sql='SELECT id FROM optimization_vectors WHERE id %% %s=0 ORDER BY embedding <=> %s::vector LIMIT 10'
                    args=[fraction,q]
                    with store.atomic():
                        if mode=='hnsw':
                            store.rows("SET LOCAL hnsw.iterative_scan='strict_order'; SET LOCAL hnsw.ef_search=100; SET LOCAL enable_seqscan=off; SET LOCAL enable_sort=off")
                        start=time.perf_counter();rows=store.rows(sql,args);times.append((time.perf_counter()-start)*1000)
                        found={r['id'] for r in rows}
                        if mode=='exact':exact.append(found)
                        else:
                            recalls.append(len(found & exact[len(recalls)])/len(exact[len(recalls)]))
                            plan=store.one('EXPLAIN (FORMAT JSON) '+sql,args)['QUERY PLAN']
                            assert 'optimization_hnsw' in json.dumps(plan)
                        assert all(r['id']%fraction==0 for r in rows)
                        used.append(len(rows))
                case['modes'][f'{mode}_1_in_{fraction}']={**summary(times),'recall_at_10':statistics.mean(recalls) if recalls else 1,'returned_counts':used}
        output['cases'].append(case)
        (OUT/'optimization-scale-progress.json').write_text(json.dumps(output,indent=2),encoding='utf-8')
        print(json.dumps({'scale_chunks':count,'modes':case['modes']}),flush=True)
    return output

def retrieval_scale():
    """Worst-case selected scope contains the whole synthetic index, not just KNN."""
    from django.db import connections
    from django.test import override_settings
    from learner_api.studio_ai.knowledge.tests_postgres import STORE, reset, component, approve_all, drain, MockEmbeddings, tools
    from learner_api.studio_ai.knowledge.indexing import Indexer,profile
    from learner_api.studio_ai.knowledge.integration import HybridRetriever
    from learner_api.studio_ai.knowledge.text import digest,canonical,tokens
    output={'scope':'Worst-case ALL chunks in one authorized source/selected week. Synthetic 1536-dimensional embeddings, mocked query provider, current production exact hybrid SQL. No generation or network. Canonical owner resolver mocked (add its query in the full service).','cases':[]}
    for count in (103,1000,5000,14440,50000):
        reset();component(text='Project Management Office supports governance and coordination.')
        provider=MockEmbeddings();provider.dims=1536
        p=profile(STORE,provider='mock',model=provider.model,dimensions=1536,revision=provider.revision)
        STORE.rows("UPDATE studio_knowledge.embedding_profiles SET state='active' WHERE id=%s",[p['id']])
        indexer=Indexer();indexer.reconcile('M1');approve_all(indexer);indexer.enqueue('M1',p);assert drain(indexer,provider)==['complete']
        extraction=STORE.one('SELECT id FROM studio_knowledge.extractions')['id']
        payload=[]
        for i in range(1,count):
            body=('Project governance identifies stakeholders and responsibilities. '*25)+str(i)
            if i==count-1:body='Project Risk Analysis and Management provides a structured approach to uncertainty. '+body
            payload.append(dict(text=body,hash=digest(body).hex(),tokens=tokens(body),ordinal=i))
        # Insert bounded batches into this verified disposable database only.
        for start in range(0,len(payload),500):
            batch=canonical(payload[start:start+500])
            STORE.rows('''INSERT INTO studio_knowledge.chunk_texts(text_sha256,text,tokenizer_version,token_count)
                SELECT decode(x.hash,'hex'),x.text,'synthetic/cl100k',x.tokens FROM jsonb_to_recordset(%s::jsonb) x(text text,hash text,tokens integer)''',[batch])
            STORE.rows('''INSERT INTO studio_knowledge.chunk_occurrences(extraction_id,chunk_text_id,stable_occurrence_sha256,ordinal,locator_kind,section_path,char_start,char_end,reference_status)
                SELECT %s,t.id,sha256(convert_to(x.ordinal::text,'UTF8')),x.ordinal,'field','readingContent',0,length(t.text),'verified_section'
                FROM jsonb_to_recordset(%s::jsonb) x(hash text,ordinal integer) JOIN studio_knowledge.chunk_texts t ON t.text_sha256=decode(x.hash,'hex')''',[extraction,batch])
        STORE.rows('''INSERT INTO studio_knowledge.embeddings(chunk_text_id,profile_id,dimensions,input_sha256,vector,input_tokens)
            SELECT t.id,%s,1536,t.text_sha256,%s::vector,t.token_count FROM studio_knowledge.chunk_texts t
            WHERE NOT EXISTS(SELECT 1 FROM studio_knowledge.embeddings e WHERE e.chunk_text_id=t.id)''',[p['id'],json.dumps([0.,0.,0.,1.]+[0.]*1532)])
        for table in ('chunk_texts','chunk_occurrences','embeddings','source_associations'):STORE.rows('ANALYZE studio_knowledge.'+table)
        cases=[]
        for question in ('PRAM','governance'):
            samples=[];sql_counts=[];sql_times=[];emb_times=[]
            for repeat in range(6):
                calls=[]
                def counted(execute,sql,params,many,context):
                    start=time.perf_counter()
                    try:return execute(sql,params,many,context)
                    finally:calls.append((time.perf_counter()-start)*1000)
                with override_settings(STUDIO_KNOWLEDGE_QUERY_PROFILE=str(p['id'])),patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':'commercial'}),connections['enrolment'].execute_wrapper(counted):
                    retriever=HybridRetriever(tools(),provider_factory=lambda _:provider)
                    start=time.perf_counter();answer=retriever.search(question);elapsed=(time.perf_counter()-start)*1000
                    assert answer['sources'],answer
                    assert 'acronym_scan_limit' not in answer['limitations']
                if repeat:samples.append(elapsed);sql_counts.append(len(calls));sql_times.append(sum(calls));emb_times.append(answer['queryEmbeddingMs'])
            cases.append(dict(question=question,latency=summary(samples),sql=summary(sql_times),sql_counts=sorted(set(sql_counts)),mock_query_embedding=summary(emb_times)))
        output['cases'].append(dict(chunks=count,queries=cases))
        (OUT/'optimization-retrieval-scale.json').write_text(json.dumps(output,indent=2),encoding='utf-8')
        print(json.dumps(output['cases'][-1]),flush=True)
    return output
