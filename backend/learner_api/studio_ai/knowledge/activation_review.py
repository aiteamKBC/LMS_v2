"""Explicit operator-only retrieval comparison after target/rights approval.

No writes, chat generation, document indexing, or result bodies are exported.
Question embeddings use the existing paid/content gates. Never called by HTTP.
"""
import json
import statistics
import time
from pathlib import Path
from django.db import connections, transaction
from login.models import LoginAccount
from ..context import resolve
from ..tools import AuthorizedTools
from ..retrieval import Retriever
from .integration import HybridRetriever
from .store import Store
from .config import namespace


def check_target(spec):
    for alias in ('default','enrolment'):
        with connections[alias].cursor() as cursor:
            cursor.execute("SELECT current_database(),current_setting('neon.branch_id',true)")
            if cursor.fetchone()!=(spec['database'],spec['branch_id']):
                raise ValueError('Review target mismatch')


def snapshot(manifest_path):
    spec=json.loads(Path(manifest_path).read_text(encoding='utf-8'));check_target(spec)
    row=Store().one('''WITH texts AS (
      SELECT DISTINCT t.id,t.token_count,t.text_sha256 FROM studio_knowledge.source_associations s
      JOIN studio_knowledge.documents d ON d.id=s.document_id
      JOIN studio_knowledge.chunk_occurrences o ON o.extraction_id=s.current_extraction_id
      JOIN studio_knowledge.chunk_texts t ON t.id=o.chunk_text_id
      WHERE d.environment_namespace=%s AND s.module_id=%s AND s.component_id=%s AND s.state='current'
        AND s.local_index_state='approved' AND s.external_processing_state='approved'
        AND s.indexed_revision_sha256=studio_knowledge.source_revision(s.module_id,s.week_id,s.component_id))
      SELECT count(*) AS chunks,coalesce(sum(t.token_count),0) AS tokens,count(e.chunk_text_id) AS embeddings,
        count(*) FILTER(WHERE e.input_sha256<>t.text_sha256 OR vector_dims(e.vector)<>e.dimensions) AS invalid,
        md5(string_agg(e.input_sha256::text||e.created_at::text||e.vector::text,',' ORDER BY t.id)) AS vector_signature
      FROM texts t LEFT JOIN studio_knowledge.embeddings e ON e.chunk_text_id=t.id AND e.profile_id=%s''',
      [namespace(),spec['selection']['moduleId'],spec['component_id'],spec['profile_id']])
    print(json.dumps(row,default=str));return row


def prove_reuse(manifest_path):
    """Reconcile/execute derived jobs, with a hard local guard against API calls."""
    from unittest.mock import patch
    from .indexing import Indexer
    spec=json.loads(Path(manifest_path).read_text(encoding='utf-8'));check_target(spec)
    before=snapshot(manifest_path)
    if not before['embeddings'] or before['chunks']!=before['embeddings'] or before['invalid']:
        raise ValueError('A complete valid pilot is required before proving reuse')
    module=spec['selection']['moduleId'];indexer=Indexer(modules=[module])
    p=indexer.store.one('SELECT * FROM studio_knowledge.embedding_profiles WHERE id=%s',[spec['profile_id']])
    with patch('learner_api.studio_ai.knowledge.provider.OpenAIEmbeddings.embed',side_effect=AssertionError('Unexpected re-embedding')) as provider:
        indexer.reconcile(module,p)
        for _ in range(100):
            outcome=indexer.run_one()
            if outcome is None:break
            if outcome!='complete':raise AssertionError('Reuse review job failed: '+outcome)
        else:raise AssertionError('Pilot queue exceeds the bounded review scope')
        provider.assert_not_called()
    after=snapshot(manifest_path)
    if after!=before:raise AssertionError('Persisted pilot embeddings changed')
    print(json.dumps({'re_embedding_calls':0,'persisted_embeddings_unchanged':True}))


def compare(manifest_path):
    spec=json.loads(Path(manifest_path).read_text(encoding='utf-8'))
    if not spec.get('component_id') or not 1<=len(spec['questions'])<=20 or not 1<=spec.get('repeats',3)<=10:
        raise ValueError('Explicit pilot component, 1–20 identical questions and 1–10 repeats required')
    check_target(spec)
    result={}
    with transaction.atomic(using='enrolment'):
        with connections['enrolment'].cursor() as cursor:cursor.execute('SET TRANSACTION READ ONLY')
        account=LoginAccount.objects.only('id','role','subject_id','is_active').get(pk=spec['account_id'],is_active=True)
        context=resolve(account,spec['kind'],spec['learner_id'],spec['selection'])
        for name,klass in [('legacy',Retriever),('hybrid',HybridRetriever)]:
            times=[];counts=[];evidence=[]
            for question in spec['questions']:
                for _ in range(spec.get('repeats',3)):
                    count=0
                    def counted(execute,sql,params,many,context):
                        nonlocal count
                        count+=1
                        return execute(sql,params,many,context)
                    tools=AuthorizedTools(account,spec['kind'],spec['learner_id'],context)
                    retriever=klass(tools)
                    with connections['enrolment'].execute_wrapper(counted):
                        started=time.perf_counter()
                        answer=retriever.search(question,component_id=spec['component_id'])
                        times.append((time.perf_counter()-started)*1000)
                    counts.append(count)
                    evidence.append(dict(question=question,status=answer['retrieval']['status'],limitations=answer.get('limitations',[]),
                        sources=[{k:s.get(k) for k in ('componentId','reference','moduleId','weekId')} for s in answer['sources']]))
            result[name]=dict(median_ms=statistics.median(times),max_ms=max(times),query_counts=counts,evidence=evidence)
    print(json.dumps(result,indent=2))
    return result
