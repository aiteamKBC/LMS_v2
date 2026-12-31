"""Synthetic query-plan evidence; callable only inside the disposable runner."""
import json
import statistics
import time
from pathlib import Path
from unittest.mock import patch
from django.conf import settings
from django.db import connections
from django.test import override_settings
from .tests_postgres import STORE, reset, component, approve_all, drain, tools, context, MockEmbeddings
from .indexing import Indexer, profile
from .integration import HybridRetriever
from .text import digest, tokens, canonical

OUT=Path(__file__).resolve().parents[4]/'docs/frontend-features/studio-ai/hybrid-rag'


def fixture(count):
    reset();component()
    provider=MockEmbeddings()
    p=profile(STORE,provider='mock',model=provider.model,dimensions=256,revision=provider.revision)
    STORE.rows("UPDATE studio_knowledge.embedding_profiles SET state='active' WHERE id=%s",[p['id']])
    indexer=Indexer();indexer.reconcile('M1');approve_all(indexer);indexer.enqueue('M1',p)
    assert drain(indexer,provider)==['complete']
    extraction=STORE.one('SELECT id FROM studio_knowledge.extractions')['id']
    # Additional synthetic chunks exercise the measured inventory's candidate sizes.
    # No real curriculum is loaded, and no expensive provider is constructed.
    payload=[]
    for number in range(1,count):
        text=('Residual risk controls and governance. '*45)+str(number)
        payload.append(dict(text=text,hash=digest(text).hex(),tokens=tokens(text),ordinal=number))
    STORE.rows('''INSERT INTO studio_knowledge.chunk_texts(text_sha256,text,tokenizer_version,token_count)
      SELECT decode(x.hash,'hex'),x.text,'synthetic/cl100k',x.tokens FROM jsonb_to_recordset(%s::jsonb) x(text text,hash text,tokens integer)''',[canonical(payload)])
    STORE.rows('''INSERT INTO studio_knowledge.chunk_occurrences(extraction_id,chunk_text_id,stable_occurrence_sha256,ordinal,locator_kind,section_path,char_start,char_end,reference_status)
      SELECT %s,t.id,sha256(convert_to(x.ordinal::text,'UTF8')),x.ordinal,'field','readingContent',0,length(t.text),'verified_section'
      FROM jsonb_to_recordset(%s::jsonb) x(hash text,ordinal integer) JOIN studio_knowledge.chunk_texts t ON t.text_sha256=decode(x.hash,'hex')''',[extraction,canonical(payload)])
    STORE.rows('''INSERT INTO studio_knowledge.embeddings(chunk_text_id,profile_id,dimensions,input_sha256,vector,input_tokens)
      SELECT t.id,%s,256,t.text_sha256,%s::vector,t.token_count FROM studio_knowledge.chunk_texts t
      WHERE NOT EXISTS(SELECT 1 FROM studio_knowledge.embeddings e WHERE e.chunk_text_id=t.id)''',[p['id'],json.dumps([1.0]+[0.0]*255)])
    for name in ('source_associations','documents','document_versions','extractions','chunk_occurrences','chunk_texts','embeddings','embedding_profiles'):
        STORE.rows('ANALYZE studio_knowledge.'+name)
    for name in ('curriculum.components','curriculum.weeks','curriculum.modules','"Learner".learner_training_plan_components','"Learner".learner_training_plan_weeks','"Learner".learner_training_plan_modules'):
        STORE.rows('ANALYZE '+name)
    return p,provider


def measure(klass,p,provider):
    samples=[];captures=[];calls=[];results=[]
    for attempt in range(8):
        statements=[]
        def record(execute,sql,params,many,context):
            start=time.perf_counter()
            result=execute(sql,params,many,context)
            statements.append((sql,params,(time.perf_counter()-start)*1000))
            return result
        retriever=klass(tools()) if klass.__name__=='Retriever' else klass(tools(),provider_factory=lambda _:provider)
        with override_settings(STUDIO_KNOWLEDGE_QUERY_PROFILE=str(p['id'])),patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':'commercial'}),connections['enrolment'].execute_wrapper(record):
            started=time.perf_counter();answer=retriever.search('residual risk');elapsed=(time.perf_counter()-started)*1000
        assert answer['sources'],answer
        if attempt:
            samples.append(elapsed);calls.append(len(statements))
        captures=statements
        results=[(r['componentId'],r['reference']) for r in answer['sources']]
    plans=[]
    for sql,params,client_ms in captures:
        plan=STORE.one('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) '+sql,params)['QUERY PLAN'][0]
        plans.append(dict(sql=sql,client_ms=client_ms,plan=plan))
    return dict(median_ms=statistics.median(samples),sample_max_ms=max(samples),query_counts=calls,citations=results,
        server_execution_sum_ms=sum(x['plan']['Execution Time'] for x in plans),
        server_planning_sum_ms=sum(x['plan']['Planning Time'] for x in plans),plans=plans)


def review(stage):
    assert settings.DATABASES['enrolment']['NAME'].startswith('studio_rag_')
    assert settings.STUDIO_KNOWLEDGE_ALLOW_PAID is False
    from ..retrieval import Retriever
    output={'stage':stage,'scope':'Synthetic plan diagnostic. Legacy has one canonical inline section; hybrid cardinality expansion is synthetic, not equal content. Tiny case is the equal-content comparison. No network/provider latency.', 'cases':{}}
    for count in (1,340,2210):
        p,provider=fixture(count)
        output['cases'][str(count)]={'legacy':measure(Retriever,p,provider),'hybrid':measure(HybridRetriever,p,provider)}
    (OUT/f'readiness-performance-{stage}.json').write_text(json.dumps(output,indent=2,default=str),encoding='utf-8')
    print(json.dumps({k:{mode:{x:y for x,y in v.items() if x!='plans'} for mode,v in case.items()} for k,case in output['cases'].items()},default=str))


def indexing_review():
    assert settings.DATABASES['enrolment']['NAME'].startswith('studio_rag_')
    reset();component();component('C3')
    provider=MockEmbeddings();p=profile(STORE,provider='mock',model=provider.model,dimensions=256,revision=provider.revision)
    indexer=Indexer();indexer.reconcile('M1');approve_all(indexer);indexer.enqueue('M1',p)
    output=[]
    for stage in ('first_unique_input','duplicate_association'):
        calls=0;before=len(provider.calls)
        def count(execute,sql,params,many,context):
            nonlocal calls
            calls+=1
            return execute(sql,params,many,context)
        with connections['enrolment'].execute_wrapper(count):
            started=time.perf_counter();outcome=indexer.run_one(provider);elapsed=(time.perf_counter()-started)*1000
        assert outcome=='complete'
        output.append(dict(stage=stage,sql_calls=calls,elapsed_ms=elapsed,embedding_batches=len(provider.calls)-before))
    (OUT/'readiness-indexing-timing.json').write_text(json.dumps(output,indent=2),encoding='utf-8')
    print(json.dumps(output))
