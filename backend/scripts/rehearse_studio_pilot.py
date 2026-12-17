"""Approved pilot text stays in the guarded local disposable database.

No learner records or external providers. Reuses the existing worker unchanged.
"""
import hashlib
import json
from pathlib import Path
from unittest.mock import patch
import sqlparse
from django.conf import settings
from django.db import connection
from django.test import override_settings
from learner_api.studio_ai.knowledge.tests_postgres import MockEmbeddings,drain
from learner_api.studio_ai.knowledge.indexing import Indexer,profile
from learner_api.studio_ai.knowledge.store import Store
from bind_studio_pilot_manifest import entries as bind_entries

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'docs/frontend-features/studio-ai/hybrid-rag'


def review():
    assert connection.settings_dict['NAME'].startswith('studio_rag_')
    assert not settings.STUDIO_KNOWLEDGE_ALLOW_PAID
    approved=json.loads((OUT/'pilot-candidate-manifest.json').read_text(encoding='utf-8'))
    assert approved['approved_sources']==47 and not approved['live_execution_authorized']
    data=json.loads((ROOT/'backend/tmp/hybrid-rag-audit/eligible-source-input.json').read_text(encoding='utf-8'))
    module,week=approved['module_id'],approved['week_id']
    selected={(s['component_id'],s['locator']):s for s in approved['sources']}
    store=Store()
    store.rows('INSERT INTO curriculum.modules VALUES(%s,%s,%s)',[module,'Pilot fixture','active'])
    w=next(w for w in data['weeks'] if w['id']==week)
    store.rows('INSERT INTO curriculum.weeks VALUES(%s,%s,%s,%s,%s,%s::jsonb)',[week,module,approved['week_title'],'active',w['summary'],'[]'])
    for row in data['rows']:
        if row['id'] not in approved['candidate_component_ids']:continue
        subset={field:row['settings'][field] for cid,field in selected if cid==row['id'] and field!='description'}
        desc=row['description'] if (row['id'],'description') in selected else ''
        store.rows('INSERT INTO curriculum.components(id,module_catalogue_id,week_id,type,title,status,description,settings_json) VALUES(%s,%s,%s,%s,%s,%s,%s,%s::jsonb)',
            [row['id'],module,week,row['type'],row['title'],'active',desc,json.dumps(subset)])
    points=next(p for p in data['points'] if p['week_id']==week)
    store.rows('INSERT INTO curriculum.web_week_points VALUES(%s,%s,%s,%s)',[week,module,points['points_json'],1])
    provider=MockEmbeddings();provider.dims=1536
    p=profile(store,provider='mock',model=provider.model,dimensions=1536,revision=provider.revision)
    indexer=Indexer(modules=[module])
    with override_settings(STUDIO_KNOWLEDGE_MODE='legacy'),patch('learner_api.studio_ai.knowledge.extraction.NativeFiles.stamp',side_effect=AssertionError('No file access in inline pilot')):
        indexer.reconcile(module,p)
        approval=json.loads((OUT/'pilot-owner-approval.json').read_text(encoding='utf-8'))
        entries=bind_entries(indexer,approved,approval)
        assert len(entries)==47, 'Not all approved pilot sources are discoverable'
        indexer.approve(entries);indexer.enqueue(module,p)
        outcomes=drain(indexer,provider)
        assert outcomes==['complete']*47
        queries=sqlparse.split((OUT/'pilot-verification.sql').read_text())
        def snapshot():
            sql=queries[0].replace(":'namespace'",'%s').replace(":'profile'",'%s')
            return store.one(sql,[indexer.namespace,str(p['id'])])
        before=snapshot()
        assert (before['approved_sources'],before['other_week_approvals'],before['stale_sources'],before['unique_chunks'],before['tokens'],before['persisted_embeddings'],before['invalid'])==(47,0,0,103,39566,103,0)
        hashes=sorted({c['hash'] for s in approved['sources'] for c in s['chunks']})
        expected=hashlib.md5(','.join('\\x'+h for h in hashes).encode()).hexdigest()
        assert before['chunk_set_signature']==expected
        job_sql=queries[1].replace(":'namespace'",'%s')
        assert store.rows(job_sql,[indexer.namespace])==[{'state':'complete','count':47}]
        first_calls=len(provider.calls)
        with patch.object(provider,'embed',side_effect=AssertionError('Unnecessary document embedding')) as blocked:
            indexer.reconcile(module,p)
            assert drain(indexer,provider)==[]
            blocked.assert_not_called()
        after=snapshot();assert after==before
        assert settings.STUDIO_KNOWLEDGE_MODE=='legacy'
    result=dict(scope='Approved 47 inline source fields in a partial synthetic canonical fixture; no learner data or outbound processing',
        checks=['47 sources discovered with exact canonical keys','47 jobs completed with mocked provider',
                'Exact 103 chunk hashes and 39,566 tokens persisted','Verification SQL executed on disposable PostgreSQL',
                'Reconciliation rerun produces zero jobs and zero embedding calls','All persisted vector/input/creation signatures unchanged',
                'Legacy mode remains selected'],
        first_mock_batches=first_calls,first_mock_inputs=len(provider.successful),repeat_mock_batches=0,
        expected_chunk_set_signature=expected,snapshot=before,live_provider_calls=0)
    (OUT/'pilot-rehearsal.json').write_text(json.dumps(result,indent=2,default=str),encoding='utf-8')
    print(json.dumps(result,indent=2,default=str))
